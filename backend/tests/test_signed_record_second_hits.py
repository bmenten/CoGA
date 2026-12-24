"""The second hits among the reported variants of a signed record (``signed_record_second_hits``,
REQ-DIAG-003): which pairs it freezes, under which IDs, and the cut-offs it names.

Which two variants pair is ``sv_second_hit_pairs``'s (``test_sv_second_hit_pairs.py``). All people, genes and
variants are synthetic.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.schemas.signed_record_second_hits import SnapshotSecondHits
from backend.app.services import signed_record_second_hits as section
from backend.app.services.clickhouse_variant_records import SmallVariantRecord, SmallVariantSvPair
from backend.app.services.sv_second_hit_pairs import SvPair, SvPairs
from backend.app.services.sv_second_hit_partners import SecondHitSv
from backend.tests._second_hit_fakes import family, in_gene, indexed_sv, sv_call

SINGLETON = family("PROBAND")
SMALL = "1-1500-A-T"


def _sv(start: int = 1_000, end: int = 2_000, **fields: Any) -> SecondHitSv:
    record = indexed_sv("DEL", start, end, sv_call("PROBAND"), gene_symbols=["GENEA"], **fields).record
    return SecondHitSv(
        record=record,
        overlap=in_gene(2, 3),
        copy_change="loss",
        population_af=None,
        damages_gene=True,
        not_counted=None,
    )


def _small_pair(sv: SecondHitSv, phase: str = "unknown", variant_id: str = SMALL) -> SmallVariantSvPair:
    return SmallVariantSvPair(
        gene="GENEA",
        gene_id=None,
        record=SmallVariantRecord(
            variant_key=None,
            variant_id=variant_id,
            chr="1",
            start=1_500,
            end=1_500,
            ref="A",
            alt="T",
            source="clair3",
            rsid=None,
            filters=[],
            gene_symbols=["GENEA"],
            annotations=[{"gene": "GENEA", "impact": "HIGH", "hgvsc": "c.5A>T", "hgvsp": "p.(Lys2Ter)"}],
            calls=[],
        ),
        sv=sv,
        phase=phase,
        phase_evidence="segregation" if phase == "trans" else None,
    )


@pytest.fixture
def frozen(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The section of an analysis whose pairs are ``pairs``, with ``small`` and ``structural`` reported."""

    def build(
        pairs: SvPairs, small: list[str], structural: list[str], context: Any = SINGLETON
    ) -> SnapshotSecondHits:
        async def _read(_session: Any, _context: Any, *, genes: Any, small_variant_ids: Any) -> SvPairs:
            assert genes is None and small_variant_ids == small
            return pairs

        monkeypatch.setattr(section, "read_sv_pairs", _read)
        return asyncio.run(
            section.second_hits(None, context, reported_ids=small, structural_ids=structural)  # type: ignore[arg-type]
        )

    return build


def test_a_reported_sv_and_a_reported_small_variant_are_frozen_with_phase_and_basis(frozen: Any) -> None:
    sv = _sv()
    [pair] = frozen(SvPairs([_small_pair(sv, "trans")]), [SMALL], [sv.record.variant_id]).pairs
    assert pair.model_dump() == {
        "gene": "GENEA",
        "variant": {
            "kind": "structural_variant",
            "variant_id": "1-1000-2000-DEL",
            "name": "DEL 1:1000-2000 (GENEA)",
        },
        "partner": {"kind": "small_variant", "variant_id": SMALL, "name": "GENEA c.5A>T p.(Lys2Ter)"},
        "phase": "trans",
        "phase_evidence": "segregation",
    }


def test_a_pair_with_an_sv_that_is_not_reported_is_not_frozen(frozen: Any) -> None:
    first, second, unreported = _sv(), _sv(5_000, 6_000), _sv(8_000, 9_000)
    pairs = SvPairs(
        [_small_pair(unreported)],
        [SvPair((first, second), "unknown", None), SvPair((second, unreported), "unknown", None)],
    )
    [pair] = frozen(pairs, [SMALL], [first.record.variant_id, second.record.variant_id]).pairs
    assert (pair.variant.variant_id, pair.partner.variant_id) == ("1-1000-2000-DEL", "1-5000-6000-DEL")
    assert (pair.phase, pair.phase_evidence) == ("unknown", None)


def test_an_sv_is_named_by_the_id_it_is_reported_under(frozen: Any) -> None:
    """One SV of two siblings has a row in each one's file, and is reported from either, or from both: each time
    at the place of that row."""
    sv = _sv(relatives={"SIB2": (1_020, 2_010)})
    named = {
        "1-1000-2000-DEL": "DEL 1:1000-2000 (GENEA)",
        "1-1020-2010-DEL": "DEL 1:1020-2010 (GENEA)",
    }
    for reported in (["1-1020-2010-DEL"], list(named)):
        pairs = frozen(SvPairs([_small_pair(sv)]), [SMALL], reported).pairs
        assert {pair.variant.variant_id: pair.variant.name for pair in pairs} == {one: named[one] for one in reported}


@pytest.mark.parametrize("trans_first", [True, False])
def test_two_callers_svs_at_one_place_are_one_reported_sv(frozen: Any, trans_first: bool) -> None:
    pairs = [_small_pair(_sv(source="sniffles"), "trans"), _small_pair(_sv(source="hificnv"))]
    [pair] = frozen(SvPairs(pairs if trans_first else pairs[::-1]), [SMALL], ["1-1000-2000-DEL"]).pairs
    assert pair.phase == "trans"


def test_the_pairs_are_in_one_order(frozen: Any) -> None:
    first, second = _sv(), _sv(5_000, 6_000)
    pairs = [_small_pair(second, variant_id="1-7-A-T"), _small_pair(first, variant_id="1-9-A-T"), _small_pair(first)]
    small, structural = ["1-7-A-T", "1-9-A-T", SMALL], [first.record.variant_id, second.record.variant_id]
    found = frozen(SvPairs(pairs), small, structural)
    assert found == frozen(SvPairs(pairs[::-1]), small, structural)
    assert [pair.partner.variant_id for pair in found.pairs] == [SMALL, "1-9-A-T", "1-7-A-T"]


def test_the_cut_offs_are_named_also_where_no_pair_passed_them(frozen: Any) -> None:
    found = frozen(SvPairs(), [SMALL], ["1-1000-2000-DEL"])
    assert found.pairs == []
    assert found.cut_offs is not None
    assert found.cut_offs.model_dump() == {
        "small_variants": {
            "impacts": ["HIGH", "MODERATE"],
            "canonical_transcript_only": True,
            "min_spliceai": 0.2,
            "max_gnomad_af": 0.02,
            "max_gnomad_popmax_af": 0.02,
            "max_other_families": 1,
            "clinvar_pathogenic_passes": True,
            "min_genotype_quality": 15,
            "min_depth": 6,
            "min_allele_fraction": 0.18,
            "min_alt_reads": 3,
        },
        "structural_variants": {"population_af_below": 0.01, "max_other_families": 3, "min_supporting_reads": 4},
    }


@pytest.mark.parametrize(
    ("small", "structural", "context"),
    [
        pytest.param([SMALL, "1-7-A-T"], [], SINGLETON, id="no reported SV"),
        pytest.param([], ["1-1000-2000-DEL"], SINGLETON, id="one reported SV alone"),
        pytest.param([SMALL], ["1-1000-2000-DEL"], family(unaffected=["MOTHER"]), id="nobody affected"),
    ],
)
def test_nothing_is_read_where_no_pair_is_possible(
    monkeypatch: pytest.MonkeyPatch, small: list[str], structural: list[str], context: Any
) -> None:
    monkeypatch.setattr(section, "read_sv_pairs", None)
    found = asyncio.run(
        section.second_hits(None, context, reported_ids=small, structural_ids=structural)  # type: ignore[arg-type]
    )
    assert (found.cut_offs, found.pairs) == (None, [])
