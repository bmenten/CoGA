"""The ranking reads the current list of genes known for incomplete penetrance
(``clickhouse_family_ranking._rank_small_variants``, ``gene_penetrance.gene_penetrance_of``).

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
from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from backend.app.services.variant_prioritization import MODE_DOMINANT_INCOMPLETE_PENETRANCE
from backend.tests._family_contexts import proband_context
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.app.services import clickhouse_family_ranking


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

    patch_family_variant_name(monkeypatch, "gene_penetrance_of", on_the_list)
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map", no_constraint)
    both = [MODE_DOMINANT_INCOMPLETE_PENETRANCE]

    ranked = asyncio.run(
        clickhouse_family_ranking._rank_small_variants(
            object(),  # type: ignore[arg-type]
            context=proband_context(),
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
