"""The rarity filters of the SV search, and the known CNV syndromes they keep.

An SV above ``max_population_af``, or that more other families in CoGA carry than
``max_other_families``, is left out; with ``keep_known_cnvs`` one stays whose loss or gain is a
known CNV region's (``KnownCnvRegion.matches``) over at least half of it. Here the decision, with
ClickHouse's answer stood in for: which reads are made, the copy change each SV is matched by,
and the SQL the two sets become. The coverage itself is ClickHouse's
(``test_sv_known_cnv_kept_clickhouse``). Synthetic SVs and regions.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.services import clickhouse_family_sv_rarity as rarity_reads
from backend.app.services.compound_het_phase import FamilyPedigree
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
from backend.app.services.small_variant_inheritance_pairs import _family_pedigree
from backend.app.services.structural_variant_sql_filters import SvRarityKeys, _structural_rarity_clauses
from backend.app.services.sv_known_cnv_regions import KnownCnvRegion


def _region(label: str, *, recurrent: bool = False, hi: int | None = None, ts: int | None = None) -> KnownCnvRegion:
    return KnownCnvRegion(
        id=label, label=label, chr="22", start=1_001, end=2_000, cytoband=None, recurrent=recurrent, hi_score=hi, ts_score=ts
    )


# In the order ClickHouse's indexes name them.
_REGIONS = [_region("RECURRENT", recurrent=True), _region("HI3", hi=3), _region("TS3", ts=3), _region("HI2", hi=2)]


def _context() -> FamilyMetadataContext:
    samples = {"PROBAND": "male", "MOTHER": "female"}
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM001",
        project_ids=["project-uuid"],
        sample_rows=[{"sample_id": sample, "sex": sex} for sample, sex in samples.items()],
        sample_uuid_to_name={sample: sample for sample in samples},
        sample_name_to_uuid={sample: sample for sample in samples},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _row(key: int, sv_type: str, covered: list[int], copies: dict[str, int | None] | None = None) -> tuple[Any, ...]:
    """An SV ClickHouse finds too common, over at least half of the regions ``covered``, carried
    by each sample of ``copies`` with its copy number."""
    carriers = copies or {"PROBAND": None}
    nothing = [None] * len(carriers)
    return (
        key, sv_type, "22", 1_001, 2_000, covered,
        list(carriers), ["0/1"] * len(carriers), nothing, nothing, nothing, list(carriers.values()),
    )


def _read(
    monkeypatch: pytest.MonkeyPatch,
    *,
    regions: list[KnownCnvRegion] | None = _REGIONS,
    rows: list[tuple[Any, ...]] = [],
    recurrent: frozenset[int] = frozenset(),
    selected: tuple[str, ...] = ("PROBAND", "MOTHER"),
    **filters: Any,
) -> tuple[SvRarityKeys, list[str]]:
    """The keys a search with ``filters`` reads, and the reads it made: ``regions`` and ``svs``."""
    reads: list[str] = []

    async def recurrent_keys(*_args: Any) -> frozenset[int]:
        return recurrent

    async def known_regions(*_args: Any, **_kwargs: Any) -> list[KnownCnvRegion] | None:
        reads.append("regions")
        return regions

    async def execute(_query: str, _params: dict[str, Any]) -> list[tuple[Any, ...]]:
        reads.append("svs")
        return rows

    monkeypatch.setattr(rarity_reads, "_recurrent_structural_variant_keys", recurrent_keys)
    monkeypatch.setattr(rarity_reads, "fetch_known_cnv_regions", known_regions)
    monkeypatch.setattr(rarity_reads, "_execute_clickhouse", execute)
    context = _context()
    pedigree: FamilyPedigree = _family_pedigree(context)
    keys = asyncio.run(
        rarity_reads.read_sv_rarity_keys(
            None,  # type: ignore[arg-type]
            context,
            StructuralVariantQueryFilters(page=1, page_size=100, **filters),
            selected_samples=selected,
            pedigree=pedigree,
        )
    )
    return keys, reads


def test_a_common_sv_is_kept_by_the_region_its_own_change_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        _row(1, "DEL", [0]),  # recurrent: either change
        _row(2, "DUP", [0]),
        _row(3, "DEL:ME", [1]),  # HI 3: a loss
        _row(4, "DUP", [1]),
        _row(5, "DEL", [2]),  # TS 3: a gain
        _row(6, "DUP:TANDEM", [2]),
        _row(7, "DEL", [3]),  # HI 2: not established
        _row(8, "INV", [0]),  # changes no copy
        _row(9, "DEL", [3, 1]),  # one of the regions it covers is enough
    ]
    keys, _reads = _read(monkeypatch, rows=rows, max_population_af=0.01, keep_known_cnvs=True)
    assert keys == SvRarityKeys(known_cnvs=frozenset({1, 2, 3, 6, 9}))


def test_a_cnv_is_matched_by_the_copies_of_the_samples_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_row(1, "CNV", [1], {"PROBAND": 3, "MOTHER": 1}), _row(2, "CNV", [1], {"PROBAND": 3, "MOTHER": 3})]
    options: dict[str, Any] = {"rows": rows, "max_population_af": 0.01, "keep_known_cnvs": True}
    # The mother's single copy is a loss, which the proband's own calls do not hold.
    assert _read(monkeypatch, **options)[0].known_cnvs == {1}
    assert _read(monkeypatch, selected=("PROBAND",), **options)[0].known_cnvs == frozenset()


def test_the_regions_are_read_only_for_a_search_that_leaves_common_svs_out(monkeypatch: pytest.MonkeyPatch) -> None:
    recurrent = frozenset({7})
    assert _read(monkeypatch, keep_known_cnvs=True) == (SvRarityKeys(), [])
    assert _read(monkeypatch, recurrent=recurrent, max_other_families=3) == (SvRarityKeys(recurrent=recurrent), [])
    # No SV that too many other families carry: none to keep, so none is asked for.
    assert _read(monkeypatch, max_other_families=3, keep_known_cnvs=True) == (SvRarityKeys(), ["regions"])
    kept, reads = _read(
        monkeypatch, rows=[_row(7, "DEL", [0])], recurrent=recurrent, max_other_families=3, keep_known_cnvs=True
    )
    assert (kept, reads) == (SvRarityKeys(recurrent=recurrent, known_cnvs=recurrent), ["regions", "svs"])


def test_an_assembly_without_known_regions_keeps_none_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    keys, reads = _read(
        monkeypatch, regions=None, recurrent=frozenset({7}), max_other_families=3, keep_known_cnvs=True
    )
    assert (keys, reads) == (SvRarityKeys(recurrent=frozenset({7}), no_known_regions=True), ["regions"])


@pytest.mark.parametrize(
    ("filters", "rarity", "clauses"),
    [
        ({}, SvRarityKeys(), []),
        ({"max_population_af": 0.01}, SvRarityKeys(), ["NOT (ifNull(e.maxPopulationAf > %(sv_max_population_af)s, 0))"]),
        ({"max_other_families": 3}, SvRarityKeys(recurrent=frozenset({7})), ["NOT (e.key IN %(sv_recurrent_keys)s)"]),
        (
            {"max_population_af": 0.01, "max_other_families": 3},
            SvRarityKeys(recurrent=frozenset({7, 5}), known_cnvs=frozenset({5})),
            [
                "(NOT (ifNull(e.maxPopulationAf > %(sv_max_population_af)s, 0) OR e.key IN %(sv_recurrent_keys)s)"
                " OR e.key IN %(sv_kept_known_cnv_keys)s)"
            ],
        ),
    ],
)
def test_the_rarity_filters_as_sql(filters: dict[str, Any], rarity: SvRarityKeys, clauses: list[str]) -> None:
    params: dict[str, Any] = {}
    search = StructuralVariantQueryFilters(page=1, page_size=100, **filters)
    assert _structural_rarity_clauses(search, rarity, params=params) == clauses
    expected = {
        "sv_max_population_af": filters.get("max_population_af"),
        "sv_recurrent_keys": tuple(sorted(rarity.recurrent)) or None,
        "sv_kept_known_cnv_keys": tuple(sorted(rarity.known_cnvs)) or None,
    }
    assert params == {name: value for name, value in expected.items() if value is not None}
