"""A worker process keeps the classified monogenic NIPT list between requests (``nipt_kept_list``).

- A kept list is the list computed fresh: rows, order, classes, recurrence and counts, on every
  page and in the export; the next page, another page size and the export read it without a
  second load or classification.
- Each input of the list, changed, gives a fresh list: the family's data version, the assembly's
  settled version, the analysis's inputs (artifact list, ClinVar release), the review selection,
  the gene panel's content, the excluded genes' loci, the assay's other samples and families,
  the search and the thresholds.
- The family's own import (a data version of its own on each read) is never served from a kept
  list; another family's running import is (the settled version does not move until it ends:
  the owner's option A), and its end gives a fresh list.
- The panel use is on the audit trail of every request, kept list or not.
- The kept lists hold at most ``MAX_KEPT_LIST_VARIANTS`` classified variants.
- A sign-out never reads a kept list: within ``fresh_nipt_reads`` the kept list is refused, the
  record snapshot (sign-out and drift check) is built within it, and the signed record's NIPT
  section reads the reported variants fresh (``get_family_nipt_record``).

Synthetic data only.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from itertools import count
from typing import Any

import pytest

from backend.app.services import nipt_service, report_signout_service, signout_check
from backend.app.services.clickhouse_family_small_items import ReviewSelection
from backend.app.services.clickhouse_variant_records import PanelFilterConstraints, Region
from backend.app.services.nipt_analysis import NiptQualityThresholds
from backend.app.services.nipt_kept_list import MAX_KEPT_LIST_VARIANTS, fresh_nipt_reads, refuse_kept_list
from backend.tests._clinvar_release_fakes import READ
from backend.tests._nipt_service_fakes import wire_clinvar_release
from backend.tests.test_nipt_pair_service import _gene_sites, _variants, _wire


def _count_computations(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """How many times the list is computed (``_classified_list``): one entry per computation."""
    computations: list[int] = []
    compute = nipt_service._classified_list

    async def counted(*args: Any, **kwargs: Any) -> Any:
        computations.append(1)
        return await compute(*args, **kwargs)

    monkeypatch.setattr(nipt_service, "_classified_list", counted)
    return computations


def _shown(result: Any) -> list[tuple[Any, ...]]:
    """What a list shows of its variants: id, class, confidence, de novo triage and recurrence."""
    items = [*result.variants, *(item for gene in result.recessive_genes for item in gene.variants)]
    return [
        (
            item.record.variant_id,
            item.classification.category,
            item.classification.confidence,
            item.classification.flags,
            item.de_novo.label if item.de_novo else None,
            item.recurrence,
            item.variant_out.model_dump() if item.variant_out else None,
            item.record.annotations,
        )
        for item in items
    ]


def _totals(result: Any) -> tuple[Any, ...]:
    return (
        result.total,
        result.gene_total,
        result.variant_total,
        result.total_is_estimated,
        result.not_classified,
        [(gene.risk.gene, gene.risk.status) for gene in result.recessive_genes],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "search",
    [
        {},
        {"inheritance": "paternal_dominant", "include_not_inherited": True},
        {"inheritance": "maternal_dominant"},
        {"inheritance": "de_novo"},
        {"inheritance": "recessive_at_risk"},
        {"max_unexplained_recurrence": 0},
    ],
)
async def test_a_kept_list_is_the_list_computed_fresh_on_every_page_and_in_the_export(
    monkeypatch: pytest.MonkeyPatch, search: dict[str, Any]
) -> None:
    _wire(monkeypatch, filtered=_gene_sites())
    computations = _count_computations(monkeypatch)

    first = await _variants(page=1, page_size=2, **search)
    second = await _variants(page=2, page_size=2, **search)
    export = await _variants(page=1, page_size=None, **search)
    assert computations == [1]

    nipt_service._KEPT_LISTS.clear()
    fresh_export = await _variants(page=1, page_size=None, **search)
    nipt_service._KEPT_LISTS.clear()
    fresh_second = await _variants(page=2, page_size=2, **search)
    assert computations == [1, 1, 1]

    assert _shown(export) == _shown(fresh_export) and _totals(export) == _totals(fresh_export)
    assert _shown(second) == _shown(fresh_second) and _totals(second) == _totals(fresh_second)
    # The pages are the export's rows, in its order.
    assert [*_shown(first), *_shown(second)] == _shown(export)[: len(_shown(first)) + len(_shown(second))]


@pytest.mark.asyncio
async def test_a_page_of_a_kept_list_leaves_the_kept_variants_as_they_were(monkeypatch: pytest.MonkeyPatch) -> None:
    # Each page gives its own copies their payload: the kept variants hold none, so another page
    # never reads one request's payload.
    _wire(monkeypatch, filtered=_gene_sites())
    await _variants(page=1, page_size=2)
    [kept] = [entry.task.result() for entry in nipt_service._KEPT_LISTS._entries.values()]
    assert all(item.variant_out is None for item in kept.variants)


def _new_family_version(monkeypatch: pytest.MonkeyPatch) -> None:
    async def version(_context: Any) -> str:
        return "2:2"

    monkeypatch.setattr(nipt_service, "_family_small_variant_data_version", version)


def _new_settled_version(monkeypatch: pytest.MonkeyPatch) -> None:
    async def settled(_assembly: str) -> str:
        return "9:9"

    monkeypatch.setattr(nipt_service, "get_assembly_small_variant_settled_version", settled)


def _new_artifact_list(monkeypatch: pytest.MonkeyPatch) -> None:
    async def listed(_session: Any, *, assembly_id: str, assay_key: str) -> dict[str, int]:
        return {"7-400-C-T": 10}

    monkeypatch.setattr(nipt_service, "load_nipt_artifacts", listed)


def _new_clinvar_release(monkeypatch: pytest.MonkeyPatch) -> None:
    wire_clinvar_release(monkeypatch, READ, held={"7-500-G-A": "Pathogenic"})


def _new_review_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    async def selection(*_args: Any, **_kwargs: Any) -> ReviewSelection:
        return ReviewSelection(include=None, exclude={"7-100-A-G"})

    monkeypatch.setattr(nipt_service, "resolve_review_selection", selection)


def _new_panel_content(monkeypatch: pytest.MonkeyPatch) -> None:
    async def constraints(_session: Any, _panel_id: str, *, assembly_id: Any) -> PanelFilterConstraints:
        return PanelFilterConstraints(genes=("GENEA",))

    monkeypatch.setattr(nipt_service, "_fetch_panel_constraints", constraints)


def _new_excluded_gene_loci(monkeypatch: pytest.MonkeyPatch) -> None:
    async def regions(_session: Any, *, gene_query: str, assembly_id: Any) -> list[Region]:
        return [Region("7", 90, 110)]

    monkeypatch.setattr(nipt_service, "_fetch_gene_regions", regions)


def _new_assay_families(monkeypatch: pytest.MonkeyPatch) -> None:
    async def owning(_session: Any, *, sample_ids: Any) -> list[str]:
        return ["assay-family-uuid", "another-assay-family-uuid"]

    async def no_count(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(nipt_service, "sample_families", owning)
    monkeypatch.setattr(nipt_service, "count_cfdna_recurrence", no_count)


def _wire_panel_and_gene_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The gene panel (GENEA and GENEB), the excluded gene's loci (none) and the panel use's
    audit, as read; returns the searches the audit recorded."""
    audited: list[str] = []

    async def constraints(_session: Any, _panel_id: str, *, assembly_id: Any) -> PanelFilterConstraints:
        return PanelFilterConstraints(genes=("GENEA", "GENEB"))

    async def regions(_session: Any, *, gene_query: str, assembly_id: Any) -> list[Region]:
        return [Region("9", 1, 2)]

    async def panel_use(_session: Any, *, context: Any, panel_id: str, user: Any, search: str) -> None:
        audited.append(search)

    monkeypatch.setattr(nipt_service, "_fetch_panel_constraints", constraints)
    monkeypatch.setattr(nipt_service, "_fetch_gene_regions", regions)
    monkeypatch.setattr(nipt_service, "record_family_panel_use", panel_use)
    return audited


_SEARCH = {"query_filters": {"gene": "GENEA,GENEB,GENEC", "panel_id": "panel-1", "exclude_gene": "GENEZ"}}


async def _list(**kwargs: Any) -> Any:
    return await nipt_service.get_family_nipt_variants(
        session=None,  # type: ignore[arg-type]
        family_id="NIPTFAM1",
        user=None,  # type: ignore[arg-type]
        **{**_SEARCH, **kwargs},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        _new_family_version,
        _new_settled_version,
        _new_artifact_list,
        _new_clinvar_release,
        _new_review_selection,
        _new_panel_content,
        _new_excluded_gene_loci,
        _new_assay_families,
    ],
)
async def test_each_changed_input_gives_a_fresh_list(
    monkeypatch: pytest.MonkeyPatch, change: Callable[[pytest.MonkeyPatch], None]
) -> None:
    _wire(monkeypatch, filtered=_gene_sites())
    _wire_panel_and_gene_reads(monkeypatch)
    computations = _count_computations(monkeypatch)
    await _list(page=1, page_size=2)
    await _list(page=2, page_size=2)
    assert computations == [1]

    change(monkeypatch)
    changed = await _list(page=1, page_size=None)
    assert computations == [1, 1]
    nipt_service._KEPT_LISTS.clear()
    assert _shown(changed) == _shown(await _list(page=1, page_size=None))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "search",
    [
        {"min_confidence": 0.9},
        {"categories": [1]},
        {"inheritance": "paternal_dominant"},
        {"max_unexplained_recurrence": 3},
        {"de_novo_priority": "high"},
        {"qc": NiptQualityThresholds(min_cf_dp=10)},
    ],
)
async def test_another_search_or_threshold_is_another_list(monkeypatch: pytest.MonkeyPatch, search: dict[str, Any]) -> None:
    _wire(monkeypatch, filtered=_gene_sites())
    computations = _count_computations(monkeypatch)
    await _variants()
    await _variants(**search)
    await _variants(**search)
    assert computations == [1, 1]


@pytest.mark.asyncio
async def test_every_request_with_a_panel_is_on_the_audit_trail_kept_list_or_not(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, filtered=_gene_sites())
    audited = _wire_panel_and_gene_reads(monkeypatch)
    computations = _count_computations(monkeypatch)
    await _list(page=1, page_size=2)
    await _list(page=2, page_size=2)
    await _list(page=1, page_size=None, panel_search="nipt_variants_export")
    assert computations == [1]
    assert audited == ["nipt_variants", "nipt_variants", "nipt_variants_export"]


@pytest.mark.asyncio
async def test_the_familys_own_running_import_is_never_served_from_a_kept_list(monkeypatch: pytest.MonkeyPatch) -> None:
    # While a write of the family's rows runs, each read of its data version is a value of its
    # own (get_family_small_variant_data_version): no list computed meanwhile is served again.
    _wire(monkeypatch, filtered=_gene_sites())
    reads = count(1)

    async def being_written(_context: Any) -> str:
        return f"1:1:being-written:{next(reads)}"

    monkeypatch.setattr(nipt_service, "_family_small_variant_data_version", being_written)
    computations = _count_computations(monkeypatch)
    await _variants(page=1, page_size=2)
    await _variants(page=2, page_size=2)
    await _variants(page=1, page_size=None)
    assert computations == [1, 1, 1]
    assert not nipt_service._KEPT_LISTS._entries


@pytest.mark.asyncio
async def test_another_familys_running_import_serves_the_kept_list_until_it_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    # The owner's option A: another family's import moves the assembly's settled version when it
    # ends, not when it begins. Meanwhile the kept list is served, its recurrence as it was
    # counted; once the import ends, the list is computed again and its recurrence is the new one.
    from backend.app.services.clickhouse_family_cfdna import CfdnaRecurrence

    settled = {"version": "1:1"}

    async def settled_version(_assembly: str) -> str:
        return settled["version"]

    async def same_family_version(_context: Any) -> str:
        return "1:1"

    def wire(recurrence: dict[str, CfdnaRecurrence]) -> None:
        _wire(monkeypatch, filtered=_gene_sites(), recurrence=recurrence)
        monkeypatch.setattr(nipt_service, "get_assembly_small_variant_settled_version", settled_version)
        monkeypatch.setattr(nipt_service, "_family_small_variant_data_version", same_family_version)

    wire({})
    computations = _count_computations(monkeypatch)
    before = await _variants(max_unexplained_recurrence=0)
    assert "7-500-G-A" in [item.record.variant_id for item in before.variants]

    # The other family's import writes a plasma that carries the allele as an unexplained
    # low-VAF call; its rows are read by a count that runs now, but the kept list is served.
    wire({"7-500-G-A": CfdnaRecurrence(carriers=1, unexplained_low_vaf=1)})
    during = await _variants(max_unexplained_recurrence=0)
    assert computations == [1]
    assert _shown(during) == _shown(before)

    # The import ends: the settled version moves, and the list is fresh.
    settled["version"] = "2:2"
    after = await _variants(max_unexplained_recurrence=0)
    assert computations == [1, 1]
    assert "7-500-G-A" not in [item.record.variant_id for item in after.variants]


@pytest.mark.asyncio
async def test_the_kept_lists_hold_at_most_the_bound_of_classified_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    def classified(size: int) -> Any:
        return nipt_service._ClassifiedList([object()] * size, [], False, {}, frozenset())  # type: ignore[list-item]

    async def computed(size: int) -> Any:
        return classified(size)

    kept = nipt_service._KEPT_LISTS
    third = MAX_KEPT_LIST_VARIANTS // 3
    for index in range(4):
        await kept.result(f"list-{index}", _Inputs(), lambda: computed(third), _same_version)  # type: ignore[arg-type]
    held = [entry.size for entry in kept._entries.values()]
    assert held == [third, third, third] and sum(held) <= MAX_KEPT_LIST_VARIANTS
    # A list larger than the bound on its own is answered, not kept.
    answer = await kept.result("too-large", _Inputs(), lambda: computed(MAX_KEPT_LIST_VARIANTS + 1), _same_version)  # type: ignore[arg-type]
    assert answer.size == MAX_KEPT_LIST_VARIANTS + 1
    assert "too-large" not in kept._entries
    assert sum(entry.size for entry in kept._entries.values()) <= MAX_KEPT_LIST_VARIANTS


class _Inputs:
    data_version = "1:1"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Inputs)


async def _same_version() -> str:
    return "1:1"


# --- Never in a sign-out --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_kept_list_is_refused_within_fresh_nipt_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, filtered=_gene_sites())
    refuse_kept_list()
    with fresh_nipt_reads():
        with pytest.raises(RuntimeError, match="never a kept NIPT list"):
            await _variants()
    assert (await _variants()).total


@pytest.mark.asyncio
async def test_the_record_snapshot_of_a_sign_out_and_of_its_drift_check_is_built_within_fresh_nipt_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Both the sign-out and its drift check (signout_check) build the snapshot with
    # build_report_snapshot, the only caller of its body.
    refused: list[bool] = []

    async def body(*_args: Any, **_kwargs: Any) -> Any:
        try:
            refuse_kept_list()
        except RuntimeError:
            refused.append(True)
        return "snapshot"

    monkeypatch.setattr(report_signout_service, "_report_snapshot", body)
    snapshot = await report_signout_service.build_report_snapshot(None, family_id="F1", user=None)  # type: ignore[arg-type]
    assert snapshot == "snapshot" and refused == [True]
    source = inspect.getsource(report_signout_service)
    assert source.count("await _report_snapshot(") == 1
    assert source.count("await build_report_snapshot(") == 1
    assert inspect.getsource(signout_check).count("await build_report_snapshot(") == 1


@pytest.mark.asyncio
async def test_the_signed_records_nipt_section_reads_the_reported_variants_fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.tests import test_signed_record_nipt as signed

    signed._wire(monkeypatch)
    fresh: list[list[str]] = []
    record = nipt_service.get_family_nipt_record

    async def fresh_record(*args: Any, **kwargs: Any) -> Any:
        fresh.append(sorted(kwargs["variant_ids"]))
        return await record(*args, **kwargs)

    async def no_kept_list(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the signed record read a kept NIPT list")

    monkeypatch.setattr(signed.srn, "get_family_nipt_record", fresh_record)
    monkeypatch.setattr(nipt_service._KEPT_LISTS, "result", no_kept_list)
    with fresh_nipt_reads():
        section = await signed._section(["7-100-A-G"])
    assert fresh == [["7-100-A-G"]]
    assert [entry["variant_id"] for entry in section["variants"]] == ["7-100-A-G"]
