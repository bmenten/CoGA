from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_sessionmaker
from .coverage_content import COVERAGE_CONTENT_KEY
from .family_metadata_context import (
    FamilyMetadataContext,
)

from .family_package_flags import (
    ImportMark,
    MARK_ANALYSIS_KEY,
    WHOLE_FAMILY_KEY,
    _canonical,
    _flag_failures,
    _scope_items,
    failures_left_after,
    is_whole_family_entry,
    merged_import_failure,
    merged_imported_scopes,
    read_import_flag,
    read_unfinished_entries,
    whole_family_entry,
    whole_family_left,
)


logger = logging.getLogger(__name__)


async def _mark_family_import_unfinished(
    session: AsyncSession,
    *,
    family_uuid: str,
    mark: ImportMark,
    finished: Iterable[str] = (),
    entry: Mapping[str, Any] | None = None,
) -> None:
    """Write this import's entry into ``import_unfinished`` (created if the map or the
    entry is missing), and commit: ``mark``'s entry with ``finished``, or ``entry`` as
    given. Raises: the caller decides whether the import may go on without it."""
    await _write_unfinished_entry(
        session,
        family_uuid=family_uuid,
        key=mark.key,
        entry=dict(entry) if entry is not None else mark.entry(finished),
    )


async def _write_unfinished_entry(
    session: AsyncSession,
    *,
    family_uuid: str,
    key: str,
    entry: Mapping[str, Any],
) -> None:
    """Write ``entry`` under ``key`` into the family's ``import_unfinished`` (created if the
    map or the entry is missing), and commit. Raises."""
    await session.execute(
        text(
            """
            UPDATE families
            SET metadata = jsonb_set(
                metadata,
                '{import_unfinished}',
                COALESCE(metadata -> 'import_unfinished', '{}'::jsonb)
                    || jsonb_build_object(CAST(:import_key AS text), CAST(:entry AS jsonb)),
                true
            )
            WHERE id = CAST(:family_uuid AS uuid)
            """
        ),
        {
            "family_uuid": family_uuid,
            "import_key": key,
            "entry": json.dumps(dict(entry)),
        },
    )
    await session.commit()


# `reviews_recorded`, on an import's entry: what became of the family's reviewed variants is on its
# clinical audit trail (``reviewed_variant_changes``), recorded by the import itself, which compared
# them, or by the write after one that stopped. Set only when true.
REVIEWS_RECORDED_KEY = "reviews_recorded"


async def mark_reviews_recorded(session: AsyncSession, *, family_uuid: str, key: str) -> bool:
    """Say so on the entry ``key`` of the family's ``import_unfinished``: False when there is none,
    or it says so already, also once a writer this one waited for has committed. The caller commits
    it with what it records."""
    marked = await session.scalar(
        text(
            f"""
            UPDATE families
            SET metadata = jsonb_set(
                metadata, ARRAY['import_unfinished', CAST(:key AS text), '{REVIEWS_RECORDED_KEY}'], 'true'
            )
            WHERE id = CAST(:family_uuid AS uuid)
              AND (metadata -> 'import_unfinished') ? CAST(:key AS text)
              AND NOT (metadata -> 'import_unfinished' -> CAST(:key AS text)) ? '{REVIEWS_RECORDED_KEY}'
            RETURNING id
            """
        ),
        {"family_uuid": family_uuid, "key": key},
    )
    return marked is not None


async def _record_family_import_finished(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    mark: ImportMark,
    finished: Iterable[str],
) -> None:
    """Record in this import's entry the datasets it has finished. Best-effort: one it
    fails to record counts as not finished, which only keeps more of the import pending."""
    try:
        await _mark_family_import_unfinished(
            session, family_uuid=family_context.family_uuid, mark=mark, finished=finished
        )
    except Exception:  # an unrecorded dataset stays pending: the safe side
        logger.warning(
            "Failed to record the finished datasets of the import of family %s",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass


# `metadata` without the entry `:import_key` in import_unfinished, and without the map once
# that empties it; unchanged when there is no such entry (or no key: an import outside
# the bookkeeping, as a test runs one).
_WITHOUT_IMPORT_ENTRY = """
CASE
    WHEN CAST(:import_key AS text) IS NULL
         OR metadata -> 'import_unfinished' IS NULL
         OR NOT ((metadata -> 'import_unfinished') ? CAST(:import_key AS text))
        THEN metadata
    WHEN (metadata -> 'import_unfinished') - CAST(:import_key AS text) = '{}'::jsonb
        THEN metadata - 'import_unfinished'
    ELSE jsonb_set(
        metadata,
        '{import_unfinished}',
        (metadata -> 'import_unfinished') - CAST(:import_key AS text)
    )
END
"""


# The row an import's failure (or its restore) is written to, read under its lock: by the
# family's uuid, or by its identifier (an import that failed before it had the family's
# context).
# The family's import state, read under its row's lock, with the sample IDs of its active members
# (``family_samples``): every analysis's, whichever import's package listed them, as a restore
# rewrites the rows of each (``whole_family_entry``).
_FAILURE_ROW = """
SELECT f.id::text AS family_uuid,
       f.metadata -> 'import_incomplete' AS flag,
       f.metadata -> 'import_unfinished' AS unfinished,
       f.metadata -> 'imported_scopes' AS imported_scopes,
       ARRAY(
           SELECT s.sample_id
           FROM family_members fm
           JOIN samples s ON s.id = fm.sample_id
           WHERE fm.family_id = f.id AND fm.active
           ORDER BY s.sample_id
       ) AS family_samples
FROM families f
WHERE {where}
FOR UPDATE OF f
"""


_FAILURE_ROW_BY_UUID = _FAILURE_ROW.format(where="f.id = CAST(:family_uuid AS uuid)")


_FAILURE_ROW_BY_FAMILY_ID = _FAILURE_ROW.format(where="f.family_id = :family_id")


async def _write_import_failure(
    session: AsyncSession,
    *,
    family_uuid: str | None = None,
    family_id: str | None = None,
    failed_datasets: Iterable[str],
    imported_datasets: Iterable[str],
    job_id: str | None,
    analysis_type: str | None,
    import_key: str | None,
    scopes: Mapping[str, Any],
    imported_scopes: Mapping[str, Any],
    only_with_entry: bool = False,
    keep: ImportMark | None = None,
) -> dict[str, Any] | None:
    """Write an import's failure into the family's ``import_incomplete`` flag, each failure
    recording the import's package record (``analysis_type``; None: an upload), merged with
    the flag already there (``merged_import_failure``), add what it imported to
    ``imported_scopes``, and remove the import's ``import_unfinished`` entry -- or, with
    ``keep`` (its mark), write that entry as the whole-family one a restore that failed
    part-way leaves (``whole_family_entry``, over the family's active members, those of each of
    its analyses) -- in one transaction under the row's lock.
    With ``only_with_entry``, only where the import's entry is. Raises on a database error;
    returns the family's ``import_unfinished`` as written ({}: none), or None when there
    was nothing to write."""
    if family_uuid is not None:
        row_sql, params = _FAILURE_ROW_BY_UUID, {"family_uuid": family_uuid}
    elif family_id is not None:
        row_sql, params = _FAILURE_ROW_BY_FAMILY_ID, {"family_id": family_id}
    else:
        raise ValueError("An import failure is written to a family, and none was named")
    row = (await session.execute(text(row_sql), params)).mappings().first()
    entries = read_unfinished_entries(row["unfinished"]) if row is not None else {}
    if row is None or (only_with_entry and (import_key is None or import_key not in entries)):
        await session.rollback()
        return None
    payload = merged_import_failure(
        row["flag"],
        at=datetime.now(timezone.utc).isoformat(),
        job_id=job_id,
        analysis_type=analysis_type,
        failed=failed_datasets,
        imported=imported_datasets,
        scopes=scopes,
        imported_scopes=imported_scopes,
    )
    if keep is not None:
        entries[keep.key] = whole_family_entry(
            keep,
            imported=row.get("imported_scopes"),
            unfinished=entries,
            family_samples=row.get("family_samples"),
        )
    elif import_key is not None:
        entries.pop(import_key, None)
    recorded = merged_imported_scopes(row.get("imported_scopes"), imported_scopes.items())
    await session.execute(
        text(
            f"""
            UPDATE families
            SET metadata = {_WITH_IMPORT_STATE}
            WHERE id = CAST(:family_uuid AS uuid)
            """
        ),
        {
            "family_uuid": row["family_uuid"],
            "flag": json.dumps(payload),
            "unfinished": json.dumps(entries or None),
            "imported_scopes": json.dumps(recorded or None),
        },
    )
    await session.commit()
    return entries


async def _end_import_failed_before_datasets(
    session: AsyncSession, *, family_id: str, mark: ImportMark
) -> bool:
    """Swap this import's entry for the ``import_incomplete`` flag, naming every dataset it
    set out to import as failed: it failed after it marked the family and before its first
    dataset, so it wrote none of them. Merged with a flag already there. Only where its
    entry is -- not when it failed before marking the family. Best-effort: an entry left
    in place keeps the family marked. True when the swap was made."""
    try:
        # What failed may have left a failed transaction behind.
        await session.rollback()
        written = await _write_import_failure(
            session,
            family_id=family_id,
            failed_datasets=mark.datasets,
            imported_datasets=(),
            job_id=mark.job_id,
            analysis_type=mark.analysis_type,
            import_key=mark.key,
            scopes=mark.scopes,
            imported_scopes={},
            only_with_entry=True,
        )
        return written is not None
    except Exception:  # the entry stays: the family stays marked
        # Named by the import (its job, or its own run), not the family's ID.
        logger.warning("Failed to record the failed import %s on its family", mark.key, exc_info=True)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass
        return False


async def _end_family_import_unfinished(
    session: AsyncSession, family_context: FamilyMetadataContext, *, import_key: str
) -> None:
    """Remove this import's entry: it ended with the family as it was before it (a failed
    overwrite put back). Best-effort: an entry left in place keeps the family marked,
    the safe side."""
    try:
        await session.execute(
            text(
                f"""
                UPDATE families
                SET metadata = {_WITHOUT_IMPORT_ENTRY}
                WHERE id = CAST(:family_uuid AS uuid)
                """
            ),
            {"family_uuid": family_context.family_uuid, "import_key": import_key},
        )
        await session.commit()
    except Exception:  # the entry stays: the family stays marked
        logger.warning(
            "Failed to remove the unfinished-import entry of family %s",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass


# The family's metadata with each import-state key set to its new value: :flag for
# import_incomplete and :unfinished for import_unfinished (a JSON null removes the key), and
# :imported_scopes for imported_scopes (a JSON null leaves it as it is).
_WITH_IMPORT_STATE = """
CASE
    WHEN CAST(:unfinished AS jsonb) = 'null'::jsonb THEN {recorded} - 'import_unfinished'
    ELSE jsonb_set({recorded}, '{{import_unfinished}}', CAST(:unfinished AS jsonb), true)
END
""".format(
    recorded="""(
    CASE
        WHEN CAST(:imported_scopes AS jsonb) = 'null'::jsonb THEN {flagged}
        ELSE jsonb_set({flagged}, '{{imported_scopes}}', CAST(:imported_scopes AS jsonb), true)
    END
)""".format(
        flagged="""(
    CASE
        WHEN CAST(:flag AS jsonb) = 'null'::jsonb
            THEN metadata - 'import_incomplete'
        ELSE jsonb_set(metadata, '{import_incomplete}', CAST(:flag AS jsonb), true)
    END
)"""
    )
)


# A single-file upload records what it brought in `imported_scopes`, as an import records
# what it imported: a restore that fails part-way rewrites the family's rows whichever
# import or upload wrote them, so its whole-family entry must name an upload's data too.
# Each upload records under the dataset, and with the scope, that a package import of the
# same data records: the package dataset whose loader replaces the same rows, where there
# is one, so that an overwrite of either brings again what the other brought; a name of its
# own where there is none.


def small_variant_upload_scope(callset: str) -> tuple[str, dict[str, Any]]:
    """What a family small-variant upload of ``callset`` brought (the source its rows are
    stored under, ``auto`` as the upload resolved it). Imputed genotypes (``glimpse2``),
    with the haplotype blocks made from them, are what a package ``haplotypes`` dataset
    brings; any other callset is what a package ``snv`` dataset stored as that callset
    brings (its ``source_format``, or ``auto`` as the import resolved it:
    ``dataset_scopes``). Each loads its family VCF through the same loader, which replaces
    the family's rows of that callset."""
    if callset == "glimpse2":
        return "haplotypes", {"source": None, "samples": None}
    return "snv", {"source": callset, "samples": None}


def structural_variant_upload_scope(record_format: str, sample_id: str) -> tuple[str, dict[str, Any]]:
    """What an upload of one sample's structural variants from one caller (``sniffles``,
    ``spectre``, ``manual``) brought. No package dataset stores that caller's calls, so it
    has a dataset of its own, ``sv_<caller>``."""
    return f"sv_{record_format}", {"source": None, "samples": [sample_id]}


def repeat_upload_scope(sample_id: str) -> tuple[str, dict[str, Any]]:
    """What a TRGT upload of one sample's calls brought: what a package ``repeats_trgt``
    dataset's file for that sample brings, which replaces the sample's TRGT calls as the
    upload does."""
    return "repeats_trgt", {"source": None, "samples": [sample_id]}


def interval_track_upload_scope(
    bed_type: str, sample_id: str, *, content: str | None = None
) -> tuple[str, dict[str, Any]]:
    """What a BED upload of one sample's ``bed_type`` track brought; it replaces the
    sample's track of that type that a BED brought (source ``web``), and no other caller's.
    A package dataset that writes such a track may read another kind of file, or
    write another track (a coverage dataset's target table, an APCAD VCF), so neither can
    show that it replaced what the other wrote: the upload has a dataset of its own,
    ``bed_<type>``. A coverage BED's scope also says what it declared it holds
    (``content``), which no overwrite compares."""
    scope: dict[str, Any] = {"source": None, "samples": [sample_id]}
    if content is not None:
        scope[COVERAGE_CONTENT_KEY] = content
    return f"bed_{bed_type}", scope


# A write of the family's data made outside a package import marks the family as an import
# does. ClickHouse has no transactions, and such a write deletes rows before it
# writes them again: a process that stops in between -- a restart, a crash, running out of
# memory -- runs no clean-up, and a failure that cannot put back what it deleted leaves it
# missing. So the write leaves an entry in ``import_unfinished`` (``FamilyWriteMark``), under
# a key of its own whose prefix says what wrote it, listing each dataset it may leave partly
# written or missing, with its scope, one sample at a time, in the shape of the whole-family
# entry a restore that did not finish leaves (``WHOLE_FAMILY_KEY``): sign-out is gated as for
# an import that stopped, and each item goes once an import or an upload with overwrite has
# brought it again (``whole_family_left``), the entry with the last. A later restore lists
# its items among the family's (``whole_family_entry``).
#
# A single-file upload that writes ClickHouse -- the small-variant, structural-variant and
# interval-track uploads; the repeat-expansion upload writes Postgres alone, in the
# transaction that deletes what it replaces -- writes its mark before its first ClickHouse
# write, committed on a connection of its own (``mark_family_upload``). The upload's commit
# removes it (``record_family_upload``), and so does a failure that left nothing missing
# (``end_family_write_mark``); an upload that flags its failure turns it into the flag
# (``record_family_upload_failure``).
#
# So does every deletion of the family's data that deletes or rewrites ClickHouse rows
# (``FamilyDeletion``): an admin's deletion of a sample with its data, of a sample's
# structural variants or of the family, a PED upload or a manual family that replaces the
# family, and a structure change that clears its data. Its mark lists what it may leave
# partly written or missing if it stops anywhere after its first ClickHouse write; it goes
# with the deletion's commit (with the family, for one that deletes the family), and a
# deletion that fails leaves it listing exactly what it may have left so, given how far it
# got (``FamilyDeletion.failed``), or removes it when that is nothing.
UPLOAD_MARK_PREFIX = "upload-"


DELETION_MARK_PREFIX = "deletion-"


def unfinished_entry_writer(key: Any) -> str:
    """What wrote an ``import_unfinished`` entry, read from its key: ``upload`` (a
    single-file upload, ``UPLOAD_MARK_PREFIX``), ``deletion`` (a deletion of the family's
    data, ``DELETION_MARK_PREFIX``: an admin's deletion of a sample, of its structural
    variants or of the family, the replacement of the family by a PED upload or a manual
    family, or a structure change that clears its data), or else ``import`` (a package
    import, keyed by its job or by a run of its own)."""
    if isinstance(key, str):
        if key.startswith(UPLOAD_MARK_PREFIX):
            return "upload"
        if key.startswith(DELETION_MARK_PREFIX):
            return "deletion"
    return "import"


def _listed_items(items: Iterable[Mapping[str, Any]]) -> tuple[dict[str, Any], ...]:
    """Each item once, in a stable order."""
    listed: dict[str, dict[str, Any]] = {}
    for item in items:
        listed[_canonical(item)] = dict(item)
    return tuple(listed[key] for key in sorted(listed))


@dataclass(frozen=True)
class FamilyWriteMark:
    """The ``import_unfinished`` entry of a write of the family's data made outside a
    package import: its key (``UPLOAD_MARK_PREFIX`` or ``DELETION_MARK_PREFIX``, and an id
    of its own), when it was written, and what the write may leave partly written or
    missing (``items``), each dataset with its scope, one sample at a time."""

    key: str
    at: str
    items: tuple[Mapping[str, Any], ...]

    @classmethod
    def begin(cls, prefix: str, items: Iterable[tuple[str, Any]]) -> "FamilyWriteMark":
        return cls.listing(
            prefix, (item for dataset, scope in items for item in _scope_items(str(dataset), scope))
        )

    @classmethod
    def listing(cls, prefix: str, items: Iterable[Mapping[str, Any]]) -> "FamilyWriteMark":
        """A mark listing ``items`` as given (``{"dataset": …, "scope": …}``)."""
        return cls(
            key=f"{prefix}{uuid4().hex}",
            at=datetime.now(timezone.utc).isoformat(),
            items=_listed_items(items),
        )

    def entry(self) -> dict[str, Any]:
        return {
            "job_id": None,
            "at": self.at,
            # Of no analysis: what an upload brought, or a deletion reached, is every analysis's.
            MARK_ANALYSIS_KEY: None,
            "datasets": sorted({str(item["dataset"]) for item in self.items}),
            "finished_datasets": [],
            WHOLE_FAMILY_KEY: [dict(item) for item in self.items],
        }


async def mark_family_upload(
    *, family_uuid: str, items: Iterable[tuple[str, Any]]
) -> FamilyWriteMark:
    """Mark the family before a single-file upload's first ClickHouse write, with what the
    upload may leave partly written or missing if it stops or fails after that write
    (``items``: each dataset with its scope, as ``small_variant_upload_scope`` and the
    functions after it give them).

    Written and committed on a connection of its own, so that it stands whatever becomes of
    the upload's transaction, which holds the family's variant-write locks until it commits.
    Call it before that transaction locks the family row (``record_family_upload``): this
    write would wait for that lock. Raises: an upload that cannot mark the family writes
    nothing."""
    mark = FamilyWriteMark.begin(UPLOAD_MARK_PREFIX, items)
    await _write_mark(family_uuid, mark)
    return mark


async def _write_mark(family_uuid: str, mark: FamilyWriteMark) -> None:
    """Write ``mark`` into the family's ``import_unfinished``, committed on a connection of
    its own. Raises."""
    async with get_postgres_sessionmaker()() as session:
        await _write_unfinished_entry(
            session, family_uuid=family_uuid, key=mark.key, entry=mark.entry()
        )


async def end_family_write_mark(
    session: AsyncSession, *, family_uuid: str, mark: FamilyWriteMark
) -> None:
    """Remove the mark of a write that failed leaving nothing missing: what it deleted was
    put back, or it deleted nothing and what it wrote was removed again, or it failed before
    its first ClickHouse write. The caller's transaction, which failed, is rolled back first.
    Best-effort: a mark left in place keeps the family marked, the safe side."""
    try:
        await session.rollback()
        await session.execute(
            text(
                f"""
                UPDATE families
                SET metadata = {_WITHOUT_IMPORT_ENTRY}
                WHERE id = CAST(:family_uuid AS uuid)
                """
            ),
            {"family_uuid": family_uuid, "import_key": mark.key},
        )
        await session.commit()
    except Exception:  # the mark stays: the family stays marked
        logger.warning(
            "Failed to remove the mark of a failed write of family %s", family_uuid, exc_info=True
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass


# The family row an upload's bookkeeping reads, locked as an UPDATE of its metadata locks
# it: every other writer of the family's metadata waits for it, and it for them (a package
# import's bookkeeping reads the row FOR UPDATE). Unlike FOR UPDATE, it does not wait for
# the key-share locks that inserts of rows referencing the family take (a sample, a repeat
# call, the annotation manifest) in transactions that have not committed.
_UPLOAD_ROW = """
SELECT metadata -> 'import_unfinished' AS unfinished,
       metadata -> 'imported_scopes' AS imported_scopes,
       metadata -> 'import_incomplete' AS flag
FROM families
WHERE id = CAST(:family_uuid AS uuid)
FOR NO KEY UPDATE
"""


# The family's metadata with imported_scopes set to :imported_scopes, and, in the second,
# import_unfinished to :unfinished (a JSON null removes it).
_WITH_IMPORTED_SCOPES = (
    "jsonb_set(metadata, '{imported_scopes}', "
    "CAST(:imported_scopes AS jsonb), true)"
)


_WITH_IMPORTED_SCOPES_AND_UNFINISHED = f"""
CASE
    WHEN CAST(:unfinished AS jsonb) = 'null'::jsonb
        THEN {_WITH_IMPORTED_SCOPES} - 'import_unfinished'
    ELSE jsonb_set({_WITH_IMPORTED_SCOPES}, '{{import_unfinished}}', CAST(:unfinished AS jsonb), true)
END
"""


def _with_import_flag(metadata: str) -> str:
    """``metadata`` (an expression of the family's metadata) with import_incomplete set to
    :flag, or removed where :flag is a JSON null."""
    return f"""
CASE
    WHEN CAST(:flag AS jsonb) = 'null'::jsonb THEN ({metadata}) - 'import_incomplete'
    ELSE jsonb_set(({metadata}), '{{import_incomplete}}', CAST(:flag AS jsonb), true)
END
"""


async def record_family_upload(
    session: AsyncSession,
    *,
    family_uuid: str,
    dataset: str,
    scope: Mapping[str, Any],
    overwrite: bool,
    mark: FamilyWriteMark | None = None,
) -> None:
    """A single-file upload's bookkeeping, as an import's: add what it brought
    (``dataset``, with its ``scope``, as ``small_variant_upload_scope`` and the functions
    after it give them) to the family's ``imported_scopes``, so that the whole-family entry
    of a restore that fails part-way later names it; and, with ``overwrite``, remove it
    from each whole-family entry already there (``whole_family_left``), which goes once
    nothing is left on it -- the marks other uploads that stopped or failed left included
    (``FamilyWriteMark``). An upload without ``overwrite`` removes nothing, as an import's
    ``update`` removes nothing. The upload's own mark (``mark``, written before its first
    ClickHouse write: ``mark_family_upload``) goes in either mode, with its commit.

    In either mode it also removes from the ``import_incomplete`` flag each failure it
    brought again, for the scope the failure records (``failures_left_after``), as an
    import that imports it again does, and the flag goes with the last: an upload that
    completes has brought its scope whole, since one without ``overwrite`` is refused while
    any of it is stored. A failed upload that had deleted what it replaces leaves such a
    failure (``record_family_upload_failure``).

    Read and written under the family row's lock, in the upload's own transaction, which
    the caller commits with what the upload wrote: the record stands or falls with the
    upload, and an upload whose record cannot be written fails. The caller holds the
    family's variant-write locks from before its first read until that commit, so the
    upload never falls between a package import's snapshot and its restore: no restore
    removes what it struck off, or misses what it recorded. Called before the upload takes
    the annotation manifest's lock, as the imputed small-variant upload takes the row (for
    its phase corrections) before it: two uploads of the family that run at once (a
    small-variant and a structural-variant upload) take the two in one order."""
    row = (
        await session.execute(text(_UPLOAD_ROW), {"family_uuid": family_uuid})
    ).mappings().first()
    if row is None:  # the family is gone, and with it what the upload brought
        return
    params: dict[str, Any] = {
        "family_uuid": family_uuid,
        "imported_scopes": json.dumps(
            merged_imported_scopes(row["imported_scopes"], [(dataset, scope)])
        ),
    }
    entries = read_unfinished_entries(row["unfinished"])
    struck = False
    if mark is not None and mark.key in entries:
        # The upload is about to commit what it wrote: nothing of it is left to mark.
        del entries[mark.key]
        struck = True
    if overwrite:
        for key, entry in list(entries.items()):
            if not is_whole_family_entry(entry):
                continue
            left = whole_family_left(entry, {dataset: scope})
            if left is None:
                del entries[key]
            elif left != entry:
                entries[key] = left
            else:
                continue
            struck = True
    metadata = _WITH_IMPORTED_SCOPES
    if struck:
        metadata = _WITH_IMPORTED_SCOPES_AND_UNFINISHED
        params["unfinished"] = json.dumps(entries or None)
    stored_flag = read_import_flag(row["flag"])
    if stored_flag is not None and _flag_failures(stored_flag):
        # Rewritten once it strikes a failure off: a dataset that failed for several
        # scopes stays, for the others.
        failures = failures_left_after(stored_flag, {dataset: scope}, analysis_type=None)
        if failures.changed:
            metadata = _with_import_flag(metadata)
            params["flag"] = json.dumps(failures.flag)
    await session.execute(
        text(f"UPDATE families SET metadata = {metadata} WHERE id = CAST(:family_uuid AS uuid)"),
        params,
    )


async def record_family_upload_failure(
    session: AsyncSession,
    *,
    family_uuid: str,
    dataset: str,
    scope: Mapping[str, Any],
    mark: FamilyWriteMark | None = None,
) -> None:
    """A single-file upload that failed after it had begun deleting the rows it replaces:
    ClickHouse has no transactions, so what it was to bring (``dataset``, with
    ``scope``, as ``small_variant_upload_scope`` gives them) is missing or partly written.
    The family is flagged import-incomplete for it, as an import that failed for a dataset
    flags it (``_write_import_failure``): merged with a flag already there, under no import
    job, as an upload runs in none, and of no analysis, as what it brings is every
    analysis's: it gates the sign-out of each (``MARK_ANALYSIS_KEY``). The flag clears once the dataset has been brought
    again, by an upload (``record_family_upload``) or an import. The upload's mark
    (``mark``: ``mark_family_upload``) goes in the same transaction, as an import's entry
    goes with its flag: the family is never without one or the other.

    The upload's own transaction is rolled back first: it failed, and nothing of it is to
    commit. The flag is written, and committed, in a transaction of its own under the
    family row's lock. Best-effort: a flag that cannot be written is logged, the mark
    stays and still marks the family, and the caller raises the upload's own error."""
    try:
        await session.rollback()
        await _write_import_failure(
            session,
            family_uuid=family_uuid,
            failed_datasets=[dataset],
            imported_datasets=(),
            job_id=None,
            # Of no analysis: an upload's data is every analysis's.
            analysis_type=None,
            import_key=mark.key if mark is not None else None,
            scopes={dataset: dict(scope)},
            imported_scopes={},
        )
    except Exception:  # the upload's own error is what the caller raises
        logger.warning(
            "Failed to flag family %s as import-incomplete after a failed upload",
            family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass
