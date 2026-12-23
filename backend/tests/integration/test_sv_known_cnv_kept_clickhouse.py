"""The SV search keeps a known CNV syndrome its rarity filters leave out, on real ClickHouse.

A family's SVs, each too common in the population (``max_population_af``) or in CoGA
(``max_other_families``), against known regions stood in for the knowledgebase: a loss or gain
over exactly half of a region its change matches stays, one a base shorter does not, nor does
the other change, an inversion, or an SV on another chromosome. The list, its count and summary,
the ranked list, the export and a page of one row hold the same SVs and name the ones kept, and
no other filter is lifted. Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see
conftest.py).
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest

pytestmark = pytest.mark.integration

# An assembly of its own, so no other test's SVs count.
_ASSEMBLY = "SVKNOWNCNV"
_COMMON = {"Allele_Freq_ALL": "0.05"}
_RARE = {"max_population_af": 0.01, "max_other_families": 0}


def _sv(
    variant_id: str,
    sv_type: str,
    chrom: str,
    start: int,
    end: int,
    *,
    info: dict[str, str] | None = None,
    copies: int | None = None,
) -> Any:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    return StructuralVariantRecord(
        variant_key=None, variant_id=variant_id, chr=chrom, start=start, end=end, sv_type=sv_type, source="spectre",
        remote_chr=None, remote_start=None, remote_end=None, sv_len=None, filters=["PASS"], gene_symbols=[],
        annotations=[{"info": dict(info or {})}],
        calls=[
            StructuralVariantCall(
                sample="PROBAND", gt="0/1", qual=30.0, read_support=10, filter="PASS", copy_number=copies
            )
        ],
    )


# Too common in the population, and whether the search keeps each: the recurrent region is
# chr1:1,000,001-2,000,000, the one of HI score 3 chrX:5,000,001-6,000,000.
_COMMON_SVS = {
    "whole-region": (_sv("whole-region", "DEL", "1", 500_000, 2_500_000, info=_COMMON), True),
    "half": (_sv("half", "DUP", "1", 1_500_001, 2_400_000, info=_COMMON), True),
    "a-base-short": (_sv("a-base-short", "DUP", "1", 1_500_002, 2_400_000, info=_COMMON), False),
    "inversion": (_sv("inversion", "INV", "1", 1_000_001, 2_000_000, info=_COMMON), False),
    "elsewhere": (_sv("elsewhere", "DEL", "2", 1_000_001, 2_000_000, info=_COMMON), False),
    "loss-over-hi3": (_sv("loss-over-hi3", "DEL", "X", 5_000_001, 6_000_000, info=_COMMON), True),
    "gain-over-hi3": (_sv("gain-over-hi3", "DUP", "X", 5_000_001, 6_000_000, info=_COMMON), False),
    # A CNV names no direction: the proband, a girl, has one copy, or three.
    "cnv-loss": (_sv("cnv-loss", "CNV", "X", 5_000_001, 6_100_000, info=_COMMON, copies=1), True),
    "cnv-gain": (_sv("cnv-gain", "CNV", "X", 5_000_001, 6_200_000, info=_COMMON, copies=3), False),
}
# Of no stated frequency: rare, and carried by another family (the recurrent region's deletion).
_RARE_SVS = {
    "rare": _sv("rare", "DEL", "3", 1_000, 90_000),
    "recurrent-in-coga": _sv("recurrent-in-coga", "DEL", "1", 1_000_001, 2_000_000),
    "recurrent-elsewhere": _sv("recurrent-elsewhere", "DEL", "4", 1_000_001, 2_000_000),
}
_KEPT = {name for name, (_record, kept) in _COMMON_SVS.items() if kept} | {"recurrent-in-coga"}


def test_a_common_known_cnv_stays_and_every_view_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.services.clickhouse_family_variants import (
        export_family_structural_variants,
        get_family_structural_variants_page,
    )
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_structural_variants,
        insert_structural_variant_records,
    )
    from backend.app.services.family_metadata_context import FamilyMetadataContext
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
    from backend.app.services.sv_known_cnv_regions import KnownCnvRegion
    from backend.tests._family_variant_patching import patch_family_variant_name
    from backend.tests._sv_fakes import stub_sv_postgres_lookups

    family_uuid, other_family, project = str(uuid4()), str(uuid4()), str(uuid4())
    context = FamilyMetadataContext(
        family_uuid=family_uuid, family_id="FAM-SV-KNOWN-CNV", project_ids=[project],
        sample_rows=[{"sample_id": "PROBAND", "sex": "female"}],
        sample_uuid_to_name={"PROBAND": "PROBAND"}, sample_name_to_uuid={"PROBAND": "PROBAND"},
        affected_sample_names=["PROBAND"], assembly_id=str(uuid4()), assembly_name=_ASSEMBLY,
    )
    regions: list[KnownCnvRegion] | None = [
        KnownCnvRegion(
            id="recurrent", label="RECURRENT", chr="1", start=1_000_001, end=2_000_000,
            cytoband=None, recurrent=True, hi_score=None, ts_score=None,
        ),
        KnownCnvRegion(
            id="hi3", label="HI3", chr="X", start=5_000_001, end=6_000_000,
            cytoband=None, recurrent=False, hi_score=3, ts_score=0,
        ),
    ]
    stub_sv_postgres_lookups(monkeypatch)

    def hold(held: list[KnownCnvRegion] | None) -> None:
        async def known_regions(*_args: Any, **_kwargs: Any) -> list[KnownCnvRegion] | None:
            return held

        patch_family_variant_name(monkeypatch, "fetch_known_cnv_regions", known_regions)

    async def search(*, prioritize: bool = False, page: int = 1, page_size: int = 100, **filters: Any) -> Any:
        return await get_family_structural_variants_page(
            None,  # type: ignore[arg-type]
            context=context,
            page=page,
            page_size=page_size,
            filters=StructuralVariantQueryFilters(page=1, page_size=100, **filters),
            prioritize=prioritize,
        )

    def shown(rows: Any) -> set[str]:
        return {str(variant.id) for variant in rows}

    def kept(rows: Any) -> set[str]:
        return {str(variant.id) for variant in rows if variant.kept_as_known_cnv}

    async def _run() -> None:
        try:
            family = [*(record for record, _kept in _COMMON_SVS.values()), *_RARE_SVS.values()]
            await insert_structural_variant_records(_ASSEMBLY, family_uuid, [project], family)
            await insert_structural_variant_records(
                _ASSEMBLY,
                other_family,
                [project],
                [_sv("o-1", "DEL", "1", 1_000_001, 2_000_000), _sv("o-2", "DEL", "4", 1_000_001, 2_000_000)],
            )
            hold(regions)
            assert shown((await search(**_RARE)).variants) == {"rare"}

            keep = {**_RARE, "keep_known_cnvs": True}
            everything = {"rare"} | _KEPT
            page = await search(**keep)
            assert (shown(page.variants), kept(page.variants)) == (everything, _KEPT)
            assert page.total == len(everything)
            assert sum(sum(by_source.values()) for by_source in (page.summary or {}).values()) == len(everything)
            ranked = await search(prioritize=True, **keep)
            assert (ranked.total, shown(ranked.variants), kept(ranked.variants)) == (len(everything), everything, _KEPT)
            export = await export_family_structural_variants(
                None,  # type: ignore[arg-type]
                context=context,
                filters=StructuralVariantQueryFilters(page=1, page_size=100, **keep),
            )
            assert (shown(export.rows), kept(export.rows)) == (everything, _KEPT)
            paged = [await search(page=number, page_size=1, **keep) for number in range(1, len(everything) + 1)]
            assert set().union(*(shown(one.variants) for one in paged)) == everything

            # One filter alone; and the filters the switch does not lift.
            assert kept((await search(max_other_families=0, keep_known_cnvs=True)).variants) == {"recurrent-in-coga"}
            assert kept((await search(max_population_af=0.01, keep_known_cnvs=True)).variants) == _KEPT - {
                "recurrent-in-coga"
            }
            assert shown((await search(variant_type="DUP", **keep)).variants) == {"half"}
            assert shown((await search(chromosome="X", **keep)).variants) == {"loss-over-hi3", "cnv-loss"}
            assert kept((await search(keep_known_cnvs=True)).variants) == set()

            hold(None)
            without = await search(**keep)
            assert (shown(without.variants), without.known_cnvs_unavailable) == ({"rare"}, True)
            assert (await search(**_RARE)).known_cnvs_unavailable is False
        finally:
            for uuid in (family_uuid, other_family):
                await delete_family_structural_variants(_ASSEMBLY, uuid)
            await close_clickhouse_client()

    asyncio.run(_run())
