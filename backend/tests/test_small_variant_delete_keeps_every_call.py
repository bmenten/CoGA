"""Deleting a sample rewrites the family's small variants from the stored rows (unit, fakes).

``DELETE /admin/samples/{sample_id}`` removes the sample's small-variant calls by rewriting the
family's ``SNV_INDEL/entries`` rows inside ClickHouse (``small_variant_entry_rewrite``): it
stages them (the family-wide delete's scope, every column as stored), deletes them, and writes
them back without that sample's calls with one ``INSERT … SELECT`` from the staging partition,
which is also what a failed step puts back. It never reads them through the family view,
which leaves out the imputed callsets, inactive members' calls and rows under projects the
family has left, and normalises the genotype, the allele fractions and the annotation
version. These tests pin the statements and their order; the rows they store are compared
with a reference model in Python in ``test_small_variant_entry_rewrite_clickhouse``, and
``test_e2e_small_variant_delete_keeps_every_call`` shows the deletion end to end.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import admin_service, small_variant_entry_rewrite
from backend.app.services.clickhouse_variant_storage import SmallVariantsNotRestored
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests._deletion_mark_fakes import UnmarkedDeletion

_ENTRIES = "coga.`GRCh38/SNV_INDEL/entries`"
_STAGING = "coga.`GRCh38/SNV_INDEL/entries_staging`"


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Every statement the rewrite sends, and every storage step it takes, in order."""
    state: dict[str, Any] = {"steps": [], "fail": ()}

    async def execute(query: str, params: dict[str, Any] | None = None, data=None, *, retry: bool = True):
        state["steps"].append(("sql", " ".join(query.split()), dict(params or {}), retry))
        if any(marker in query for marker in state["fail"]):
            raise RuntimeError("ClickHouse went away")
        return [("PROBAND",), ("SIB",)] if "arrayJoin" in query else []

    async def ready(*_args: Any) -> None:
        return None

    monkeypatch.setattr(small_variant_entry_rewrite, "_execute", execute)
    monkeypatch.setattr(small_variant_entry_rewrite, "ensure_clickhouse_variant_tables", ready)
    for name in ("begin_family_small_variant_write", "refresh_family_small_variant_summaries",
                 "drop_staged_family_small_variant_entries"):
        monkeypatch.setattr(small_variant_entry_rewrite, name, _recorder(state, name))
    return state


def _recorder(state: dict[str, Any], name: str):
    async def record(_assembly: str, family: str) -> None:
        state["steps"].append((name, family))

    return record


def _sql(state: dict[str, Any]) -> list[str]:
    return [step[1] for step in state["steps"] if step[0] == "sql"]


@pytest.mark.asyncio
async def test_staging_copies_the_family_wide_deletes_scope_as_stored(storage) -> None:
    held = await small_variant_entry_rewrite.stage_family_small_variant_entries("GRCh38", "family-uuid")

    assert held == {"PROBAND", "SIB"}
    # What an earlier rewrite left staged goes first.
    assert storage["steps"][0] == ("drop_staged_family_small_variant_entries", "family-uuid")
    copy, samples = _sql(storage)
    assert copy.startswith(f"INSERT INTO {_STAGING} (`key`, `variantId`")
    assert f"'stored', 0 FROM {_ENTRIES} WHERE family_guid = %(family_guid)s AND sign = 1" in copy
    assert "`calls.metrics`, `sign`, staged, seq" in copy
    # An INSERT … SELECT is never sent twice: a second run would stage the rows twice.
    assert storage["steps"][1][3] is False
    assert "staged = 'stored'" in samples


@pytest.mark.asyncio
async def test_a_source_scoped_stage_copies_that_callset_alone(storage) -> None:
    await small_variant_entry_rewrite.stage_family_small_variant_entries("GRCh38", "family-uuid", source="mito")

    copy = _sql(storage)[0]
    assert copy.endswith("WHERE family_guid = %(family_guid)s AND source = %(source)s AND sign = 1")
    assert storage["steps"][1][2] == {"family_guid": "family-uuid", "source": "mito"}


@pytest.mark.asyncio
async def test_the_rewrite_is_one_write_that_deletes_synchronously_and_writes_the_merged_rows(storage) -> None:
    await small_variant_entry_rewrite.rewrite_staged_family_small_variants(
        "GRCh38", "family-uuid", source=None, replaced={"SIB"}
    )

    names = [step[0] for step in storage["steps"]]
    assert names == [
        "begin_family_small_variant_write",
        "sql",
        "sql",
        "refresh_family_small_variant_summaries",
        "drop_staged_family_small_variant_entries",
    ]
    _, delete, delete_params, _ = storage["steps"][1]
    assert delete == (
        f"ALTER TABLE {_ENTRIES} DELETE WHERE family_guid = %(family_guid)s SETTINGS mutations_sync = 1"
    )
    assert delete_params["replaced"] == ["SIB"]
    _, insert, insert_params, retry = storage["steps"][2]
    assert insert.startswith(f"INSERT INTO {_ENTRIES} (`key`,")
    assert f"FROM {_STAGING} WHERE family_guid = %(family_guid)s GROUP BY project_guid, xpos, key, source" in insert
    assert "SETTINGS optimize_aggregation_in_order = 1" in insert
    assert insert_params == {"replaced": ["SIB"], "family_guid": "family-uuid"}
    assert retry is False


@pytest.mark.asyncio
async def test_a_failed_rewrite_puts_the_staged_rows_back_and_raises_its_error(storage) -> None:
    storage["fail"] = ("groupArrayIf",)
    with pytest.raises(RuntimeError, match="ClickHouse went away"):
        await small_variant_entry_rewrite.rewrite_staged_family_small_variants(
            "GRCh38", "family-uuid", source="clair3", replaced={"SIB"}
        )

    names = [step[0] for step in storage["steps"]]
    assert names == [
        "begin_family_small_variant_write",
        "sql",  # the delete
        "sql",  # the merged rows: failed
        "sql",  # the delete again
        "sql",  # the stored rows back
        "refresh_family_small_variant_summaries",
        "drop_staged_family_small_variant_entries",
    ]
    restore = storage["steps"][4][1]
    # Unmerged: a row stored twice comes back as two rows, each with its own calls.
    assert restore.endswith(
        f"FROM {_STAGING} WHERE family_guid = %(family_guid)s AND staged = 'stored' "
        "SETTINGS optimize_on_insert = 0"
    )
    assert "source = %(source)s" in storage["steps"][3][1]


@pytest.mark.asyncio
async def test_rows_that_cannot_be_put_back_stay_staged(storage) -> None:
    storage["fail"] = (f"INSERT INTO {_ENTRIES}",)
    with pytest.raises(SmallVariantsNotRestored) as raised:
        await small_variant_entry_rewrite.rewrite_staged_family_small_variants(
            "GRCh38", "family-uuid", source=None, replaced={"SIB"}
        )

    assert raised.value.source is None
    assert str(raised.value.__cause__) == "ClickHouse went away"
    assert ("drop_staged_family_small_variant_entries", "family-uuid") not in storage["steps"]


# --- the admin's deletion -----------------------------------------------------------------


class _Result:
    def fetchall(self) -> list[Any]:
        return []

    def scalars(self) -> Any:
        class _S:
            def all(self) -> list[str]:
                return ["uuid-sib"]

        return _S()


class _Session:
    async def execute(self, *_args, **_kwargs) -> _Result:
        return _Result()

    async def commit(self) -> None:
        return None


def _context() -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM",
        project_ids=["project-uuid"],
        sample_rows=[],
        sample_uuid_to_name={"uuid-proband": "PROBAND", "uuid-sib": "SIB"},
        sample_name_to_uuid={"PROBAND": "uuid-proband", "SIB": "uuid-sib"},
        affected_sample_names=[],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


@pytest.mark.asyncio
async def test_whole_sample_delete_rewrites_every_callset_without_the_samples_calls(monkeypatch) -> None:
    steps: list[tuple[Any, ...]] = []

    async def sample_row(_session, _sample_id):
        return {"sample_uuid": "uuid-sib", "sample_id": "SIB", "family_uuid": "family-uuid", "family_id": "FAM"}

    async def sample_rows(_session, family_uuids):
        return {family_uuid: [] for family_uuid in family_uuids}

    async def contexts(_session, **_kwargs):
        return [_context()]

    async def stage(assembly, family, *, source=None):
        steps.append(("stage", assembly, family, source))
        return {"SIB", "PROBAND"}

    async def rewrite(assembly, family, *, source, replaced):
        steps.append(("rewrite", assembly, family, source, set(replaced)))

    async def no_structural_rows(contexts, _sample_row):
        return [(context, [], []) for context in contexts]

    async def nothing(*_args, **_kwargs):
        return 0

    async def no_files(*_args, **_kwargs):
        return []

    async def no_pedigree(*_args, **_kwargs):
        return {"members": [], "relationships": []}

    for name, fake in {
        "_sample_row_or_404": sample_row,
        "_sample_rows_by_family": sample_rows,
        "_family_assembly_contexts": contexts,
        "stage_family_small_variant_entries": stage,
        "rewrite_staged_family_small_variants": rewrite,
        "_structural_variant_rows_without_sample": no_structural_rows,
        "rewrite_family_structural_variants": nothing,
        "delete_interval_tracks": nothing,
        "delete_interval_track_sources": nothing,
        "count_family_small_variants": nothing,
        "count_family_structural_variants": nothing,
        "sample_managed_files": no_files,
        "record_phenotypes_deleted_with_sample": nothing,
        # The pedigree change of the delete is not what this test reads, nor its mark
        # (test_deletions_mark_the_family.py).
        "read_structure_snapshot": no_pedigree,
        "record_structure_change": nothing,
        "FamilyDeletion": UnmarkedDeletion,
    }.items():
        monkeypatch.setattr(admin_service, name, fake)

    await admin_service.delete_sample_with_data(_Session(), "SIB", True)  # type: ignore[arg-type]

    # Every callset is staged and rewritten (the imputed one the view never reads included),
    # without the sample's calls.
    assert steps == [
        ("stage", "GRCh38", "family-uuid", None),
        ("rewrite", "GRCh38", "family-uuid", None, {"SIB"}),
    ]
