"""The gene-name predicate is one fragment, read by both lookups."""
from __future__ import annotations

from backend.app.services import gene_metadata_service, roi_gene_lookup
from backend.app.services.gene_lookup_sql import gene_name_match_sql


def test_the_fragment_tests_the_lookup_keys_against_the_names() -> None:
    assert gene_name_match_sql(alias="g", names="CAST(:n AS text[])") == (
        "gene_lookup_keys(g.hgnc_symbol, g.gene_id, g.extra) && CAST(:n AS text[])"
    )


def test_the_region_of_interest_lookup_uses_the_shared_fragment() -> None:
    sql = str(roi_gene_lookup._ROI_GENE_SQL)
    assert roi_gene_lookup._ROI_NAME_MATCH in sql
    assert "jsonb_array_elements_text" not in sql


def test_the_gene_page_lookup_uses_the_shared_fragment() -> None:
    source = open(gene_metadata_service.__file__, encoding="utf-8").read()
    assert 'gene_name_match_sql(alias="g"' in source
    assert "jsonb_array_elements_text(" not in source.split("async def _lookup_gene_documents")[1].split(
        "async def search_genes"
    )[0]
