"""The background warm of the ranking cache ranks a view as a live request does.

After an HPO or pedigree edit, ``precompute_family_ranking_safe`` replays the family's most
recent prioritised query, so that the next open of that view is a cache hit. It resolves the
filters stored with that ranking as a live request does: the intervals, excluded intervals and
excluded gene they name into the regions it ranks within and the key it stores under, and the
SV hit genes from the family's genes now, not the ones the stored ranking had resolved. Replayed
as they were stored, they would compute a ranking no live request asks for, stored under a key
none would read, in one of the family's few cache rows.

The live request's own steps are faked at their edge: the stored query, the family's SV
index and the gene reference. What the warm hands the ranking is what is checked.
"""

from __future__ import annotations

import types
from datetime import date
from typing import Any

import pytest

from backend.app.services.clickhouse_variant_records import Region
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.clinvar_coga import ClinvarCogaRead
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services.sv_second_hit_partners import SecondHitSv
from backend.app.services.variant_ranking_cache import canonical_filters
from backend.tests._family_contexts import proband_context
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.tests._second_hit_fakes import in_gene, indexed_sv
from backend.app.services import clickhouse_family_small_prioritized
from backend.app.services import variant_query_common


# The gene the query leaves out, where the gene reference places it.
_EXCLUDED_GENE_LOCUS = Region(chr="7", start=5_000, end=6_000)


class _Session:
    """The warm's own session: its one read is the family's most recent cached query."""

    def __init__(self, stored_filters: dict[str, Any]) -> None:
        self.stored_filters = stored_filters

    async def __aenter__(self) -> "_Session":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def execute(self, statement: Any, params: Any = None) -> Any:
        assert "FROM family_variant_ranking_cache" in str(statement), str(statement)
        row = {"provenance": {"filters": self.stored_filters}}
        return types.SimpleNamespace(mappings=lambda: types.SimpleNamespace(first=lambda: row))


@pytest.fixture
def warm(monkeypatch: pytest.MonkeyPatch):
    """``warm(stored_filters)``: run the warm over a family whose most recent cached query
    has ``stored_filters``; returns what it handed the ranking."""
    from backend.app.core import postgres
    from backend.app.services import family_metadata_context

    ranked: dict[str, Any] = {}

    async def rank(_session: Any, **kwargs: Any) -> None:
        ranked.update(kwargs)

    async def context(*_args: Any, **_kwargs: Any) -> FamilyMetadataContext:
        return proband_context()

    async def svs_now(*_args: Any, **_kwargs: Any) -> dict[str, list[SecondHitSv]]:
        record = indexed_sv("DEL", 1_000, 2_000).record
        return {"GENENOW": [SecondHitSv(record, in_gene(2), "loss", None, damages_gene=True, not_counted=None)]}

    async def gene_regions(_session: Any, *, gene_query: str, assembly_id: str | None) -> list[Region]:
        assert gene_query == "GENEX"
        return [_EXCLUDED_GENE_LOCUS]

    patch_family_variant_name(monkeypatch, "_prioritized_small_variants_page", rank)
    patch_family_variant_name(monkeypatch, "read_second_hit_svs", svs_now)
    patch_family_variant_name(monkeypatch, "_fetch_gene_regions", gene_regions)

    async def clinvar_now(_session: Any, assembly_name: str | None) -> ClinvarCogaRead:
        return ClinvarCogaRead(str(assembly_name), date(2026, 11, 22), True)

    patch_family_variant_name(monkeypatch, "clinvar_coga_read", clinvar_now)

    async def in_turn(_family_uuid: str, run_warm: Any) -> bool:
        # The turn-taking is Postgres's (test_ranking_warm_one_at_a_time_integration.py).
        await run_warm()
        return True

    patch_family_variant_name(monkeypatch, "one_ranking_warm_at_a_time", in_turn)
    monkeypatch.setattr(postgres, "get_postgres_engine", lambda: None)
    monkeypatch.setattr(family_metadata_context, "build_family_metadata_context", context)

    async def run(stored_filters: dict[str, Any]) -> dict[str, Any]:
        monkeypatch.setattr(postgres, "get_postgres_sessionmaker", lambda: lambda: _Session(stored_filters))
        ranked.clear()
        await clickhouse_family_small_prioritized.precompute_family_ranking_safe("F1", user=None)
        return dict(ranked)

    return run


@pytest.mark.asyncio
async def test_the_warm_ranks_within_the_query_s_intervals_and_without_its_excluded_gene(warm) -> None:
    stored = canonical_filters(
        SmallVariantQueryFilters(
            page=1,
            page_size=100,
            intervals="chr1:1000-2000",
            exclude_intervals="chr2:3000-4000",
            exclude_gene="GENEX",
        )
    )

    ranked = await warm(stored)

    # Each resolved as a live request resolves it.
    assert ranked["include_regions"] == variant_query_common._parse_interval_regions("chr1:1000-2000")
    assert ranked["exclude_regions"] == variant_query_common._parse_interval_regions("chr2:3000-4000", label="Excluded interval")
    assert ranked["exclude_gene_regions"] == [_EXCLUDED_GENE_LOCUS]
    assert ranked["exclude_gene_terms"] == ["GENEX"]
    # The no-review default view.
    assert (ranked["review_variant_ids"], ranked["include_review_filter_active"]) == (None, False)


@pytest.mark.asyncio
async def test_the_warm_resolves_the_sv_hit_genes_again(warm) -> None:
    stored = canonical_filters(
        SmallVariantQueryFilters(page=1, page_size=100, require_sv_second_hit=True, sv_hit_genes=["GENEOLD"])
    )

    ranked = await warm(stored)

    # The family's genes now, not the stored ranking's.
    assert ranked["filters"].sv_hit_genes == ["GENENOW"]

    # A query that asks for no second hit takes none, whatever was stored.
    stored = canonical_filters(SmallVariantQueryFilters(page=1, page_size=100, sv_hit_genes=["GENEOLD"]))
    assert (await warm(stored))["filters"].sv_hit_genes == []


@pytest.mark.asyncio
async def test_the_warm_reads_cogas_clinvar_release_again(warm) -> None:
    """The ClinVar (CoGA) filter and the P/LP override read CoGA's release: the warm ranks on the
    current one, as a live request does, not on the release the stored ranking read."""
    stored = canonical_filters(
        SmallVariantQueryFilters(page=1, page_size=100, clinvar_coga_release=date(2026, 11, 15))
    )

    ranked = await warm(stored)

    assert ranked["filters"].clinvar_coga_release == date(2026, 11, 22)


@pytest.mark.asyncio
async def test_one_ranking_warm_at_a_time_bounds_per_family_without_postgres_sessions() -> None:
    import asyncio
    from backend.app.services.variant_ranking_cache import one_ranking_warm_at_a_time

    ran = 0
    active = 0
    max_active = 0

    async def do_warm() -> None:
        nonlocal ran, active, max_active
        active += 1
        max_active = max(max_active, active)
        try:
            await asyncio.sleep(0.02)
            ran += 1
        finally:
            active -= 1

    results = await asyncio.gather(*(one_ranking_warm_at_a_time("fam-1", do_warm) for _ in range(8)))
    assert 1 <= ran <= 2
    assert results.count(True) == ran
    assert max_active == 1
