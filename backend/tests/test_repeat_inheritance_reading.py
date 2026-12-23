"""What a repeat call's pathogenic alleles say at the locus's inheritance, beside its status.

One expanded FXN allele beside a normal one does not explain Friedreich ataxia, a recessive
disease; two do. The call's status is its worst allele's either way, so the call carries a reading
too (``repeat_inheritance_reading``, REQ-DIAG-004), made from STRchive's inheritance of the locus:

- one of two alleles at a recessive locus, both alleles at any, a man's single chrX allele, one of a
  woman's two at an X-linked locus; nothing at a dominant locus, where one allele is enough, nor
  where STRchive states both modes, or none;
- *unresolved* wherever CoGA cannot tell: no count or no length, a count above the normal range, an
  unknown sex or a man's two alleles on chrX, and an allele that counts as normal but is as long as
  a pathogenic one (RFC1's ACAGG expansion counts 0 of the AAGGG CoGA counts);
- the family table and the genome track serve the same reading, and neither the status of the call
  nor that of the locus moves with it;
- the signed record freezes it, and a review whose reading changed since reads as changed.

The catalogue rows are the shipped STRchive release's, read as a start reads them. All calls and
samples are synthetic.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.schemas import FamilyRepeatExpansionTableOut
from backend.app.services import repeat_expansion_pg
from backend.app.services.finding_review_pg import finding_drift, repeat_locus_evidence
from backend.app.services.repeat_expansion_catalog import BUILTIN_REPEAT_LOCI
from backend.app.services.signed_record_findings import repeat_expansion_calls
from backend.tests._query_results import FragmentSession
from backend.tests._repeat_fakes import SIGNED_CATALOGUE_ROWS, RowsSession, family_context, shipped_strchive_loci

MEMBER = "00000000-0000-4000-8000-000000000001"

_STRCHIVE = {locus["locus_id"]: locus for locus in shipped_strchive_loci()}
_LOCI = _STRCHIVE | {locus["locus_id"]: {**locus, "metadata": {}} for locus in BUILTIN_REPEAT_LOCI}
# A position in each locus's chromosome, outside the pseudo-autosomal regions.
_POSITION = 60_000_000

# An allele: its count, and its length in bases, the count of the locus's motif unless given.
Allele = int | None | tuple[int | None, int | None]


def _row(locus_id: str, alleles: list[Allele], *, count_offset: int = 0) -> dict[str, Any]:
    """A stored call at a catalogue locus, as the family table's query returns it."""
    locus = _LOCI[locus_id]
    ranges = locus["metadata"]
    motif = locus["motif"]

    def allele(value: Allele) -> dict[str, Any]:
        count, bases = value if isinstance(value, tuple) else (value, None if value is None else value * len(motif))
        return {"repeat_count": count, "bp_length": bases, "status": "unknown"}

    return {
        "sample_uuid": MEMBER,
        "locus_id": locus_id,
        "gene": locus["gene"],
        "display_name": locus["display_name"],
        "disease": locus["disease"],
        "inheritance": locus["inheritance"],
        "chr": "chrX" if "X" in (locus["inheritance"] or "") else "chr9",
        "start": _POSITION,
        "end": _POSITION + 60,
        "motif": motif,
        "warning_min": locus["warning_min"],
        "pathogenic_min": locus["pathogenic_min"],
        "benign_min": ranges.get("benign_min"),
        "benign_max": ranges.get("benign_max"),
        "pathogenic_max": ranges.get("pathogenic_max"),
        "premutation_min": None,
        "count_offset": count_offset,
        "status": "unknown",
        "genotype": "1/2",
        "allele_count": len(alleles),
        "alleles": [allele(value) for value in alleles],
        "locus_not_resolved": None,
    }


def _table(row: dict[str, Any], *, sex: str, assembly_name: str = "GRCh38") -> FamilyRepeatExpansionTableOut:
    context = family_context((MEMBER, "MEMBER", "proband", True, sex))
    context.assembly_name = assembly_name
    return asyncio.run(
        repeat_expansion_pg.get_family_repeat_expansion_table_response(RowsSession([row]), context=context)
    )


def _reading(locus_id: str, alleles: list[Allele], *, sex: str = "female", **options: Any) -> str | None:
    """The reading of a member's call, the same on the family table and the genome track."""
    row = _row(locus_id, alleles)
    [locus] = _table(row, sex=sex, **options).loci
    context = family_context((MEMBER, "MEMBER", "proband", True, sex))
    context.assembly_name = options.get("assembly_name", "GRCh38")
    track = asyncio.run(
        repeat_expansion_pg.get_sample_repeat_expansion_track_response(
            RowsSession([row]), context=context, sample_name="MEMBER"
        )
    )
    call = locus.calls["MEMBER"]
    assert track.items[0].inheritance_reading == call.inheritance_reading
    # The status is the worst allele's, whatever the reading.
    assert track.items[0].status == locus.status == call.status
    assert (call.status == "pathogenic") or call.inheritance_reading is None
    return call.inheritance_reading


@pytest.mark.parametrize(
    ("alleles", "reading"),
    [
        ([9, 800], "one_of_two"),
        ([800, 9], "one_of_two"),
        ([800, 900], "biallelic"),
        # The other allele is in the grey zone (34 to 55), which is not normal.
        ([40, 800], "unresolved"),
        # No count, no length, and an allele TRGT did not give.
        ([None, 800], "unresolved"),
        ([(9, None), 800], "unresolved"),
        ([800], "unresolved"),
        # Nothing pathogenic: nothing to read.
        ([9, 40], None),
        ([9, 9], None),
    ],
)
def test_a_recessive_locus_tells_one_expanded_allele_from_two(alleles: list[Allele], reading: str | None) -> None:
    assert _reading("FRDA_FXN", alleles) == reading


def test_a_second_allele_as_long_as_a_pathogenic_one_is_not_taken_for_normal() -> None:
    # CoGA counts RFC1's AAGGG alone: an allele expanded with ACAGG counts 0 and reads normal. The
    # cut-off is 400 repeats of 5 bases.
    assert _reading("CANVAS_RFC1", [(0, 55), 900]) == "one_of_two"
    assert _reading("CANVAS_RFC1", [(0, 1_999), 900]) == "one_of_two"
    assert _reading("CANVAS_RFC1", [(0, 2_000), 900]) == "unresolved"
    assert _reading("CANVAS_RFC1", [(0, 5_000), 900]) == "unresolved"


@pytest.mark.parametrize(
    ("locus_id", "alleles", "reading"),
    [
        ("HD_HTT", [18, 42], None),  # dominant: one allele is enough
        ("HD_HTT", [42, 45], "biallelic"),
        ("SCA2_ATXN2", [22, 40], None),  # dominant and recessive: the mode does not decide
        ("SCA2_ATXN2", [40, 41], "biallelic"),
        ("aFTLD-U_GOLGA8A", [10, 300], None),  # no inheritance stated
    ],
)
def test_another_inheritance_reads_two_alleles_only(locus_id: str, alleles: list[Allele], reading: str | None) -> None:
    assert _reading(locus_id, alleles) == reading


@pytest.mark.parametrize("locus_id", ["FXS_FMR1", "FMR1"])  # STRchive's XD, the built-in X-linked
@pytest.mark.parametrize(
    ("sex", "alleles", "reading"),
    [
        ("female", [30, 300], "heterozygous"),
        ("female", [300, 310], "biallelic"),
        ("female", [100, 300], "unresolved"),  # the other allele is above the normal range
        ("female", [300], "unresolved"),
        ("male", [300], "hemizygous"),
        # TRGT run without --karyotype XY writes a man's one allele twice.
        ("male", [300, 300], "hemizygous"),
        ("male", [30, 300], "unresolved"),
        ("und", [300], "unresolved"),
        ("und", [30, 300], "unresolved"),
        ("und", [300, 300], "unresolved"),
    ],
)
def test_an_x_linked_locus_is_read_with_the_recorded_sex(
    locus_id: str, sex: str, alleles: list[Allele], reading: str
) -> None:
    assert _reading(locus_id, alleles, sex=sex) == reading


def test_a_man_on_an_assembly_without_known_pseudo_autosomal_regions_is_unresolved() -> None:
    assert _reading("FXS_FMR1", [300], sex="male", assembly_name="T2T-CHM13v1.0") == "unresolved"


def test_every_shipped_recessive_and_x_linked_locus_is_read_as_such() -> None:
    """Each STRchive locus with a cut-off, a woman's largest benign allele beside the smallest
    pathogenic one: the loci read as recessive and as X-linked are STRchive's."""
    readings = {
        locus_id: _reading(locus_id, [locus["metadata"]["benign_max"] or 0, locus["pathogenic_min"]])
        for locus_id, locus in _STRCHIVE.items()
        if locus["pathogenic_min"] is not None
    }
    # RFC1's largest benign count, 11, is the first of its grey zone: not normal.
    assert readings.pop("CANVAS_RFC1") == "unresolved"
    assert {locus_id for locus_id, reading in readings.items() if reading == "one_of_two"} == {
        "EPM1_CSTB",
        "RCPS_EIF4A3",
        "FRDA_FXN",
        "GDPAG_GLS",
        "NME_NAXE",
        "HSAN-VIII_PRDM12",
        "CPUM_TYMS",
        "DBQD2_XYLT1",
    }
    assert {locus_id for locus_id, reading in readings.items() if reading == "heterozygous"} == {
        "FRAXE_AFF2",
        "SBMA_AR",
        "EIEE1_ARX",
        "PRTS_ARX",
        "FRAXG_BCLAF3",
        "DMD_DMD",
        "FXS_FMR1",
        "XLID_SOX3",
        "XDP_TAF1",
        "VACTERLX_ZIC3",
    }
    assert set(readings.values()) == {None, "one_of_two", "heterozygous"}


def test_the_reading_follows_qas_count_correction() -> None:
    # TRGT's 55 is the grey zone's last count; corrected by +1 it is the first pathogenic one.
    [as_counted] = _table(_row("FRDA_FXN", [9, 55]), sex="female").loci
    [corrected] = _table(_row("FRDA_FXN", [9, 55], count_offset=1), sex="female").loci

    assert (as_counted.calls["MEMBER"].status, as_counted.calls["MEMBER"].inheritance_reading) == ("intermediate", None)
    assert (corrected.calls["MEMBER"].status, corrected.calls["MEMBER"].inheritance_reading) == ("pathogenic", "one_of_two")


def _evidence(alleles: list[Allele]) -> dict[str, Any]:
    """What a review of the FXN call freezes: the locus's entry in the signed record's section."""
    section = asyncio.run(
        repeat_expansion_calls(
            FragmentSession({"FROM repeat_loci": SIGNED_CATALOGUE_ROWS}),  # type: ignore[arg-type]
            family_context((MEMBER, "MEMBER", "proband", True, "female")),
            _table(_row("FRDA_FXN", alleles), sex="female"),
        )
    )
    evidence = repeat_locus_evidence(section, "FRDA_FXN")
    assert evidence is not None
    return evidence


def test_the_signed_record_freezes_the_reading_and_a_review_sees_it_change() -> None:
    frozen = _evidence([(9, 27), 800])

    assert frozen["inheritance"] == "AR"
    assert [(call["status"], call["inheritance_reading"]) for call in frozen["calls"]] == [("pathogenic", "one_of_two")]

    # The same counts, the other allele now as long as an expanded one.
    drift = finding_drift({"evidence": frozen}, _evidence([(9, 900), 800]))
    assert drift["status"] == "changed"
    assert "calls[MEMBER].inheritance_reading: one_of_two → unresolved" in drift["changes"]
