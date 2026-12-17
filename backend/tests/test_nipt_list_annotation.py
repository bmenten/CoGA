"""The monogenic NIPT variant list reads its search's records without their annotation and
annotates those whose annotation a step reads, before that step (nipt_list_annotation): the de
novo triage, the recurrence filter's protection, the recessive pairing and the page. The listed
artefacts' protection is the family analysis's, which reads their annotation itself. Each test gives an annotation that changes the step's outcome,
so a step that read a record not yet annotated would answer otherwise. The fakes answer a
calls-only load without annotation (``_nipt_service_fakes.as_loaded``). Synthetic data only."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import pytest

from backend.app.services import nipt_list_annotation
from backend.app.services.clickhouse_family_cfdna import CfdnaRecurrence
from backend.app.services.clickhouse_variant_records import SmallVariantRecord
from backend.app.services.nipt_list_annotation import ListAnnotation
from backend.tests._nipt_service_fakes import as_loaded, wire_annotation
from backend.tests.test_nipt_pair_service import _gene_sites, _variants, _wire


def _annotated_ids(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The variant ids of each annotation read the list makes, as made (after ``_wire``)."""
    reads: list[list[str]] = []
    annotate = nipt_list_annotation.annotate_small_variant_records

    async def counted(context: Any, records: Sequence[SmallVariantRecord]) -> list[SmallVariantRecord]:
        reads.append([record.variant_id for record in records])
        return await annotate(context, records)

    monkeypatch.setattr(nipt_list_annotation, "annotate_small_variant_records", counted)
    return reads


@pytest.mark.asyncio
async def test_the_list_annotates_the_page_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, filtered=_gene_sites())
    reads = _annotated_ids(monkeypatch)
    result = await _variants(page=2, page_size=2)
    assert [item.record.variant_id for item in result.variants] == ["7-300-A-G", "7-400-C-T"]
    assert reads == [["7-300-A-G", "7-400-C-T"]]
    # Served with its annotation: the de novo candidate's on the last page.
    [last] = (await _variants(page=3, page_size=2)).variants
    assert last.record.annotations == [{"impact": "MODERATE", "gnomad_af": None}]


@pytest.mark.asyncio
async def test_a_listed_artefact_its_annotation_calls_common_stays_in(monkeypatch: pytest.MonkeyPatch) -> None:
    sites = _gene_sites()
    sites[2].annotations = [{"gnomad_af": 0.2}]
    _wire(monkeypatch, filtered=sites, artifacts={"7-300-A-G"})
    reads = _annotated_ids(monkeypatch)
    await _variants(page_size=1)
    # The family's analysis judged the listed allele with its annotation: the list annotates
    # the page alone.
    assert reads == [["7-100-A-G"]]
    every = {item.record.variant_id: item for item in (await _variants()).variants}
    assert "artifact_list_protected" in every["7-300-A-G"].classification.flags


@pytest.mark.asyncio
async def test_the_de_novo_triage_reads_the_candidates_annotation(monkeypatch: pytest.MonkeyPatch) -> None:
    sites = _gene_sites()
    sites[4].annotations = [{"impact": "HIGH", "gnomad_af": 0.2}]
    _wire(monkeypatch, filtered=sites)
    [candidate] = (await _variants(inheritance="de_novo")).variants
    assert candidate.de_novo is not None
    assert {"impact HIGH", "common in the population"} <= set(candidate.de_novo.reasons)
    assert "very rare" not in candidate.de_novo.reasons


@pytest.mark.asyncio
async def test_the_recurrence_filter_reads_the_protection_of_the_annotation(monkeypatch: pytest.MonkeyPatch) -> None:
    sites = _gene_sites()
    sites[4].annotations = [{"impact": "MODERATE", "gnomad_af": 0.2}]
    recurrent = CfdnaRecurrence(carriers=3, unexplained_low_vaf=3, unexplained_median_vaf=0.012)
    _wire(monkeypatch, filtered=sites, recurrence={"7-500-G-A": recurrent}, other_samples=20)
    result = await _variants(max_unexplained_recurrence=0, page_size=1)
    # Common in the population: no recurrent artefact, whatever its count.
    assert result.total == 5
    [kept] = (await _variants(max_unexplained_recurrence=0, page=5, page_size=1)).variants
    assert kept.record.variant_id == "7-500-G-A"
    assert kept.recurrence is not None and kept.recurrence.protection == "common"


@pytest.mark.asyncio
async def test_the_recessive_pairing_reads_each_carriers_gene(monkeypatch: pytest.MonkeyPatch) -> None:
    sites = _gene_sites()
    # Without annotation each variant is in its entry's gene; the primary annotation's
    # gene id joins the mother's GENEB allele to GENEA, the father's allele beside it.
    for site in sites[:3]:
        site.annotations = [{"gene": "GENEA", "gene_id": "ENSG0A"}]
    _wire(monkeypatch, filtered=sites)
    genes = {gene.risk.gene: gene for gene in (await _variants(inheritance="recessive_at_risk")).recessive_genes}
    assert [item.record.variant_id for item in genes["GENEA"].variants] == ["7-100-A-G", "7-200-C-T", "7-300-A-G"]


@dataclass
class _Item:
    record: SmallVariantRecord


@pytest.mark.asyncio
async def test_a_record_is_annotated_once(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = _gene_sites()
    wire_annotation(monkeypatch, stored)
    reads = _annotated_ids(monkeypatch)
    annotation = ListAnnotation(context=None)  # type: ignore[arg-type]
    items = [_Item(record) for record in as_loaded(stored, annotated=False)]
    await annotation.items(items[4:])
    assert items[4].record == stored[4]
    await annotation.items(items)
    await annotation.items(items)
    assert [item.record for item in items] == stored
    assert reads == [["7-500-G-A"], ["7-100-A-G", "7-200-C-T", "7-300-A-G", "7-400-C-T"]]
