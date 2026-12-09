"""The gene total of a family small-variant page, read narrowly (``small_variant_gene_total``):
the query reads the list's rows and only the columns that decide a variant's gene, and the total
is the gene count of the records the list would read from those rows."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest
from clickhouse_connect.driver.binding import bind_query

from backend.app.services.small_variant_gene_keys import _gene_count, _gene_match_keys
from backend.app.services.variant_query_common import _SMALL_COUNT_LIMIT
from backend.app.services.clickhouse_variant_records import PanelFilterConstraints, SmallVariantCall, SmallVariantRecord
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services.small_variant_gene_total import (
    GeneKeyRow,
    gene_key_rows,
    gene_key_rows_query,
    gene_total,
)
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.app.services import clickhouse_family_small_items
from backend.app.services import clickhouse_family_small_pages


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


def _set_hash(key: int, annotations: list[dict[str, Any]] | None) -> int | None:
    return None if annotations is None else 1000 + key


def _record(key: int, annotations: list[dict[str, Any]] | None, gene_symbols: list[str]) -> SmallVariantRecord:
    """The record the list reads for a variant: annotated from its stored set (none without one)."""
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
        annotation_set_hash=_set_hash(key, annotations),
    )


def _details() -> dict[tuple[int, str, int], dict[str, Any]]:
    return {
        (key, "current", set_hash): {"rsid": None, "annotations_json": json.dumps({"annotations": annotations})}
        for key, annotations, _symbols in _VARIANTS
        if (set_hash := _set_hash(key, annotations)) is not None
    }


def _stored_rows() -> list[tuple[Any, ...]]:
    return [
        (key, "current", _set_hash(key, annotations), symbols, ["PROBAND", "MOTHER"])
        for key, annotations, symbols in _VARIANTS
    ]


def test_the_gene_total_is_the_gene_count_of_the_records_the_list_reads() -> None:
    listed = _gene_count(map(_gene_match_keys, (_record(*variant) for variant in _VARIANTS)))
    narrow = gene_total(gene_key_rows(_stored_rows(), _context().sample_name_to_uuid), _details())
    # GENE2 (twice), GENE3 (the first canonical), GENE5 (MANE), FALLBACK, UNSTORED, ENSG7.
    assert listed == narrow == 6


def test_a_row_without_a_call_of_a_shown_member_is_no_variant_of_the_list() -> None:
    rows = [
        (1, "current", 11, ["A"], ["HIDDEN"]),
        (2, "current", 12, ["B"], ["", " "]),
        (3, None, None, ["C"], [" PROBAND "]),
    ]
    assert gene_key_rows(rows, _context().sample_name_to_uuid) == [GeneKeyRow(None, ["C"])]
    assert gene_key_rows([(4, None, 14, ["D", "", "D"], ["FATHER"])], {"FATHER": "uuid"}) == [
        GeneKeyRow((4, "current", 14), ["D"])
    ]


def test_the_query_reads_the_lists_rows_from_the_first_callsets_row() -> None:
    query = gene_key_rows_query("`GRCh38/SNV_INDEL/entries`", ["e.family_guid = %(family_guid)s", "e.sign = 1"])
    assert "argMin(\n                    tuple(e.annotation_version, e.annotationSetHash, e.gene_symbols, e.calls.sampleId)" in query
    assert "e.source\n                ) AS picked" in query
    assert "WHERE e.family_guid = %(family_guid)s AND e.sign = 1" in query
    assert "GROUP BY e.key" in query and "ORDER BY xpos, key" in query
    # None of the list's other columns: no genotype, depth, metrics or annotation JSON.
    assert "calls.gt" not in query and "calls.metrics" not in query and "annotationsJson" not in query


def _unscoped() -> clickhouse_family_small_items._SmallVariantScope:
    """A search's scope that restricts nothing."""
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
async def test_the_gene_total_reads_the_counted_rows_and_their_sets(monkeypatch: pytest.MonkeyPatch) -> None:
    queries: list[tuple[str, dict[str, Any]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        queries.append((query, dict(params)))
        if "variants/details" in query:
            return [
                (key, version, set_hash, None, detail["annotations_json"])
                for (key, version, set_hash), detail in _details().items()
            ]
        return _stored_rows()

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", fake_execute_clickhouse)
    filters = SmallVariantQueryFilters(page=1, page_size=100, max_gnomad_af=0.01)

    assert await clickhouse_family_small_pages._fetch_small_variant_gene_total(_context(), filters, _unscoped()) == 6

    (rows_query, rows_params), (details_query, details_params) = queries
    assert rows_params["limit"] == _SMALL_COUNT_LIMIT and rows_params["offset"] == 0
    assert "lowerUTF8(e.source) NOT IN %(imputed_sources)s" in rows_query
    assert "%(" not in bind_query(rows_query, rows_params)[0]
    # The sets of the rows that hold one, the unstored variant's none.
    assert 5 not in details_params["set_keys"] and set(details_params["set_keys"]) == {1, 2, 3, 4, 6, 7, 8, 9}
    assert "annotationsJson" in details_query


@pytest.mark.asyncio
async def test_no_assembly_reads_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_execute_clickhouse(query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        raise AssertionError("no query without an assembly")

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", fake_execute_clickhouse)
    context = dataclasses.replace(_context(), assembly_name=None)
    filters = SmallVariantQueryFilters(page=1, page_size=100)
    assert await clickhouse_family_small_pages._fetch_small_variant_gene_total(context, filters, _unscoped()) == 0
