"""The samples with calls behind a family list's members without calls, kept per family data
version (``small_variant_called_samples``): served again without a read while the version
holds, read anew when it moves, never kept from a read a write overlapped."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from backend.app.services import small_variant_called_samples as called
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.small_variant_called_samples import (
    CalledSamples,
    called_samples_of,
    kept_called_samples,
)
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.app.services import clickhouse_family_genotypes


class _Store:
    """A data version and the reads made, as a test moves them."""

    def __init__(self, *versions: str | None) -> None:
        self.versions = list(versions)
        self.reads = 0

    async def version(self) -> str | None:
        return self.versions.pop(0) if len(self.versions) > 1 else self.versions[0]

    async def read(self) -> CalledSamples:
        self.reads += 1
        return CalledSamples(self.reads, frozenset({f"read {self.reads}"}))


@pytest.mark.asyncio
async def test_an_answer_is_served_again_while_the_version_holds() -> None:
    store = _Store("1:5")
    first = await kept_called_samples("q", {"family_guid": "f"}, data_version=store.version, read=store.read)
    second = await kept_called_samples("q", {"family_guid": "f"}, data_version=store.version, read=store.read)
    assert first == second == CalledSamples(1, frozenset({"read 1"}))
    assert store.reads == 1


@pytest.mark.asyncio
async def test_another_version_query_or_parameter_is_read_anew() -> None:
    store = _Store("1:5")
    await kept_called_samples("q", {"family_guid": "f"}, data_version=store.version, read=store.read)
    await kept_called_samples("q", {"family_guid": "g"}, data_version=store.version, read=store.read)
    await kept_called_samples("other", {"family_guid": "f"}, data_version=store.version, read=store.read)
    store.versions = ["2:9"]
    moved = await kept_called_samples("q", {"family_guid": "f"}, data_version=store.version, read=store.read)
    assert store.reads == 4 and moved.sites == 4


@pytest.mark.asyncio
async def test_a_read_a_write_overlapped_is_not_kept() -> None:
    # The version moves while the answer is read: it is served, not kept.
    store = _Store("1:5", "2:9", "2:9")
    await kept_called_samples("q", {}, data_version=store.version, read=store.read)
    await kept_called_samples("q", {}, data_version=store.version, read=store.read)
    assert store.reads == 2


@pytest.mark.asyncio
async def test_without_a_version_every_answer_is_read() -> None:
    store = _Store(None)
    await kept_called_samples("q", {}, data_version=store.version, read=store.read)
    await kept_called_samples("q", {}, data_version=store.version, read=store.read)
    assert store.reads == 2


@pytest.mark.asyncio
async def test_the_least_recently_used_answer_leaves_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(called, "_KEPT_ANSWERS", 2)
    store = _Store("1:5")
    for query in ("a", "b", "a", "c"):
        await kept_called_samples(query, {}, data_version=store.version, read=store.read)
    assert store.reads == 3
    await kept_called_samples("a", {}, data_version=store.version, read=store.read)
    assert store.reads == 3
    await kept_called_samples("b", {}, data_version=store.version, read=store.read)
    assert store.reads == 4


def test_the_answer_of_no_row_is_no_site() -> None:
    assert called_samples_of([]) == CalledSamples(0, frozenset())
    assert called_samples_of([(None, None)]) == CalledSamples(0, frozenset())
    assert called_samples_of([(12, ["MOTHER", "FATHER"])]) == CalledSamples(12, frozenset({"MOTHER", "FATHER"}))


def _family_context() -> FamilyMetadataContext:
    roles = (("PROBAND", "proband", "affected"), ("MOTHER", "mother", "unaffected"), ("FATHER", "father", "unaffected"))
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAMILY",
        project_ids=["project-uuid"],
        sample_rows=[{"sample_id": name, "role": role, "clinical_status": status} for name, role, status in roles],
        sample_uuid_to_name={f"uuid-{name}": name for name, *_ in roles},
        sample_name_to_uuid={name: f"uuid-{name}" for name, *_ in roles},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


@pytest.mark.asyncio
async def test_the_list_reads_its_members_without_calls_once_per_data_version(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[dict[str, Any]] = []
    version = {"now": "1:5"}

    async def fake_execute_clickhouse(query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        reads.append(dict(params))
        return [(2_000, ["PROBAND"])]

    async def data_version(_context: object) -> str:
        return version["now"]

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", fake_execute_clickhouse)
    patch_family_variant_name(monkeypatch, "_family_small_variant_data_version", data_version)
    context = _family_context()

    def names(members: list[Any]) -> list[str]:
        return [member.sample_id for member in members]

    assert names(await clickhouse_family_genotypes.family_members_without_calls(context, source=None)) == ["MOTHER", "FATHER"]
    assert names(await clickhouse_family_genotypes.family_members_without_calls(context, source=None)) == ["MOTHER", "FATHER"]
    assert len(reads) == 1
    # A member hidden is left out at once.
    hidden = dataclasses.replace(
        context,
        sample_rows=[row for row in context.sample_rows if row["sample_id"] != "MOTHER"],
        sample_name_to_uuid={name: uuid for name, uuid in context.sample_name_to_uuid.items() if name != "MOTHER"},
    )
    assert names(await clickhouse_family_genotypes.family_members_without_calls(hidden, source=None)) == ["FATHER"]
    # Another callset is another read; a write of the family's variants moves the version.
    await clickhouse_family_genotypes.family_members_without_calls(context, source="glimpse2")
    version["now"] = "2:9"
    await clickhouse_family_genotypes.family_members_without_calls(context, source=None)
    assert [params.get("source") for params in reads[-2:]] == ["glimpse2", None]
