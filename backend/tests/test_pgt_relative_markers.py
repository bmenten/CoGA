"""The marker check of a relative a PGT disease haplotype is read from (REQ-PGT-005, TF-06 H5; the owner's
decision of 2026-12-23): against whom each relative is read, what its markers must show at the region, and
what a failure leaves of the disease haplotype and the calls. A failure takes calls away and never adds or
turns one.

Synthetic IDs and genotypes only. The blocks are the real colouring's (``annotate_lineage``); for the calls
only the stores are stubbed (``_pgt_haplotype_pipeline``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from itertools import product
from typing import Any

import pytest

from backend.app.schemas import PhasedMarker, PhasedMarkerResponse, PhasedMarkerSample, PhasedSampleQc, PhasedSite
from backend.app.schemas.pgt import PgtIndicationOut, PgtUnusedRelativeOut
from backend.app.services import pgt_analysis
from backend.app.services import pgt_disease_haplotype as disease
from backend.app.services.haplotype_lineage_service import annotate_lineage
from backend.app.services.haplotype_pedigree import build_pedigree, member_places
from backend.app.services.pgt_embryo_calls import assess_member
from backend.app.services.pgt_haplotype_blocks import SIDES, Member, Origin, Region, SegmentMap, segment_map
from backend.app.services.pgt_relative_markers import changes_near, failing_relatives
from backend.app.services.pgt_rule_members import rule_members
from backend.app.services.phased_marker_service import compute_phased_markers
from backend.tests._pgt_haplotype_pipeline import (
    Genotypes,
    analysed_indication,
    pgt_context,
    phased_genotypes,
    stored_blocks,
)
from backend.tests.test_pgt_aunts_and_uncles import BASE, PARENTS, ROLES, Homologs, Pairs, _links
from backend.tests.test_pgt_embryo_calls import CASES, _region

MB = 1_000_000
REGION = Region("1", 62 * MB, 62 * MB + 100_000)
LANES: dict[str, Origin] = {"hap1": "paternal", "hap2": "maternal"}
ONE_X = {"MGF": ("GF0",), "FATHER": ("F0",), "E1": ("F0", "GM0"), "E2": ("F0", "GF0")}


def _response(genotypes: Genotypes, region: Region) -> PhasedMarkerResponse:
    """The ROI marker review's answer over the region and 1 Mb on each side."""
    names = genotypes[0][1]
    genotypes = [row for row in genotypes if region.start - MB <= row[0] <= region.end + MB]
    children = [name for name in names if name in PARENTS["FATHER"]]
    counted, qc = compute_phased_markers(
        genotypes, father="FATHER" if "FATHER" in names else None, mother="MOTHER", children=children,
        father_shade={}, mother_shade={}, chrom=region.chr, assembly_name="GRCh38",
        sexes={name: ROLES[name][1] for name in names},
    )
    return PhasedMarkerResponse(
        chr=str(region.chr),
        start=region.start - MB,
        end=region.end + MB,
        samples=[
            PhasedMarkerSample(
                sample=name, reference=name in ("FATHER", "MOTHER"), markers=counted.get(name, []), qc=qc.get(name)
            )
            for name in names
        ],
        sites=[PhasedSite(pos=pos, ref="A", alt="G", gts=gts) for pos, _, gts in genotypes],
        hemizygous_x_ranges=[[region.start - MB, region.end + MB]] if region.chr == "X" else [],
    )


def _family(
    homologs: Homologs, *, chrom: str = "1", also: Pairs = (), linked: tuple[str, str] | None = None
) -> tuple[list[Member], PhasedMarkerResponse, SegmentMap, Region]:
    """The family's members, markers and coloured blocks around the region. ``linked``: a member and its
    relative of unknown degree."""
    names = list(homologs)
    genotypes = phased_genotypes(homologs, start=60 * MB, end=64 * MB, step=4_000)
    region = Region(chrom, REGION.start, REGION.end)
    links = _links(names, also)
    if linked:
        links.append({"relationship_type": "relative", "sample_id_a": linked[0], "sample_id_b": linked[1]})
    rows = [{"sample_id": name, "role": ROLES[name][0], "sex": ROLES[name][1]} for name in names]
    block = {"chr": chrom, "start": 60 * MB, "end": 64 * MB, "hap1": "0", "hap2": "1", "ps": None}
    stored = {name: [dict(block)] for name in names}
    for child in (name for name in names if name in PARENTS["FATHER"]):
        hers, his = homologs["MOTHER"].index(homologs[child][1]), homologs["FATHER"].index(homologs[child][0])
        stored[child] = [{**block, "hap1": str(his), "hap2": str(hers)}]
    coloured = annotate_lineage(
        sample_rows=rows, relationship_rows=links, segments_by_name=stored,
        genotype_rows=genotypes, chrom=chrom, region_start=60 * MB, region_end=64 * MB, assembly_name="GRCh38",
        relative_loci={linked[1]: ((region.start, region.end),)} if linked else {},
    )
    segments = segment_map([
        {"sample": name, "segments": [{**one, "hemizygous_in_males": chrom == "X"} for one in held]}
        for name, held in coloured.items()
    ])
    places = member_places(build_pedigree(rows, links))
    members = [{**row, **places[str(row["sample_id"])]} for row in rows]
    return members, _response(genotypes, region), segments, region


def _relabelled(segments: SegmentMap, sample: str, side: Origin, label: Callable[[str], str]) -> SegmentMap:
    """The blocks with those of ``sample`` naming the parent's homologs on the side otherwise."""
    lanes = ("hap1", "hap2")
    return {
        name: [
            {**one, **{lane: label(one[lane]) for lane in lanes if name == sample and one[f"{lane}_lineage"] == side}}
            for one in held
        ]
        for name, held in segments.items()
    }


# --- against whom a relative is read -------------------------------------------------------------


@pytest.mark.parametrize(
    ("relative", "held", "options"),
    [
        pytest.param("MGM", ("GM0", "GM1"), {}, id="her mother"),
        pytest.param("MGF", ("GF0", "GF1"), {}, id="her father"),
        pytest.param("AUNT", ("GF1", "GM0"), {}, id="a sister"),
        pytest.param("COUSIN", ("GM0", "Q0"), {}, id="a sister's child"),
        pytest.param("HALF", ("P0", "GM0"), {}, id="her child with another man"),
        pytest.param("GAUNT", ("GM0", "Y1"), {}, id="a sister of her mother's"),
        pytest.param("REL", ("Q0", "GM0"), {"linked": ("MOTHER", "REL")}, id="a relative of unknown degree"),
        pytest.param("MGM", ("GM0", "GM1"), {"chrom": "X"}, id="on the X, her mother"),
        pytest.param("MGF", ("GF0",), {"chrom": "X"}, id="on the X, her father"),
        pytest.param("UNCLE", ("GM0",), {"chrom": "X"}, id="on the X, a brother"),
        pytest.param("AUNT", ("GF0", "GM1"), {"chrom": "X"}, id="on the X, a sister"),
    ],
)
def test_a_relative_s_markers_name_the_homolog_it_shares_with_the_embryos_parent(
    relative: str, held: tuple[str, ...], options: dict[str, Any]
) -> None:
    others: Homologs = {"AUNT": ("GF1", "GM0"), "GGF": ("GM0", "X1"), "GGM": ("GM1", "Y1")}
    family = {**BASE, **others, **(ONE_X if options.get("chrom") == "X" else {}), relative: held}
    members, markers, segments, region = _family(family, **options)

    assert failing_relatives(members, markers, segments, region, []) == {}
    # Every one of them contradicts a block that names the other homolog.
    swapped = _relabelled(segments, relative, "maternal", lambda homolog: "1" if homolog == "0" else "0")
    [(key, failure)] = failing_relatives(members, markers, swapped, region, []).items()
    assert key == (relative, "maternal")
    assert (failure.reason, failure.flank, failure.discordance) == ("markers_off_block", "left", 1.0)


def test_a_sister_with_both_of_the_mother_s_homologs_is_read_by_the_sites_where_she_has_both() -> None:
    members, markers, segments, region = _family({**BASE, "AUNT": ("GF0", "GM0")})

    assert failing_relatives(members, markers, segments, region, []) == {}
    # Named with one of the two, she is homozygous at no site to bear it out.
    one = {**segments, "AUNT": [{**block, "hap1_lineage": "untransmitted"} for block in segments["AUNT"]]}
    assert failing_relatives(members, markers, one, region, []) == {
        ("AUNT", "maternal"): PgtUnusedRelativeOut(
            sample="AUNT", side="maternal", reason="too_few_markers", flank="left", markers=0
        )
    }


def test_a_sister_with_both_homologs_near_the_region_is_not_read_by_her_markers_further_out() -> None:
    # Her block names the one she has all along, and misses the other one, which she has 400 kb around the region.
    members, markers, segments, region = _family({**BASE, "AUNT": ("GF1", "GM0")})
    _, both, _, _ = _family({**BASE, "AUNT": ("GF0", "GM0")})
    at = [one.sample for one in markers.samples].index("AUNT")
    for site, shared in zip(markers.sites, both.sites):
        if region.start - 400_000 <= site.pos <= region.end + 400_000:
            site.gts[at] = shared.gts[at]

    [failure] = failing_relatives(members, markers, segments, region, []).values()

    assert (failure.sample, failure.reason, failure.flank, failure.discordance) == (
        "AUNT", "markers_off_block", "left", 1.0
    )


@pytest.mark.parametrize("named", [("0", "untransmitted"), ("1", "untransmitted"), ("0", "maternal")])
def test_a_relative_with_neither_homolog_names_either_by_chance(named: tuple[str, str]) -> None:
    # Her block is read as sharing one of the mother's, or both.
    members, markers, segments, region = _family({**BASE, "AUNT": ("GF1", "GM1")})
    homolog, other_lane = named
    block = {**segments["AUNT"][0], "hap1": homolog, "hap1_lineage": "maternal", "hap2": "1", "hap2_lineage": other_lane}

    [failure] = failing_relatives(members, markers, {**segments, "AUNT": [block]}, region, []).values()

    assert (failure.sample, failure.reason) == ("AUNT", "markers_off_block")
    assert failure.discordance is not None and 0.3 < failure.discordance < 0.7


@pytest.mark.parametrize(
    ("relative", "has_it", "without_it"),
    [("PGM", ("F0", "PM1"), ("PM1", "PM2")), ("PAUNT", ("PF0", "F0"), ("PF0", "PM1")), ("PUNCLE", ("F0",), ("PM1",))],
)
def test_the_father_s_one_x_is_told_by_the_alleles_a_relative_of_his_cannot_have(
    relative: str, has_it: tuple[str, ...], without_it: tuple[str, ...]
) -> None:
    family = {**BASE, **ONE_X, "PGM": ("F0", "PM1")}
    members, markers, segments, region = _family({**family, relative: has_it}, chrom="X")
    assert failing_relatives(members, markers, segments, region, []) == {}

    # The same blocks beside the markers of a relative with other X's.
    members, markers, _, region = _family({**family, relative: without_it}, chrom="X")
    [((sample, side), failure)] = failing_relatives(members, markers, segments, region, []).items()
    assert (sample, side, failure.reason) == (relative, "paternal", "markers_off_block")
    assert failure.discordance is not None and failure.discordance > 0.5


def test_sites_with_the_reference_allele_alone_say_nothing_of_the_father_s_one_x() -> None:
    members, markers, segments, region = _family({**BASE, **ONE_X, "PGM": ("F0", "PM1")}, chrom="X")
    names = [one.sample for one in markers.samples]
    for site in markers.sites:
        site.gts[names.index("FATHER")], site.gts[names.index("PGM")] = "0", "0|0"

    [failure] = failing_relatives(members, markers, segments, region, []).values()

    assert (failure.sample, failure.reason, failure.markers) == ("PGM", "too_few_markers", 0)


def test_a_relative_is_read_against_the_parent_s_phase_as_the_blocks_were_built_from_it() -> None:
    members, markers, segments, region = _family(BASE)
    names = [one.sample for one in markers.samples]
    switch = region.start - 100_000
    for site in markers.sites:
        if site.pos >= switch:
            at = names.index("MOTHER")
            site.gts[at] = "|".join(reversed(site.gts[at].split("|")))
    correction = {"parent": "MOTHER", "chr": "1", "position": switch}

    assert failing_relatives(members, markers, segments, region, [correction]) == {}
    assert {key: one.reason for key, one in failing_relatives(members, markers, segments, region, []).items()} == {
        ("MGM", "maternal"): "markers_off_block", ("MGF", "maternal"): "markers_off_block"
    }


def test_everyone_but_the_embryos_parents_is_judged() -> None:
    members, markers, segments, region = _family({**BASE, "AUNT": ("GF1", "GM0"), "CHILD": ("F1", "GM0")})

    def turned(homolog: str) -> str:
        return "1" if homolog == "0" else "0"

    everybody = {**segments}
    for name in list(everybody):
        everybody = _relabelled(_relabelled(everybody, name, "maternal", turned), name, "paternal", turned)
    everybody["MOTHER"] = segments["MOTHER"]

    failing = failing_relatives(members, markers, everybody, region, [])

    assert sorted(failing) == [
        ("AUNT", "maternal"), *((child, side) for child in ("CHILD", "E1", "E2") for side in ("maternal", "paternal")),
        ("MGF", "maternal"), ("MGM", "maternal"),
    ]
    assert {(one.reason, one.discordance) for one in failing.values()} == {("markers_off_block", 1.0)}
    # No embryo is called where the window held too many sites to read.
    assert failing_relatives(members, markers.model_copy(update={"truncated": True}), everybody, region, []) == {}


def test_a_child_of_the_couple_is_read_by_the_markers_the_review_counts_for_it() -> None:
    members, markers, segments, region = _family({**BASE, "CHILD": ("F1", "GM0")})
    [child] = [one for one in markers.samples if one.sample == "CHILD"]
    left = [one for one in child.markers if one.hap2 is not None and one.pos < region.start]
    child.markers = [one for one in child.markers if one not in left[:-5]]

    [failure] = failing_relatives(members, markers, segments, region, []).values()

    assert (failure.sample, failure.side, failure.reason, failure.flank, failure.markers) == (
        "CHILD", "maternal", "too_few_markers", "left", 5
    )


def test_a_daughter_is_not_judged_on_the_father_s_one_x() -> None:
    # Outside the pseudo-autosomal regions he has no other X to give her.
    members, markers, segments, region = _family({**BASE, **ONE_X, "CHILD": ("F0", "GM0")}, chrom="X")
    turned = _relabelled(segments, "CHILD", "paternal", lambda homolog: "1")
    assert failing_relatives(members, markers, turned, region, []) == {}


def test_past_the_edge_of_a_pseudo_autosomal_region_the_father_s_one_x_is_not_read() -> None:
    # His mother has the X he has, and bears her block out at every site. Right of the region he has two copies: that
    # they are the same allele there says nothing of the X he has here.
    members, markers, segments, region = _family({**BASE, **ONE_X, "PGM": ("F0", "PM1")}, chrom="X")
    edge = region.end + 1_000
    markers.hemizygous_x_ranges = [[region.start - MB, edge]]
    at = [one.sample for one in markers.samples].index("FATHER")
    for site in markers.sites:
        if site.pos > edge:
            site.gts[at] = f"{site.gts[at]}|{site.gts[at]}"

    failure = failing_relatives(members, markers, segments, region, [])[("PGM", "paternal")]

    assert (failure.reason, failure.flank, failure.markers) == ("too_few_markers", "right", 0)


@pytest.mark.parametrize("missing", ["AUNT", "MOTHER"])
def test_a_relative_who_can_be_read_against_nobody_is_not_used(missing: str) -> None:
    members, markers, segments, region = _family({**BASE, "AUNT": ("GF1", "GM0")})
    names = [one.sample for one in markers.samples]
    at = names.index(missing)
    markers.samples.pop(at)
    for site in markers.sites:
        site.gts.pop(at)

    failure = failing_relatives(members, markers, segments, region, [])[("AUNT", "maternal")]

    assert (failure.reason, failure.markers) == ("too_few_markers", 0)


def test_a_site_without_the_relative_s_genotype_is_no_marker() -> None:
    members, markers, segments, region = _family({**BASE, "AUNT": ("GF1", "GM0")})
    at = [one.sample for one in markers.samples].index("AUNT")
    for site in markers.sites:
        if site.pos > region.end:
            site.gts[at] = ".|."

    [failure] = failing_relatives(members, markers, segments, region, []).values()

    assert (failure.sample, failure.reason, failure.flank, failure.markers) == ("AUNT", "too_few_markers", "right", 0)


# --- what the markers must show at the region ----------------------------------------------------


def _judged(
    markers: Sequence[tuple[int, bool | None]],
    *,
    blocks: Sequence[tuple[int, int, str]] = ((60 * MB, 64 * MB, "0"),),
    father: bool = True,
) -> PgtUnusedRelativeOut | None:
    """The check of an aunt whose block names homolog 0 of the mother's, with one marker at each position
    from the region's start, or beyond its end: whether it names the other homolog, or None for both. Without the
    ``father`` the mother is the one known parent."""
    lanes = {"chr": "1", "hap1_lineage": "maternal", "hap2_lineage": "untransmitted", "hap2": "0"}
    segments: SegmentMap = {
        "MOTHER": [{**lanes, "start": 60 * MB, "end": 64 * MB, "hap1": "0", "hap2": "1", "hap2_lineage": "maternal"}],
        "AUNT": [{**lanes, "start": start, "end": end, "hap1": homolog} for start, end, homolog in blocks],
    }
    if father:
        segments["FATHER"] = [{**segments["MOTHER"][0], "hap1_lineage": "paternal", "hap2_lineage": "paternal"}]
    members = [
        {"sample_id": "MOTHER", "role": "mother", "parent_side": "maternal"},
        {"sample_id": "FATHER", "role": "father", "parent_side": "paternal"},
        {"sample_id": "AUNT", "role": "relative", "parent_side": None},
    ]
    own = {False: "0|0", True: "1|1", None: "0|1"}
    names, his = (["MOTHER", "AUNT", "FATHER"], ["0|0"]) if father else (["MOTHER", "AUNT"], [])
    genotypes: Genotypes = [(pos, names, ["0|1", own[off], *his]) for pos, off in markers]
    genotypes.sort(key=lambda site: site[0])
    return failing_relatives(members, _response(genotypes, REGION), segments, REGION, []).get(("AUNT", "maternal"))


def _flanks(
    left: Mapping[int, bool | None], right: Mapping[int, bool | None] | None = None
) -> list[tuple[int, bool | None]]:
    """Markers by their distance to the region in kb; ``right`` as ``left`` where not given."""
    return [(REGION.start - kb * 1_000, off) for kb, off in left.items()] + [
        (REGION.end + kb * 1_000, off) for kb, off in (left if right is None else right).items()
    ]


def _spaced(count: int, step: int = 10, off: Sequence[int] = ()) -> dict[int, bool]:
    """``count`` markers every ``step`` kb outward, those at the places of ``off`` naming the other homolog."""
    return {(place + 1) * step: place in off for place in range(count)}


@pytest.mark.parametrize("flank", ["left", "right"])
def test_each_flank_needs_six_markers_and_the_region_s_own_count_on_neither(flank: str) -> None:
    def few(count: int) -> list[tuple[int, bool]]:
        both = (_spaced(count), _spaced(40)) if flank == "left" else (_spaced(40), _spaced(count))
        inside = [(REGION.start + kb * 1_000, False) for kb in range(0, 101, 10)]
        return _flanks(*both) + inside

    assert _judged(few(6)) is None
    failure = _judged(few(5))
    assert failure is not None and (failure.reason, failure.flank, failure.markers) == ("too_few_markers", flank, 5)


def test_a_flank_may_be_off_the_block_at_one_marker_in_ten() -> None:
    assert _judged(_flanks(_spaced(20, off=(3, 9)), _spaced(20))) is None
    failure = _judged(_flanks(_spaced(20, off=(3, 9, 15)), _spaced(20)))
    assert failure == PgtUnusedRelativeOut(
        sample="AUNT", side="maternal", reason="markers_off_block", flank="left", markers=20, discordance=0.15
    )


@pytest.mark.parametrize(("homozygous", "fails"), [(2, True), (3, False)])
def test_a_relative_homozygous_at_no_more_than_one_site_in_ten_has_both_homologs(homozygous: int, fails: bool) -> None:
    # Her block names one. Twenty sites within 250 kb of the region, and beyond them enough that bear the block out.
    near = {(place + 1) * 10: False if place < homozygous else None for place in range(20)}
    failure = _judged(_flanks({**near, **{300 + kb: False for kb in range(20)}}, _spaced(20)))
    assert failure == (
        PgtUnusedRelativeOut(
            sample="AUNT", side="maternal", reason="markers_off_block", flank="left", markers=20, discordance=0.9
        )
        if fails
        else None
    )


def test_a_flank_with_many_markers_does_not_hide_the_other_one() -> None:
    failure = _judged(_flanks(_spaced(100, step=2), _spaced(6, off=range(6))))
    assert failure is not None and (failure.flank, failure.markers, failure.discordance) == ("right", 6, 1.0)


def test_the_markers_within_250_kb_are_read_or_the_nearest_twenty() -> None:
    # 25 of them within 250 kb: what lies further out is not read.
    assert _judged(_flanks({**_spaced(25), **{300 + kb: True for kb in range(100)}}, _spaced(25))) is None
    # Ten within 250 kb name the block's homolog, and the next ten the other one.
    failure = _judged(_flanks(_spaced(20, step=25, off=range(10, 20)), _spaced(20)))
    assert failure is not None and (failure.markers, failure.discordance) == (20, 0.5)


@pytest.mark.parametrize(("distance", "failure"), [(32_000, None), (27_000, ("too_few_markers", "right", 5))])
@pytest.mark.parametrize("beyond", ["1", "?"], ids=["the other homolog", "a grey stretch"])
def test_a_crossover_beside_the_region_leaves_a_relative_with_enough_markers_before_it(
    distance: int, failure: tuple[Any, ...] | None, beyond: str
) -> None:
    change = REGION.end + distance
    # A marker every 5 kb, and each follows the block.
    markers = [(pos, pos >= change) for pos in range(REGION.start - MB, REGION.end + MB, 5_000)]

    failed = _judged(markers, blocks=[(60 * MB, change - 1, "0"), (change, 64 * MB, beyond)])

    assert (failed and (failed.reason, failed.flank, failed.markers)) == failure


@pytest.mark.parametrize(("distance", "used"), [(249_000, False), (251_000, True)])
def test_with_one_known_parent_a_relative_whose_block_changes_near_the_region_is_not_used(
    distance: int, used: bool
) -> None:
    # It may be a switch in the mother's phase, which an embryo's block may read through.
    change = REGION.end + distance
    markers = [(pos, pos >= change) for pos in range(REGION.start - MB, REGION.end + MB, 5_000)]

    failed = _judged(markers, blocks=[(60 * MB, change - 1, "0"), (change, 64 * MB, "1")], father=False)

    assert failed == (None if used else PgtUnusedRelativeOut(sample="AUNT", side="maternal", reason="block_changes"))


@pytest.mark.parametrize(("before", "after", "flank"), [("0", "1", "right"), ("0", "?", "right"), ("?", "0", "left")])
def test_a_block_that_changes_in_the_region_leaves_a_flank_without_a_marker(before: str, after: str, flank: str) -> None:
    change = REGION.start + 50_000
    failed = _judged(_flanks(_spaced(40)), blocks=[(60 * MB, change, before), (change + 1, 64 * MB, after)])

    assert failed is not None and (failed.reason, failed.flank, failed.markers) == ("too_few_markers", flank, 0)


NEAR, FAR = 249_000, 251_000


@pytest.mark.parametrize(
    ("blocks", "named"),
    [
        ([(60 * MB, REGION.start - NEAR - 1, "1"), (REGION.start - NEAR, 64 * MB, "0")], [REGION.start - NEAR]),
        ([(60 * MB, REGION.start - FAR - 1, "1"), (REGION.start - FAR, 64 * MB, "0")], []),
        ([(60 * MB, REGION.end + NEAR - 1, "0"), (REGION.end + NEAR, 64 * MB, "1")], [REGION.end + NEAR]),
        ([(60 * MB, REGION.end + FAR - 1, "0"), (REGION.end + FAR, 64 * MB, "1")], []),
        # One block ends or begins beyond the 250 kb and the other one within them: the crossover lies between the two.
        ([(60 * MB, REGION.start - FAR, "1"), (REGION.start - NEAR, 64 * MB, "0")], [REGION.start - NEAR]),
        ([(60 * MB, REGION.end + NEAR, "0"), (REGION.end + FAR, 64 * MB, "1")], [REGION.end + FAR]),
        # She has no homolog of that parent's there.
        ([(60 * MB, REGION.end, "0"), (REGION.end + 1, 64 * MB, None)], [REGION.end + 1]),
    ],
)
def test_a_crossover_within_250_kb_of_the_region_is_named_on_its_own_side(
    blocks: list[tuple[int, int, str | None]], named: list[int]
) -> None:
    aunt: Member = {"sample_id": "AUNT", "role": "relative", "parent_side": None}
    segments: SegmentMap = {
        "AUNT": [
            {
                "chr": "1", "start": start, "end": end,
                "hap1": homolog or "0", "hap1_lineage": "paternal" if homolog else "untransmitted",
                "hap2": "0", "hap2_lineage": "maternal",
            }
            for start, end, homolog in blocks
        ]
    }

    assert changes_near(aunt, "paternal", segments, REGION, None) == named
    assert changes_near(aunt, "maternal", segments, REGION, None) == []


@pytest.mark.parametrize("homolog", ["paternal", "maternal"])
@pytest.mark.parametrize("marked", [True, False], ids=["an end left unread", "no marker yet"])
def test_a_child_s_grey_end_is_a_crossover_only_where_it_has_markers_there(homolog: Origin, marked: bool) -> None:
    # Its block is grey up to its first marker, and where the markers of an end name the other homolog.
    child: Member = {"sample_id": "CHILD", "role": "proband", "parent_side": None}
    lane = "hap1" if homolog == "paternal" else "hap2"
    change = REGION.start - 100_000
    blocks = {"chr": "1", "hap1": "0", "hap1_lineage": "paternal", "hap2": "0", "hap2_lineage": "maternal"}
    segments: SegmentMap = {
        "CHILD": [{**blocks, lane: "?", "start": 60 * MB, "end": change - 1}, {**blocks, "start": change, "end": 64 * MB}]
    }
    # The other parent's markers there tell nothing of this one's homolog.
    before = PhasedMarker(pos=change - 1_000, **{"hap1": 1, "hap2": 1, **({} if marked else {lane: None})})
    markers = PhasedMarkerResponse(
        chr="1", start=60 * MB, end=64 * MB,
        samples=[PhasedMarkerSample(sample="CHILD", markers=[before], qc=PhasedSampleQc(informative_sites=1))],
    )

    assert changes_near(child, homolog, segments, REGION, markers) == ([change] if marked else [])


def test_a_parent_of_the_embryos_has_no_crossover_of_its_own() -> None:
    # The father's blocks go from both his X's in the pseudo-autosomal region to his one X past its edge.
    father: Member = {"sample_id": "FATHER", "role": "father", "sex": "male", "parent_side": "paternal"}
    lanes = {"chr": "1", "hap1": "0", "hap1_lineage": "paternal", "hap2": "1"}
    segments: SegmentMap = {
        "FATHER": [
            {**lanes, "hap2_lineage": "paternal", "start": 60 * MB, "end": REGION.start - NEAR - 1},
            {**lanes, "hap2_lineage": "untransmitted", "start": REGION.start - NEAR, "end": 64 * MB},
        ]
    }

    assert changes_near(father, "paternal", segments, REGION, None) == []
    assert changes_near({**father, "parent_side": None}, "paternal", segments, REGION, None) == [REGION.start - NEAR]


def test_markers_past_a_crossover_do_not_bear_out_the_homolog_at_the_region() -> None:
    # Her blocks change 300 kb before the region, and every marker follows them; but four of the hundred on that
    # flank alone lie on the homolog she has at the region.
    change = REGION.start - 300_000
    left = [(REGION.start - kb * 1_000, False) for kb in (50, 100, 150, 200)]
    past = [(change - kb * 1_000, True) for kb in range(1, 97)]
    right = _flanks({}, _spaced(40))

    failure = _judged([*past, *left, *right], blocks=[(60 * MB, change, "1"), (change, 64 * MB, "0")])

    assert failure is not None
    assert (failure.reason, failure.flank, failure.markers) == ("too_few_markers", "left", 4)


def test_a_relative_whose_block_names_no_homolog_at_the_region_is_not_judged() -> None:
    assert _judged([(REGION.start, True)], blocks=[(60 * MB, 64 * MB, "?")]) is None


# --- what a failure leaves -----------------------------------------------------------------------


def _without(case: Mapping[str, Any], *failing: tuple[str, Origin]) -> tuple[disease.DiseaseModel, dict[str, str], set[tuple[str, Origin]]]:
    """The disease haplotype of a shared case where these relatives fail the check, each embryo's call against
    it, and whom it rests on."""
    region = _region(case["region"])
    members = rule_members(case["members"], case.get("clear_donor"))
    model, samples, rests_on = disease.infer_from_checked(
        samples=case["samples"], members=members, inheritance_model=case["inheritance_model"], region=region, failing=failing
    )
    calls = {
        str(member["sample_id"]): assess_member(model=model, samples=samples, member=member, region=region).state
        for member in members
        if member.get("role") == "embryo"
    }
    return model, calls, rests_on


def _read(case: Mapping[str, Any]) -> list[tuple[str, Origin]]:
    """The relatives the case's disease haplotype is read from, with the sides."""
    members = rule_members(case["members"], case.get("clear_donor"))
    parents = {member["sample_id"] for member in members if member["parent_side"]}
    return sorted((sample, side) for sample, side in _without(case)[2] if sample not in parents)


READ_FROM_A_RELATIVE = [case for case in CASES if _read(case)]


@pytest.mark.parametrize("case", READ_FROM_A_RELATIVE, ids=[case["name"] for case in READ_FROM_A_RELATIVE])
def test_a_relative_who_fails_takes_calls_away_and_turns_or_adds_none(case: dict[str, Any]) -> None:
    before, calls, _ = _without(case)
    read = _read(case)
    for failing in [*([one] for one in read), read]:
        model, after, rests_on = _without(case, *failing)
        # Whoever was read before is held to the embryos' gates still, a child of the couple.
        assert rests_on >= set(read)
        assert set(model.signatures) <= set(before.signatures)
        assert set(before.undecided_sides) <= set(model.undecided_sides)
        assert all(after[embryo] in (call, "uninformative") for embryo, call in calls.items())


def _misread(case: Mapping[str, Any]) -> Iterator[tuple[tuple[str, Origin], dict[str, Any]]]:
    """The shared case with one lane of one member, no parent and no embryo, naming another homolog, or one where it
    named none, with that member and the side. A child of the couple can only have the other homolog of the lane's
    parent, and a relative one of the parents it shares a homolog with or, of the mother's family alone, of hers."""
    members = {member["sample_id"]: member for member in rule_members(case["members"], case.get("clear_donor"))}
    for place, sample in enumerate(case["samples"]):
        member = members.get(sample["sample"])
        if member is None or member["parent_side"] or member["role"] == "embryo":
            continue
        told = {(lane, one.get(f"{lane}_lineage")) for one in sample["segments"] for lane in LANES}
        child = told <= {(lane, side) for lane, of in LANES.items() for side in (None, "unknown", of)}
        if child and member["role"] == "father":
            continue  # The embryos' own, whom the case does not name so: his lanes are his two homologs.
        shared = {side for side in SIDES if side in {of for _, of in told}}
        if member["mothers_family"]:
            shared = {"maternal"}
        for (lane, of), homolog in product(LANES.items(), ("0", "1")):
            for side in {of} if child else shared:
                misread = [
                    one
                    if child and one[lane] not in ("0", "1")
                    else {**one, lane: homolog, **({} if child else {f"{lane}_lineage": side})}
                    for one in sample["segments"]
                ]
                if misread != sample["segments"]:
                    samples = [*case["samples"]]
                    samples[place] = {**sample, "segments": misread}
                    yield (str(sample["sample"]), side), {**case, "samples": samples}


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_whoever_s_misread_block_would_turn_a_call_is_checked(case: dict[str, Any]) -> None:
    _, calls, _ = _without(case)
    for relative, misread in _misread(case):
        _, turned, _ = _without(misread)
        if any(call not in ("uninformative", calls[embryo]) for embryo, call in turned.items()):
            _, after, rests_on = _without(misread, relative)
            assert relative in rests_on
            _, others, _ = _without({**case, "samples": [one for one in case["samples"] if one["sample"] != relative[0]]})
            # Each embryo is called rightly, not called, or called as the others tell, and none at risk is cleared.
            for embryo, call in after.items():
                assert call in ("uninformative", calls[embryo], others[embryo])
                assert calls[embryo] != "affected_or_at_risk" or call in ("uninformative", "affected_or_at_risk")


def _case(name: str) -> dict[str, Any]:
    [case] = [case for case in CASES if case["name"] == name]
    return case


def test_recessive_a_haplotype_the_others_tell_stands_without_a_relative_who_fails() -> None:
    case = _case("recessive: an affected grandmother, a mother by her role, is not the embryos' parent")
    model, calls, rests_on = _without(case, ("GRANDMOTHER", "maternal"))
    # The affected child tells the mother's haplotype alone, and it is the same one.
    assert ("GRANDMOTHER", "maternal") in rests_on and model.undecided_sides == ()
    assert calls == _without(case)[1]


@pytest.mark.parametrize(
    ("name", "relative"),
    [
        # He has the disease haplotype: it is read from him as from the son.
        ("X-linked recessive, his family: an affected brother of the mother: every embryo is called", "UNCLE"),
        # Beside a son it is not read from her, but with the mother's other X she would leave that one in doubt.
        ("X-linked recessive, the mother's other X: her affected sister, who is related to the father too, the father "
         "unaffected: with the disease haplotype alone, every embryo is called", "AUNT"),
        ("X-linked recessive, the mother's other X: her affected sister with the disease haplotype beside it: every "
         "embryo is called", "AUNT"),
    ],
    ids=["her brother", "her sister", "her sister, with both of her X's"],
)
def test_x_linked_a_relative_with_the_disease_who_fails_leaves_the_other_x_open(name: str, relative: str) -> None:
    case = _case(name)
    before, calls, _ = _without(case)
    model, after, rests_on = _without(case, (relative, "maternal"))
    assert (relative, "maternal") in rests_on
    # The affected son tells the disease haplotype still.
    assert model.signatures == before.signatures
    assert (before.undecided_sides, model.undecided_sides) == ((), ("maternal",))
    withheld = {embryo for embryo, call in after.items() if call != calls[embryo]}
    assert withheld and {calls[embryo] for embryo in withheld} == {"unaffected_non_carrier"}


# --- from the phased genotypes to the calls -------------------------------------------------------

ROI = {"roi_query": "GENE1", "roi_label": "GENE1", "roi_source": "gene", "roi_chr": "1", "roi_start": 15 * MB,
       "roi_end": 15 * MB + 100_000}
# The aunt's crossover, 300 kb before the region. In a file with a site every 10 kb her block runs on past it.
CROSSED = 15 * MB - 300_000


def _analysis(
    monkeypatch: pytest.MonkeyPatch,
    aunt: tuple[tuple[str, str], tuple[str, str]],
    *,
    affected: Sequence[str],
    clear: Sequence[str] = (),
    others: Homologs | None = None,
) -> tuple[PgtIndicationOut, list[tuple[int, int]]]:
    """The dominant indication of a family whose ``aunt`` has these homologs before ``CROSSED`` and from it on,
    and the windows the markers were read over."""
    before, after = ({**BASE, **(others or {}), "AUNT": held} for held in aunt)
    span = {"start": 4_000, "end": 30 * MB, "step": 10_000}
    genotypes = [
        early if early[0] < CROSSED else late
        for early, late in zip(phased_genotypes(before, **span), phased_genotypes(after, **span))
    ]
    context = pgt_context(
        {name: ROLES[name] for name in before}, _links(list(before)), affected=affected,
        carrier_status=dict.fromkeys(clear, "not_carrier"),
    )
    blocks = stored_blocks(context, genotypes, chrom="1", chrom_size=30 * MB)
    windows: list[tuple[int, int]] = []
    read_markers = pgt_analysis.get_family_phased_markers_response

    async def counted(context: Any, *, chr: str, start: int, end: int) -> PhasedMarkerResponse:
        windows.append((start, end))
        return await read_markers(context, chr=chr, start=start, end=end)

    monkeypatch.setattr(pgt_analysis, "get_family_phased_markers_response", counted)
    return analysed_indication(monkeypatch, context, genotypes, blocks, model="AD", roi=ROI), windows


def _calls(indication: PgtIndicationOut) -> dict[str, str | None]:
    return {embryo.sample: embryo.call for embryo in indication.embryos}


def test_an_affected_aunt_whose_block_misses_her_crossover_names_no_disease_haplotype(monkeypatch) -> None:
    # She and the mother have the disease on GF0, which E2 has too. Her block shows GM0 alone of the mother's:
    # read so, E1 would be called at risk and E2 unaffected.
    indication, windows = _analysis(monkeypatch, (("GF1", "GM0"), ("GF0", "GM0")), affected=("MOTHER", "AUNT"))

    assert indication.unused_relatives == [
        PgtUnusedRelativeOut(sample="AUNT", side="maternal", reason="too_few_markers", flank="right", markers=0)
    ]
    assert (indication.disease_haplotype_resolved, indication.disease_haplotypes) == (False, [])
    assert _calls(indication) == {"E1": "uninformative", "E2": "uninformative"}
    # Nor is the aunt's own state read from that block.
    assert {member.sample: member.risk_state for member in indication.members}["AUNT"] == "uninformative"
    # One read of the markers, for the embryos and for her.
    assert windows == [(14 * MB, 16 * MB + 100_000)]


def test_an_affected_aunt_is_used_where_her_markers_bear_out_her_block(monkeypatch) -> None:
    # She has GM0 alone of the mother's all along: that is the disease haplotype.
    indication, _ = _analysis(monkeypatch, (("GF1", "GM0"), ("GF1", "GM0")), affected=("MOTHER", "AUNT"))

    assert indication.unused_relatives == []
    assert [(one.origin, one.homolog) for one in indication.disease_haplotypes] == [("maternal", "1")]
    assert _calls(indication) == {"E1": "affected_or_at_risk", "E2": "unaffected_non_carrier"}


def test_a_failing_aunt_leaves_the_haplotype_the_others_tell(monkeypatch) -> None:
    # The mother and the grandfather share GF0. The aunt's block shows it all along, though she has GF1 from
    # the crossover on.
    indication, _ = _analysis(
        monkeypatch, (("GF0", "GM1"), ("GF1", "GM1")), affected=("MOTHER", "MGF", "AUNT")
    )

    assert [(one.sample, one.reason, one.flank) for one in indication.unused_relatives] == [
        ("AUNT", "markers_off_block", "left")
    ]
    assert indication.disease_haplotype_resolved is True
    assert _calls(indication) == {"E1": "unaffected_non_carrier", "E2": "affected_or_at_risk"}


def test_a_failing_relative_who_is_no_carrier_takes_no_haplotype_away(monkeypatch) -> None:
    # The mother and her brother share both of her homologs. The aunt, recorded as not a carrier, would leave
    # GF0: her block shows GM0 all along, though she has GM1 from the crossover on.
    indication, _ = _analysis(
        monkeypatch, (("GF1", "GM0"), ("GF1", "GM1")), affected=("MOTHER", "UNCLE"), clear=["AUNT"],
        others={"UNCLE": ("GF0", "GM0")},
    )

    assert [(one.sample, one.reason) for one in indication.unused_relatives] == [("AUNT", "markers_off_block")]
    assert _calls(indication) == {"E1": "uninformative", "E2": "uninformative"}
