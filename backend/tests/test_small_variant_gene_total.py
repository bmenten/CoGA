"""The gene total of a family small-variant page, read directly from ``SNV_INDEL/entries``
(``small_variant_gene_total``): the query reads stored ``primary_gene`` / ``primary_gene_id``
columns in SQL without touching ``SNV_INDEL/variants/details`` or parsing annotation JSON."""

from __future__ import annotations

from typing import Any

import pytest
from clickhouse_connect.driver.binding import bind_query

from backend.app.services.clickhouse_variant_records import PanelFilterConstraints, SmallVariantCall, SmallVariantRecord
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services.small_variant_gene_keys import _gene_count, _gene_match_keys, _primary_gene_keys_of
from backend.app.services.small_variant_gene_total import (
    gene_key_rows_query,
    gene_total_from_pairs,
)
from backend.app.services.variant_query_common import _SMALL_COUNT_LIMIT
from backend.app.services import clickhouse_family_small_items
from backend.app.services import clickhouse_family_small_pages
from backend.tests._family_variant_patching import patch_family_variant_name


def _context() -> FamilyMetadataContext:
    names = ("PROBAND", "MOTHER", "FATHER")
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAMILY",
        project_ids=["project-uuid"],
        sample_rows=[{"sample_id": name, "role": "proband" if name == "PROBAND" else "parent"} for name in names],
        sample_uuid_to_name={f"uuid-{name}": name for name in names},
        sample_name_to_uuid={name: f"uuid-{name}" for name in names},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _annotation(gene: str | None, gene_id: str | None = None, **fields: Any) -> dict[str, Any]:
    return {key: value for key, value in {"gene": gene, "gene_id": gene_id, **fields}.items() if value is not None}


# Each variant: its key, its stored annotations (None: stored without a set), its entry's gene
# symbols. The primary annotation is the first best-ranked (MANE, canonical, impact) in the set's
# order; a set without a gene falls back to the entry's first symbol; a renamed gene's old and new
# symbols under one id are one gene; a variant without a gene counts toward none.
_VARIANTS: list[tuple[int, list[dict[str, Any]] | None, list[str]]] = [
    (1, [_annotation("GENE1", "ENSG1", impact="LOW"), _annotation("GENE2", "ENSG2", impact="HIGH")], ["GENE1"]),
    (2, [_annotation("GENE3", "ENSG3", canonical=True), _annotation("GENE4", "ENSG4", canonical=True)], []),
    (3, [_annotation("GENE5", "ENSG5", mane_select=True, impact="MODIFIER"), _annotation("GENE6", impact="HIGH")], []),
    (4, [_annotation(None, impact="MODERATE")], ["FALLBACK"]),
    (5, None, ["UNSTORED"]),
    (6, [_annotation("OLDNAME", "ENSG7")], []),
    (7, [_annotation("NEWNAME", "ENSG7")], []),
    (8, [], []),
    (9, [_annotation("GENE2", "ENSG2")], []),
]


def _record(key: int, annotations: list[dict[str, Any]] | None, gene_symbols: list[str]) -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=key,
        variant_id=f"v{key}",
        chr="1",
        start=key,
        end=key,
        ref="A",
        alt="G",
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=gene_symbols,
        annotations=list(annotations or []),
        calls=[SmallVariantCall(sample="PROBAND", gt="0/1", gq=40, dp=30, af=[], ad=[], ps=None)],
        annotation_version="current",
        annotation_set_hash=None if annotations is None else 1000 + key,
    )


def _stored_primary_pairs() -> list[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for _key, variant_annotations, symbols in _VARIANTS:
        gene, gene_id = _primary_gene_keys_of(variant_annotations or [], symbols)
        if gene or gene_id:
            pairs.add((gene or "", gene_id or ""))
    return sorted(pairs)


def test_the_gene_total_matches_the_gene_count_of_listed_records() -> None:
    listed = _gene_count(map(_gene_match_keys, (_record(*variant) for variant in _VARIANTS)))
    from_entries = gene_total_from_pairs(_stored_primary_pairs())
    # GENE2 (twice), GENE3 (first canonical), GENE5 (MANE), FALLBACK, UNSTORED, ENSG7 (OLDNAME+NEWNAME).
    assert listed == from_entries == 6


def test_the_query_reads_primary_gene_columns_without_details_or_json() -> None:
    query = gene_key_rows_query("`GRCh38/SNV_INDEL/entries`", ["e.family_guid = %(family_guid)s", "e.sign = 1"])
    assert "SELECT DISTINCT primary_gene, primary_gene_id" in query
    assert "argMin(\n                        tuple(e.primary_gene, e.primary_gene_id)" in query
    assert "e.source\n                    ) AS picked" in query
    assert "WHERE e.family_guid = %(family_guid)s AND e.sign = 1" in query
    assert "GROUP BY e.key" in query and "ORDER BY xpos, key" in query
    assert "LIMIT %(limit)s OFFSET %(offset)s" in query
    assert "calls.gt" not in query and "calls.metrics" not in query and "annotationsJson" not in query


def _unscoped() -> clickhouse_family_small_items._SmallVariantScope:
    return clickhouse_family_small_items._SmallVariantScope(
        panel_constraints=PanelFilterConstraints(),
        review_variant_ids=None,
        excluded_review_variant_ids=[],
        include_review_filter_active=False,
        include_regions=[],
        exclude_regions=[],
        exclude_gene_regions=[],
        exclude_gene_terms=[],
    )


@pytest.mark.asyncio
async def test_the_gene_total_runs_in_one_entries_query_without_reading_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, Any]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        queries.append((query, dict(params)))
        assert "variants/details" not in query
        return _stored_primary_pairs()

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", fake_execute_clickhouse)
    filters = SmallVariantQueryFilters(page=1, page_size=100, max_gnomad_af=0.01)

    assert await clickhouse_family_small_pages._fetch_small_variant_gene_total(_context(), filters, _unscoped()) == 6

    assert len(queries) == 1
    rows_query, rows_params = queries[0]
    assert rows_params["limit"] == _SMALL_COUNT_LIMIT and rows_params["offset"] == 0
    assert "lowerUTF8(e.source) NOT IN %(imputed_sources)s" in rows_query
    assert "%(" not in bind_query(rows_query, rows_params)[0]
