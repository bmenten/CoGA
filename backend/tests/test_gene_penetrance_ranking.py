"""The ranking reads the current list of genes known for incomplete penetrance
(``clickhouse_family_variants._rank_small_variants``, ``gene_penetrance.gene_penetrance_of``).

A variant of a gene on the list whose mode is dominant with incomplete penetrance weighs as
dominant, and its priority says the gene is on the list; the same mode in a gene the list does
not name keeps its own weight. The list is asked once, for every candidate's gene. ClickHouse,
the list and the gene profiles are stood in for. Synthetic genes only.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.schemas import GenePenetranceGeneOut
from backend.app.services import clickhouse_family_variants as cfv
from backend.app.services.analysis_scope import WHOLE_FAMILY_SCOPE
from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.variant_prioritization import MODE_DOMINANT_INCOMPLETE_PENETRANCE


def _context() -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="F1",
        project_ids=["project-uuid"],
        sample_rows=[{"sample_uuid": "uuid-S1", "sample_id": "S1", "role": "proband", "clinical_status": "affected"}],
        sample_uuid_to_name={"uuid-S1": "S1"},
        sample_name_to_uuid={"S1": "uuid-S1"},
        affected_sample_names=["S1"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        scope=WHOLE_FAMILY_SCOPE,
    )


def _record(variant_id: str, gene: str) -> SmallVariantRecord:
    chrom, pos, ref, alt = variant_id.split("-")
    return SmallVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chrom,
        start=int(pos),
        end=int(pos),
        ref=ref,
        alt=alt,
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=[gene],
        annotations=[{"gene": gene, "impact": "HIGH"}],
        calls=[SmallVariantCall(sample="S1", gt="0/1", gq=None, dp=None, af=[], ad=[], ps=None)],
    )


def test_a_gene_on_the_list_weighs_an_unaffected_carrier_as_dominant(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[list[str]] = []

    async def on_the_list(_session: Any, symbols: Any) -> dict[str, GenePenetranceGeneOut]:
        asked.append(sorted(symbols))
        return {"PENA": GenePenetranceGeneOut(gene_symbol="PENA")}

    async def no_constraint(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(cfv, "gene_penetrance_of", on_the_list)
    monkeypatch.setattr(cfv, "_fetch_gene_constraint_metric_map", no_constraint)
    both = [MODE_DOMINANT_INCOMPLETE_PENETRANCE]

    ranked = asyncio.run(
        cfv._rank_small_variants(
            object(),  # type: ignore[arg-type]
            context=_context(),
            records=[_record("1-100-G-A", "Pena"), _record("1-200-G-A", "OTHERA")],
            segregation_modes={"1-100-G-A": both, "1-200-G-A": both},
            patient_terms=[],
            term_labels={},
            clinvar_coga_release=None,
        )
    )

    flagged, unlisted = ranked["1-100-G-A"], ranked["1-200-G-A"]
    assert (flagged.segregation_weight, flagged.incomplete_penetrance_gene) == (0.85, True)
    assert (unlisted.segregation_weight, unlisted.incomplete_penetrance_gene) == (0.7, False)
    assert flagged.segregation_modes == unlisted.segregation_modes == both
    assert asked == [["OTHERA", "Pena"]]
