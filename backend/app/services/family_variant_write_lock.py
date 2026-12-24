"""One write at a time to each family's variants.

A family's variants are stored in ClickHouse, which has no transactions, and every write to
them reads the rows it replaces, deletes them and inserts them again changed: a per-sample
upload merges its file's calls into its source's stored rows, the admin sample delete writes
the family's rows back without the sample, a package dataset replaces its source, and a
failed package import restores the rows it snapshotted before it began. Two writes of one
family at once would each write from what it had read before the other wrote: both would
answer, and one writer's calls could be lost, or a variant stored twice with different calls
(a part merge then keeps one of the rows), or an SV lose its details row to the other write's
delete between its own details and entries inserts.

So each writer of a family's variants holds a Postgres advisory lock for the family's small
variants, its structural variants or both, from before its first read of the rows until its
transaction ends. A second writer of the same family and variant type waits for the first to
commit or roll back, whichever worker or process runs it. The single-file uploads of a
sample's repeat calls and interval tracks hold both: a package import's restore rewrites
those rows too, and the import holds both locks from its snapshot to its restore, so such an
upload never falls in between. A restore then neither undoes the upload nor removes rows the
upload has struck off a whole-family entry (``family_package_marks.record_family_upload``). The
genome-overview lineage precompute rewrites the family's lineage track and tries for both
(:func:`try_lock_family_variant_writes`): while a writer holds them it writes nothing, since the
next edit, the import itself at its end, or a PGT sign-out refused for want of it
(``signout_indications.RelativesUnread``) runs it again. The rename of a member holds both as well,
since ClickHouse names a call's sample by its ID: a writer that had read the old one would store
calls no member has (``family_member_management_service``). The locks are transaction-scoped
(``pg_advisory_xact_lock``), as the other locks of this code base are: a commit, a rollback
or a lost connection releases them. A writer takes them before every other lock of the family's
but the import lock (``family_lock_order``). Readers take no lock, except the one reader whose reads
must all see one state of the family's variants: the report sign-out, which freezes them
into a signed record. It shares the locks (:func:`try_share_family_variant_writes`), so no
writer starts while it reads, and it refuses rather than waits when a writer holds them.

A writer that waited may find its family or sample deleted, or its sample renamed, by the
writer before it. It then writes nothing and answers 404, as it would have had it started after
the delete or the rename.

A package import holds one more lock, its family's import lock (:func:`hold_family_import`), from
before its registration to its end: one import of a family at a time. It registers the family (its
pedigree, its samples' metadata, its package record) before it takes the variant-write locks, so
without it the imports of two analyses of one family could interleave, each writing from what it
had read before the other wrote. Keyed by the family's ID, since a new family has no row yet, and
held on a connection of its own, checked as the variant-write hold is.

A lock held for a whole package import (:func:`hold_family_variant_writes`) lives on the
connection that holds the family's import lock, or on one of its own outside an import, and
goes with it: Postgres releases it when the connection is lost, and nothing tells the import,
which would go on writing beside the next writer. Such a hold can be checked
(:func:`watch_family_variant_holds`): a check runs ``SELECT 1`` in the lock's transaction,
which answers only while that transaction, and so the lock, lives. A connection that is
taking a nested hold's locks waits for the family's other writer and is not checked
meanwhile: a lost connection fails that statement itself.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import logging
from typing import AsyncIterator

from fastapi import HTTPException
from sqlalchemy import String, bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_sessionmaker

logger = logging.getLogger(__name__)

SMALL_VARIANTS = "small_variants"
STRUCTURAL_VARIANTS = "structural_variants"
# The order a writer that needs both takes them in, so two such writers never each hold
# one and wait for the other.
VARIANT_TYPES: tuple[str, ...] = (SMALL_VARIANTS, STRUCTURAL_VARIANTS)

_LOCK = text("SELECT pg_advisory_xact_lock(hashtext(:k))")
# Exclusive and without waiting: False when another session holds the key.
_TRY_LOCK = text("SELECT pg_try_advisory_xact_lock(hashtext(:k))")
# Shared and without waiting: granted unless a writer (an exclusive holder) holds the key,
# beside any number of other shared holders.
_TRY_SHARE = text("SELECT pg_try_advisory_xact_lock_shared(hashtext(:k))")
# The named samples the family still has, each with its sample ID: no row when the family is
# gone, one NULL row when it has none of them. Typed, so that an empty list renders as an empty
# set of text.
_STORED_SAMPLES = text(
    """
    SELECT s.id::text, s.sample_id
    FROM families f
    LEFT JOIN samples s
      ON s.family_id = f.id AND s.id::text IN :sample_uuids
    WHERE f.id = CAST(:family_uuid AS uuid)
    """
).bindparams(bindparam("sample_uuids", expanding=True, type_=String()))


_ALIVE = text("SELECT 1")


class VariantWriteHoldLost(RuntimeError):
    """The connection that held a family's variant-write locks was lost, and Postgres
    released them with it: another write of the family may have started since."""


@dataclass
class _Hold:
    keys: frozenset[str]
    active: bool = True
    # Runs SELECT 1 in the hold's transaction; raises VariantWriteHoldLost when it cannot.
    probe: Callable[[], Awaitable[None]] | None = None


# The hold_family_variant_writes blocks the current task runs in. A task started inside one
# inherits it, but only while the block lasts.
_holds: ContextVar[tuple[_Hold, ...]] = ContextVar("family_variant_write_holds", default=())

# The holds a watch_family_variant_holds block sees: those its tasks take, in any task
# started inside it.
_watched: ContextVar[list[_Hold] | None] = ContextVar("family_variant_write_watched", default=None)

# The active hold's Postgres session and access mutex when an outer hold (``hold_family_import``)
# already holds an open lock transaction, so nested ``hold_family_variant_writes`` reuses the same
# session instead of pinning a second pool connection for the duration of the import.
_active_hold_session: ContextVar[tuple[AsyncSession, asyncio.Lock] | None] = ContextVar(
    "family_variant_write_hold_session", default=None
)


def family_variant_lock_key(family_uuid: str, variant_type: str) -> str:
    return f"family-variant-writes:{variant_type}:{family_uuid}"


def _held_keys() -> frozenset[str]:
    return frozenset(key for hold in _holds.get() if hold.active for key in hold.keys)


async def _require_stored(session: AsyncSession, family_uuid: str, samples: Mapping[str, str]) -> None:
    result = await session.execute(
        _STORED_SAMPLES, {"family_uuid": family_uuid, "sample_uuids": sorted(samples)}
    )
    stored: dict[str | None, str | None] = {sample_uuid: sample_id for sample_uuid, sample_id in result.all()}
    if not stored:
        raise HTTPException(status_code=404, detail="Family not found")
    if any(stored.get(sample_uuid) != sample_id for sample_uuid, sample_id in samples.items()):
        raise HTTPException(status_code=404, detail="Sample not found")


async def lock_family_variant_writes(
    session: AsyncSession,
    family_uuid: str,
    variant_types: Iterable[str],
    *,
    samples: Mapping[str, str] | None = None,
    nowait: bool = False,
) -> None:
    """Hold the family's write lock for each of ``variant_types`` until ``session``'s
    transaction ends.

    Take it before the first read of the rows the write replaces, and every lock the write
    needs in one call: they are taken in one order. When ``nowait=True``, uses
    ``pg_try_advisory_xact_lock`` and raises 409 immediately if another writer or import holds
    the lock rather than tying up an interactive request connection. With ``samples`` (the
    sample ID the writer read, by sample uuid), the family and those samples must still be stored
    once the locks are held, each under that ID, or the write is refused (404) before anything is
    written: ClickHouse keeps a call under its sample's ID, so one written under the ID a rename
    replaced would belong to no member. Inside a
    :func:`hold_family_variant_writes` block of the same family the task holds the locks
    already, and nothing is taken.
    """
    keys = _keys_to_take(family_uuid, variant_types)
    if not keys:
        return
    for key in keys:
        if nowait:
            if not (await session.execute(_TRY_LOCK, {"k": key})).scalar_one():
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Another import or variant write is currently running for this family; "
                        "try again once it finishes."
                    ),
                )
        else:
            await session.execute(_LOCK, {"k": key})
    if samples is not None:
        await _require_stored(session, family_uuid, samples)


async def try_lock_family_variant_writes(
    session: AsyncSession, family_uuid: str, variant_types: Iterable[str]
) -> bool:
    """Hold the family's write lock for each of ``variant_types`` until ``session``'s
    transaction ends, or return False at once when a writer or a sign-out holds one.

    For a write that need not run while the family is being written: the lineage precompute
    rewrites a track derived from the family's stored blocks, and runs again after the next
    edit, import or PGT sign-out refused for want of it, so it skips its run rather than wait,
    which could hold a connection for a whole import. The keys are taken in the writers' order, as
    :func:`lock_family_variant_writes` takes them; on False a key granted before the refused one
    stays held until the transaction ends, as every lock of it does, and the caller writes nothing.
    Inside a :func:`hold_family_variant_writes` block of the same family the task holds the locks
    already, and nothing is taken.
    """
    for key in _keys_to_take(family_uuid, variant_types):
        if not (await session.execute(_TRY_LOCK, {"k": key})).scalar_one():
            return False
    return True


def _keys_to_take(family_uuid: str, variant_types: Iterable[str]) -> list[str]:
    """The family's lock keys for ``variant_types``, in the one order every writer takes
    them, without those the task holds already."""
    requested = set(variant_types)
    unknown = requested - set(VARIANT_TYPES)
    if unknown:
        raise ValueError(f"Unknown variant type(s): {sorted(unknown)}")
    held = _held_keys()
    return [
        key
        for key in (family_variant_lock_key(family_uuid, kind) for kind in VARIANT_TYPES if kind in requested)
        if key not in held
    ]


async def try_share_family_variant_writes(session: AsyncSession, family_uuid: str) -> bool:
    """Keep every writer of the family's variants out until ``session``'s transaction ends,
    or return False at once when one is writing.

    For a reader whose reads must all see one state of the family's variants: the report
    sign-out builds its snapshot from many reads, in Postgres and ClickHouse, and a write
    between two of them would freeze a state the family never had into a signed record.
    The locks are shared, so such readers do not keep each other out, and every writer
    waits for them. They do not wait for a writer, since a package import holds the locks
    for its whole run; the caller refuses instead. On False a key granted before the refused
    one stays held until the transaction ends, as every lock of it does; the caller ends it.
    """
    for variant_type in VARIANT_TYPES:
        key = family_variant_lock_key(family_uuid, variant_type)
        if not (await session.execute(_TRY_SHARE, {"k": key})).scalar_one():
            return False
    return True


@contextmanager
def watch_family_variant_holds() -> Iterator[Callable[[], Awaitable[None]]]:
    """Watch the :func:`hold_family_variant_writes` blocks the tasks started inside this
    block enter, and yield their check.

    The check runs ``SELECT 1`` in each hold's transaction while the hold lasts, and raises
    :class:`VariantWriteHoldLost` when one cannot: its connection, and with it the locks, is
    gone. For a job that runs its import in a task of its own and checks it from another,
    as the package-import worker's heartbeat does.
    """
    holds: list[_Hold] = []
    token = _watched.set(holds)

    async def check() -> None:
        for hold in list(holds):
            if hold.active and hold.probe is not None:
                await hold.probe()

    try:
        yield check
    finally:
        _watched.reset(token)


@asynccontextmanager
async def _held(
    lock_session: AsyncSession, keys: frozenset[str], *, lost: str, what: str, owner: str
) -> AsyncIterator[None]:
    """Keep ``keys``, taken in ``lock_session``'s transaction, for the block: the task and the
    tasks it starts in the block hold them (``_held_keys``), a ``watch_family_variant_holds``
    block checks the connection (raising :class:`VariantWriteHoldLost` with ``lost`` when it is
    gone), and the transaction ends with the block. ``what`` and ``owner`` name the locks and
    their family in the line logged when that end fails."""
    hold = _Hold(keys)
    # One use of the lock's session at a time: a check from another task, nested lock, or end.
    in_use = asyncio.Lock()

    async def probe() -> None:
        # In use, the session is ending, or taking a nested hold's locks behind the family's
        # other writer for as long as that writer takes: the check does not wait with it.
        if in_use.locked():
            return
        async with in_use:
            if not hold.active:
                return
            try:
                await lock_session.execute(_ALIVE)
            except Exception as exc:
                raise VariantWriteHoldLost(lost) from exc

    hold.probe = probe
    watched = _watched.get()
    if watched is not None:
        watched.append(hold)
    token = _holds.set((*_holds.get(), hold))
    session_token = _active_hold_session.set((lock_session, in_use))
    try:
        yield
    finally:
        # No check starts from here on; one already running ends before the rollback.
        hold.active = False
        if watched is not None:
            watched.remove(hold)
        _active_hold_session.reset(session_token)
        _holds.reset(token)
        async with in_use:
            try:
                await lock_session.rollback()
            except Exception:  # the block's own outcome stands
                # A connection whose rollback fails is discarded, and Postgres releases
                # its locks with it.
                logger.warning("Could not end the %s lock transaction of %s", what, owner, exc_info=True)


@asynccontextmanager
async def hold_family_variant_writes(
    family_uuid: str, *, samples: Mapping[str, str] | None = None
) -> AsyncIterator[None]:
    """Hold both of the family's write locks for the whole block, reusing an outer
    :func:`hold_family_import` session when present so one import holds a single Postgres
    connection instead of two.

    For a write that spans many transactions: the package import snapshots the family's
    rows, commits as it goes, and restores the snapshot when a dataset fails, which would
    otherwise put back what the family held before a write that ran meanwhile. The writers
    called in the block take no lock of their own for this family, since the task holds it,
    and neither does a task started in the block while the block lasts; every other writer
    of the family waits until the block ends. ``samples`` are checked as by
    :func:`lock_family_variant_writes`.
    """
    keys = frozenset(family_variant_lock_key(family_uuid, variant_type) for variant_type in VARIANT_TYPES)
    if keys <= _held_keys():
        yield
        return
    outer = _active_hold_session.get()
    if outer is not None:
        outer_session, in_use = outer
        async with in_use:
            await lock_family_variant_writes(outer_session, family_uuid, VARIANT_TYPES, samples=samples)
        nested_hold = _Hold(keys)
        token = _holds.set((*_holds.get(), nested_hold))
        try:
            yield
        finally:
            nested_hold.active = False
            _holds.reset(token)
        return
    async with get_postgres_sessionmaker()() as lock_session:
        await lock_family_variant_writes(lock_session, family_uuid, VARIANT_TYPES, samples=samples)
        async with _held(
            lock_session,
            keys,
            lost=f"The connection that held family {family_uuid}'s variant-write locks was lost, and the locks with it.",
            what="variant-write",
            owner=f"family {family_uuid}",
        ):
            yield


def family_import_lock_key(family_identifier: str) -> str:
    return f"family-import:{family_identifier}"


@asynccontextmanager
async def hold_family_import(
    family_identifier: str, *, waiting: Callable[[], Awaitable[None]] | None = None
) -> AsyncIterator[None]:
    """One package import of a family at a time, whichever worker or process runs it: hold the
    family's import lock for the whole block, on a Postgres connection of its own, as
    :func:`hold_family_variant_writes` holds the variant-write locks.

    An import writes its family from its registration (the pedigree, the samples' metadata, its
    package record) to its end (its datasets, a restore, a family it created removed again), and
    takes the variant-write locks only after its registration has committed. So without this, the
    imports of two analyses of one family (a monogenic and a conventional NIPT, each from a package
    of its own) could interleave: one registering while the other's loaders write the samples'
    metadata, or restoring, putting back its package record or removing the family it created
    while the other registers into it. Keyed by the family's ID, which a new family has before it
    has a row. ``waiting`` is awaited once when another import holds the lock, before this one
    waits for it. Taken before any other lock of the family, by an import only."""
    key = family_import_lock_key(family_identifier)
    if key in _held_keys():
        yield
        return
    async with get_postgres_sessionmaker()() as lock_session:
        if not (await lock_session.execute(_TRY_LOCK, {"k": key})).scalar_one():
            if waiting is not None:
                await waiting()
            await lock_session.execute(_LOCK, {"k": key})
        async with _held(
            lock_session,
            frozenset({key}),
            lost="The connection that held the family's import lock was lost, and the lock with it.",
            what="import",
            owner="the family of an import",
        ):
            yield
