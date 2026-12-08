from __future__ import annotations

from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
import json
import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .clickhouse_variant_storage import (
    SmallVariantsNotRestored,
    StructuralVariantsNotRestored,
)

from .family_package_flags import (
    ITEM_SAMPLE_KEY,
    WHOLE_FAMILY_KEY,
    _names_sample,
    _scope_without_sample,
    _written_scope,
    dataset_clickhouse_stores,
    flag_without_sample,
    is_whole_family_entry,
    merged_imported_scopes,
    read_unfinished_entries,
)
from .family_package_marks import (
    DELETION_MARK_PREFIX,
    FamilyWriteMark,
    _listed_items,
    _with_import_flag,
    _write_mark,
)


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DataReach:
    """What a deletion's write reaches of the family's data in one ClickHouse store
    (``store``): every sample's data of each dataset the store holds; with ``sample``, that
    sample's alone -- its own items, and its part of a dataset whose scope names no sample
    (``ITEM_SAMPLE_KEY``); with ``but``, every sample's but that one's own items, a
    deletion of whose data was to remove them."""

    store: str
    sample: str | None = None
    but: str | None = None


def _item_samples(item: Mapping[str, Any]) -> set[str] | None:
    """The samples an item's scope names, or None for a dataset of one family-level file (or
    an item with no scope, which may hold any sample's data)."""
    scope = _written_scope(item["scope"])
    samples = scope["samples"] if scope is not None else None
    return set(samples) if samples else None


def reached_items(
    items: Iterable[Mapping[str, Any]], reaches: Iterable[DataReach]
) -> tuple[dict[str, Any], ...]:
    """Of ``items`` (as a whole-family entry lists them), what ``reaches`` reach: each item of
    a dataset held in a reached store, and of a reached sample. An item reached for one
    sample's part alone (a dataset whose scope names no sample, reached for that sample)
    names it (``ITEM_SAMPLE_KEY``); one that already names a sample's part is reached for
    that part or not at all. Never more than ``items``: what a mark lists only shrinks."""
    reaches = tuple(reaches)
    reached: list[dict[str, Any]] = []
    for item in items:
        dataset = str(item["dataset"])
        stores = dataset_clickhouse_stores(dataset)
        samples = _item_samples(item)
        part = item.get(ITEM_SAMPLE_KEY)
        whole = False
        parts: set[str] = set()
        for reach in reaches:
            if reach.store not in stores:
                continue
            if reach.sample is not None:
                if samples is None:
                    parts.add(reach.sample)
                elif reach.sample in samples:
                    whole = True
            elif not (reach.but is not None and samples is not None and samples <= {reach.but}):
                whole = True
        base = {"dataset": dataset, "scope": item["scope"]}
        if part is not None:
            if whole or str(part) in parts:
                reached.append({**base, ITEM_SAMPLE_KEY: str(part)})
        elif whole:
            reached.append(base)
        else:
            reached.extend({**base, ITEM_SAMPLE_KEY: sample} for sample in sorted(parts))
    return _listed_items(reached)


def _import_entry_without_sample(entry: Mapping[str, Any], sample: str) -> Mapping[str, Any] | None:
    """An import's own ``import_unfinished`` entry (``ImportMark.entry``) once ``sample`` is
    deleted: each dataset's scope without the sample (``_scope_without_sample``). A dataset
    whose scope named it alone goes from the entry, finished or not: nothing of it can be
    partly written or missing, and none of it is the family's to record. The entry goes
    (None) with its last dataset; one left with finished datasets only stays, for the import
    that completes it to record them (``_clear_family_import_incomplete``). The entry itself
    when no scope names the sample.

    Only an import of a dataset for every sample its scope names removes the entry, and none
    can name a deleted sample, so an entry naming one would stay for good."""
    scopes = entry["scopes"]
    datasets, finished = set(entry["datasets"]), set(entry["finished_datasets"])
    if not any(_names_sample(scope, sample) for scope in scopes.values()):
        return entry
    left_scopes: dict[str, Any] = {}
    gone: set[str] = set()
    for name, scope in scopes.items():
        if not _names_sample(scope, sample):
            left_scopes[str(name)] = scope
            continue
        narrowed = _scope_without_sample(scope, sample)
        if narrowed is None:
            gone.add(str(name))
        else:
            left_scopes[str(name)] = narrowed
    left = datasets - gone
    if not left:
        return None
    return {
        **entry,
        "datasets": sorted(left),
        "finished_datasets": sorted(finished - gone),
        "scopes": {name: left_scopes[name] for name in sorted(left_scopes)},
    }


def _without_sample(entry: Mapping[str, Any], sample: str) -> Mapping[str, Any] | None:
    """An ``import_unfinished`` entry without what it names of ``sample``, a sample that is
    deleted. A whole-family entry loses the sample's items: its own items and its part of a
    family-level dataset (``ITEM_SAMPLE_KEY``); None when nothing is left of a list that had
    items. An import's own entry, which lists datasets with their scopes, loses the sample
    from each scope (``_import_entry_without_sample``). The entry itself when none
    is struck."""
    if not is_whole_family_entry(entry):
        return _import_entry_without_sample(entry, sample)
    listed = entry[WHOLE_FAMILY_KEY]
    left = [
        item
        for item in listed
        if not (item.get(ITEM_SAMPLE_KEY) == sample or _item_samples(item) == {sample})
    ]
    if len(left) == len(listed):
        return entry
    if not left:
        return None
    return {
        **entry,
        "datasets": sorted({item["dataset"] for item in left}),
        "finished_datasets": [],
        WHOLE_FAMILY_KEY: left,
    }


_UNFINISHED_ROW = """
SELECT metadata -> 'import_unfinished' AS unfinished,
       metadata -> 'import_incomplete' AS flag
FROM families
WHERE id = CAST(:family_uuid AS uuid)
FOR NO KEY UPDATE
"""


# The family's metadata with import_unfinished set to :unfinished (a JSON null removes it).
_WITH_UNFINISHED = """
CASE
    WHEN CAST(:unfinished AS jsonb) = 'null'::jsonb
        THEN metadata - 'import_unfinished'
    ELSE jsonb_set(metadata, '{import_unfinished}', CAST(:unfinished AS jsonb), true)
END
"""


@dataclass
class FamilyDeletion:
    """A deletion of a family's data that deletes or rewrites its rows in ClickHouse,
    from its mark to its end.

    ``begin`` writes the deletion's mark (``FamilyWriteMark``, ``DELETION_MARK_PREFIX``)
    before its first ClickHouse write, committed on a connection of its own, listing each
    dataset the family holds (``imported_scopes``) that the deletion may leave partly
    written or missing (``DataReach``): a process that stops anywhere after that write
    leaves the family marked for all of it. As it writes, the deletion records what each
    write reached (``reach``, ``rewrite``). It removes the mark in its own transaction, which
    commits it with everything the deletion changed (``finished``; a deletion of the family
    removes the family, and the mark with it). One that fails leaves the mark listing exactly
    what it may have left partly written or missing, given how far it got, or removes it
    when that is nothing (``failed``)."""

    family_uuid: str
    family_id: str
    mark: FamilyWriteMark
    _reached: list[DataReach] = field(default_factory=list)

    @classmethod
    async def begin(
        cls,
        session: AsyncSession,
        *,
        family_uuid: str,
        family_id: str,
        reaches: Iterable[DataReach],
    ) -> "FamilyDeletion":
        """Mark the family for what the deletion may reach (``reaches``). The family's
        ``imported_scopes`` is read in the caller's transaction, which must hold the
        family's variant-write locks and must not yet have locked the family row: the mark
        is written on a connection of its own, which would wait for that lock. An item of a
        sample that is no longer the family's is left out, as a restore's entry leaves it
        out (``whole_family_entry``): nothing can bring it again. Raises: a deletion that
        cannot mark the family deletes nothing."""
        row = (
            await session.execute(
                text(
                    "SELECT f.metadata -> 'imported_scopes' AS imported_scopes, "
                    "ARRAY(SELECT s.sample_id FROM samples s WHERE s.family_id = f.id) AS sample_ids "
                    "FROM families f WHERE f.id = CAST(:family_uuid AS uuid)"
                ),
                {"family_uuid": family_uuid},
            )
        ).mappings().first()
        members = row.get("sample_ids") if row is not None else None
        family_samples = {str(sample) for sample in members} if isinstance(members, (list, tuple)) else None
        held = [
            {"dataset": dataset, "scope": scope}
            for dataset, scopes in merged_imported_scopes(
                row.get("imported_scopes") if row is not None else None, ()
            ).items()
            for scope in scopes
        ]
        if family_samples is not None:
            held = [
                item
                for item in held
                if (samples := _item_samples(item)) is None or samples & family_samples
            ]
        mark = FamilyWriteMark.listing(DELETION_MARK_PREFIX, reached_items(held, reaches))
        await _write_mark(family_uuid, mark)
        return cls(family_uuid=family_uuid, family_id=family_id, mark=mark)

    def reach(self, reach: DataReach) -> None:
        """A write that may leave ``reach`` partly written or missing begins (a delete): it
        counts from now on, whatever becomes of it."""
        self._reached.append(reach)

    @asynccontextmanager
    async def rewrite(self, *, failed: DataReach, done: DataReach | None = None) -> AsyncIterator[None]:
        """A rewrite that deletes rows and writes them back changed, putting them back when
        it fails (``rewrite_family_structural_variants``; the admin's rewrite of a sample's
        small variants). While it runs, and once it could not put them back, it may leave
        ``failed`` partly written or missing; once it completes, ``done`` (what it
        removed); once it put them back, nothing."""
        self._reached.append(failed)
        try:
            yield
        except (StructuralVariantsNotRestored, SmallVariantsNotRestored):
            raise
        except Exception:
            self._reached.remove(failed)
            raise
        self._reached.remove(failed)
        if done is not None:
            self._reached.append(done)

    async def finished(self, session: AsyncSession, *, deleted_sample: str | None = None) -> None:
        """Remove the mark, in the deletion's own transaction (no commit), which commits it
        with everything the deletion changed. With ``deleted_sample`` (a sample the deletion
        removed), what every other entry and the ``import_incomplete`` flag name of it goes
        too (``_without_sample``, ``flag_without_sample``): nothing of a sample that is gone
        can be missing, and no import or upload can bring its data again to clear them.
        Raises: a deletion whose mark cannot be removed fails."""
        row = (
            await session.execute(text(_UNFINISHED_ROW), {"family_uuid": self.family_uuid})
        ).mappings().first()
        if row is None:  # the family is gone, and the mark with it
            return
        entries = read_unfinished_entries(row["unfinished"])
        changed = entries.pop(self.mark.key, None) is not None
        flag = row["flag"]
        flag_left = flag
        if deleted_sample is not None:
            for key, entry in list(entries.items()):
                left = _without_sample(entry, deleted_sample)
                if left is entry:
                    continue
                changed = True
                if left is None:
                    del entries[key]
                else:
                    entries[key] = left
            flag_left = flag_without_sample(flag, deleted_sample)
        if not changed and flag_left is flag:
            return
        metadata = _WITH_UNFINISHED
        params = {"family_uuid": self.family_uuid, "unfinished": json.dumps(entries or None)}
        if flag_left is not flag:
            metadata = _with_import_flag(_WITH_UNFINISHED)
            params["flag"] = json.dumps(flag_left)
        await session.execute(
            text(f"UPDATE families SET metadata = {metadata} WHERE id = CAST(:family_uuid AS uuid)"),
            params,
        )

    async def failed(self, session: AsyncSession) -> None:
        """After the deletion failed: its transaction is rolled back, and its mark lists
        exactly what its writes may have left partly written or missing (``reached_items``
        of what they reached), or goes when that is nothing (it failed before its first
        ClickHouse write, or each rewrite put back what it deleted). The mark is read and
        written under the family row's lock, and only ever shrinks, so it never lists again
        what a write since struck off. Best-effort: a mark left as written lists more, the
        safe side; the deletion's own error is what the caller raises."""
        try:
            await session.rollback()
            row = (
                await session.execute(text(_UNFINISHED_ROW), {"family_uuid": self.family_uuid})
            ).mappings().first()
            entries = read_unfinished_entries(row["unfinished"] if row is not None else None)
            entry = entries.get(self.mark.key)
            if entry is None:  # the family is gone, or the mark is
                await session.rollback()
                return
            items = reached_items(entry[WHOLE_FAMILY_KEY], self._reached)
            if items:
                entries[self.mark.key] = replace(self.mark, at=entry["at"], items=items).entry()
            else:
                del entries[self.mark.key]
            await session.execute(
                text(f"UPDATE families SET metadata = {_WITH_UNFINISHED} WHERE id = CAST(:family_uuid AS uuid)"),
                {"family_uuid": self.family_uuid, "unfinished": json.dumps(entries or None)},
            )
            await session.commit()
        except Exception:  # the mark stays as written: the family stays marked
            logger.warning(
                "Failed to narrow the mark of a failed deletion of family %s's data",
                self.family_uuid,
                exc_info=True,
            )
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001 - best-effort; nothing else to do
                pass


async def end_failed_deletions(session: AsyncSession, deletions: Iterable[FamilyDeletion]) -> None:
    """``FamilyDeletion.failed`` for each deletion a failed request began."""
    for deletion in deletions:
        await deletion.failed(session)
