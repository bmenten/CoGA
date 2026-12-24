"""An aunt or uncle in a PGT family: a grandparents' child beside the embryos' parent.

It has one homolog from each grandparent, and each grandparent tells of that one alone. So its
lane from a grandparent who is not read is unknown (it may be the homolog the parent has from the
same grandparent), not untransmitted, and an affected aunt with such a lane does not say which
haplotype she shares with an affected parent (``annotate_lineage``, ``infer_disease_haplotypes``).
So it is wherever the other parent of a relative is kin to the embryos' parents, as an uncle of
the other side who has children with the aunt.
The same holds of a relative of unknown degree linked to another member than a parent. A relative
linked to one sample of a person is linked to the person.

Synthetic IDs and genotypes only; for the calls only the stores are stubbed
(``_pgt_haplotype_pipeline``).
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.schemas.pgt import PgtIndicationOut
from backend.app.services.haplotype_ibd_matching import relative_links
from backend.app.services.haplotype_lineage_service import annotate_lineage, build_pedigree
from backend.tests._pgt_haplotype_pipeline import analysed_indication, pgt_context, phased_genotypes, stored_blocks

MB = 1_000_000
Homologs = dict[str, tuple[str, ...]]
Pairs = tuple[tuple[str, str], ...]

ROLES = {
    "MGF": ("father", "male"), "MGM": ("mother", "female"), "MGM2": ("mother", "female"),
    "FATHER": ("father", "male"), "MOTHER": ("mother", "female"), "PARTNER": ("father", "male"),
    "AUNT": ("relative", "female"), "UNCLE": ("relative", "male"), "COUSIN": ("relative", "female"),
    "HALF": ("sibling", "female"), "CHILD": ("proband", "female"), "E1": ("embryo", "female"), "E2": ("embryo", "female"),
    "PGF": ("father", "male"), "PGM": ("mother", "female"), "PAUNT": ("relative", "female"),
    "GGF": ("father", "male"), "GGM": ("mother", "female"), "GAUNT": ("relative", "female"),
    "GGGF": ("father", "male"), "GGAUNT": ("relative", "female"),
    "COUSIN2": ("relative", "female"),
    "STEP": ("father", "male"), "HAUNT": ("relative", "female"), "REL": ("relative", "male"),
    "PUNCLE": ("father", "male"), "PGGM": ("mother", "female"), "GPGM": ("mother", "female"),
}
# Parent, child, as far as each test's file holds them.
PARENTS = {
    "MGF": ("MOTHER", "AUNT", "UNCLE"), "MGM": ("MOTHER", "AUNT", "UNCLE", "HAUNT"), "AUNT": ("COUSIN",),
    "FATHER": ("E1", "E2", "CHILD"), "MOTHER": ("E1", "E2", "CHILD", "HALF"), "PARTNER": ("HALF",), "STEP": ("HAUNT",),
    "PGF": ("FATHER", "PAUNT"), "PGM": ("FATHER", "PAUNT", "PUNCLE"), "GGF": ("MGM", "GAUNT"), "GGM": ("MGM", "GAUNT"),
    "GGGF": ("GGF", "GGAUNT"), "PGGM": ("PGF",), "GPGM": ("MGF", "STEP"),
}
# Each member's two homologs, named by who had them first: the mother has GF0 of the grandfather
# and GM0 of the grandmother.
MOTHER = ("GF0", "GM0")
BASE: Homologs = {
    "MGF": ("GF0", "GF1"), "MGM": ("GM0", "GM1"), "FATHER": ("F0", "F1"), "MOTHER": MOTHER,
    "E1": ("F0", "GM0"), "E2": ("F1", "GF0"),
}
# The mother's sister and the father's brother have children together.
TWO_COUPLES: Homologs = {
    "PGM": ("F0", "PM1"), "PUNCLE": ("F0", "PF1"), "AUNT": ("GF0", "GM1"), "COUSIN": ("F0", "GF0"),
}
THEIR_CHILDREN = (("PUNCLE", "COUSIN"), ("PUNCLE", "COUSIN2"), ("AUNT", "COUSIN2"))


def _links(names: list[str], also: Pairs = ()) -> list[dict[str, Any]]:
    """The parent-child links among ``names`` and those of ``also``; MGM2 is the grandmother's
    second sample."""
    links: list[dict[str, Any]] = [
        {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": child, "role_a": ROLES[parent][0]}
        for parent, child in (*((parent, child) for parent in PARENTS for child in PARENTS[parent]), *also)
        if parent in names and child in names
    ]
    if "MGM2" in names:
        links.append({"relationship_type": "same_individual", "sample_id_a": "MGM", "sample_id_b": "MGM2"})
    return links


def _lanes(
    homologs: Homologs,
    *,
    chrom: str = "1",
    also: Pairs = (),
    absent: tuple[str, ...] = (),
    linked: tuple[str, str] | None = None,
    recognised: bool = False,
) -> dict[str, set[tuple[str, str]]]:
    """Each member's lanes over 4 Mb (``annotate_lineage``), as lineage and homolog, hap1 first.
    The mother's homolog 0 is GF0, 1 is GM0. ``also``: parent-child links besides ``PARENTS``.
    ``absent``: members recorded in the family who are not in the phased file.
    ``linked``: a member and its relative of unknown degree, read at a locus in the middle, or,
    when the genome-wide test ``recognised`` the two as parent and child, along the whole."""
    names = [*homologs, *absent]
    relative = [{"relationship_type": "relative", "sample_id_a": linked[0], "sample_id_b": linked[1]}] if linked else []
    block = {"chr": chrom, "start": 60 * MB, "end": 64 * MB, "hap1": "0", "hap2": "1", "ps": None}
    annotated = annotate_lineage(
        sample_rows=[{"sample_id": name, "role": ROLES[name][0], "sex": ROLES[name][1]} for name in names],
        relationship_rows=_links(names, also) + relative,
        segments_by_name={name: [dict(block)] for name in homologs},
        genotype_rows=phased_genotypes(homologs, start=60 * MB, end=64 * MB, step=2_500),
        chrom=chrom,
        region_start=60 * MB,
        region_end=64 * MB,
        assembly_name="GRCh38",
        parent_or_child=[(linked[1], linked[0])] if linked and recognised else (),
        relative_loci={linked[1]: ((62 * MB, 62 * MB + 50_000),)} if linked and not recognised else {},
    )
    return {
        name: {(f"{seg['hap1_lineage']}{seg['hap1']}", f"{seg['hap2_lineage']}{seg['hap2']}") for seg in segments}
        for name, segments in annotated.items()
    }


def _without(*names: str, **more: tuple[str, ...]) -> Homologs:
    return {name: held for name, held in {**BASE, **more}.items() if name not in names}


@pytest.mark.parametrize("parents", ["couple", "donor"])
@pytest.mark.parametrize(
    ("held", "both_read", "grandmother_read"),
    [
        (("GF0", "GM0"), ("maternal0", "maternal1"), ("unknown0", "maternal1")),
        (("GF1", "GM0"), ("untransmitted0", "maternal1"), ("unknown0", "maternal1")),
        (("GF0", "GM1"), ("maternal0", "untransmitted0"), ("unknown0", "untransmitted0")),
        (("GF1", "GM1"), ("untransmitted0", "untransmitted0"), ("unknown0", "untransmitted0")),
    ],
)
def test_each_lane_of_an_aunt_is_read_from_its_own_grandparent(
    parents: str, held: tuple[str, str], both_read: tuple[str, str], grandmother_read: tuple[str, str]
) -> None:
    donor = ("FATHER",) if parents == "donor" else ()

    assert _lanes(_without(*donor, AUNT=held))["AUNT"] == {both_read}
    # Without the grandfather's genotypes nothing tells which of his homologs she has.
    assert _lanes(_without(*donor, "MGF", AUNT=held))["AUNT"] == {grandmother_read}


def test_a_grandmother_sampled_twice_tells_of_one_lane_of_the_aunt() -> None:
    assert _lanes(_without("MGF", MGM2=("GM0", "GM1"), AUNT=("GF0", "GM0")))["AUNT"] == {("unknown0", "maternal1")}


def test_the_lane_of_a_parent_outside_the_family_is_untransmitted() -> None:
    # A grandmother's other homolog, a half-sibling's lane from the mother's other partner and a
    # cousin's from the aunt's hold none of the mother's.
    lanes = _lanes(_without("MGF", HALF=("P0", "GM0"), AUNT=("GF0", "GM0"), COUSIN=("GM0", "Q0")))

    assert lanes["MGM"] == {("maternal1", "untransmitted0")}
    assert lanes["HALF"] == {("untransmitted0", "maternal1")}
    assert lanes["COUSIN"] == {("maternal1", "untransmitted0")}


def test_a_cousin_carrying_the_aunt_s_unread_lane_is_unknown_there() -> None:
    lanes = _lanes(_without("MGF", AUNT=("GF0", "GM0"), COUSIN=("GF0", "Q0")))

    assert lanes["COUSIN"] == {("unknown0", "untransmitted0")}


def test_an_aunt_s_own_child_tells_nothing_of_the_lane_it_does_not_have() -> None:
    # The father's child too, so read from him: it has the grandmother's homolog of her, and GF0 stays unread.
    family = _without("MGF", AUNT=("GF0", "GM0"), COUSIN=("F0", "GM0"))

    assert _lanes(family, also=(("FATHER", "COUSIN"),))["AUNT"] == {("unknown0", "maternal1")}


def test_on_the_x_an_aunt_has_one_lane_from_each_grandparent_and_an_uncle_the_grandmother_s_alone() -> None:
    # Outside the PARs the grandfather gives his one X to both sisters, and none to his son.
    family = _without(
        MGF=("GF0",), FATHER=("F0",), E1=("F0", "GM0"), E2=("F0", "GF0"), AUNT=("GF0", "GM1"), UNCLE=("GM0",)
    )

    lanes = _lanes(family, chrom="X")

    assert lanes["AUNT"] == {("maternal0", "untransmitted0")}
    assert lanes["UNCLE"] == {("maternal1", "maternal1")}
    lanes = _lanes({name: held for name, held in family.items() if name != "MGF"}, chrom="X")
    assert lanes["AUNT"] == {("unknown0", "untransmitted0")}
    assert lanes["UNCLE"] == {("maternal1", "maternal1")}
    lanes = _lanes({name: held for name, held in family.items() if name != "MGM"}, chrom="X")
    assert lanes["AUNT"] == {("maternal0", "unknown0")}


def test_on_the_x_the_father_s_sister_has_no_lane_from_his_father_to_share() -> None:
    # The father's one X is his mother's: what his father gave his sister is none of it.
    family: Homologs = {
        "PGM": ("PM0", "PM1"), "FATHER": ("PM0",), "MOTHER": MOTHER, "PAUNT": ("PF0", "PM0"), "E1": ("PM0", "GF0")
    }

    assert _lanes(family, chrom="X")["PAUNT"] == {("untransmitted0", "paternal0")}
    # Her father is recorded, and his mother read: his X is none of the father's all the same.
    family["PGGM"] = ("PF0", "PF1")
    assert _lanes(family, chrom="X", absent=("PGF",))["PAUNT"] == {("untransmitted0", "paternal0")}


def test_a_half_aunt_recorded_with_another_parent_has_none_of_the_mother_s_homologs_from_him() -> None:
    family = _without(HAUNT=("S0", "GM0"), STEP=("S0", "S1"))

    assert _lanes(family)["HAUNT"] == {("untransmitted0", "maternal1")}
    # Her own father not recorded, or the mother's not: the two may be one man.
    assert _lanes({name: held for name, held in family.items() if name != "STEP"})["HAUNT"] == {("unknown0", "maternal1")}
    assert _lanes({name: held for name, held in family.items() if name != "MGF"})["HAUNT"] == {("unknown0", "maternal1")}


def test_a_half_aunt_by_the_grandfather_s_brother_may_have_the_mother_s_homolog_from_him() -> None:
    # The brothers have GF0 of their mother; he is recorded, and not in the file.
    family = _without(GPGM=("GF0", "X0"), HAUNT=("GF0", "GM0"))

    assert _lanes(family, absent=("STEP",))["HAUNT"] == {("unknown0", "maternal1")}


@pytest.mark.parametrize(
    ("missing", "read"),
    [
        ((), ("paternal0", "maternal0")),
        # The aunt has a homolog of a grandfather who is not read, or is not read herself.
        (("MGF",), ("paternal0", "unknown0")),
        (("AUNT",), ("paternal0", "unknown0")),
    ],
)
def test_the_child_of_an_aunt_and_the_father_s_brother_may_have_homologs_of_both_parents(
    missing: tuple[str, ...], read: tuple[str, str]
) -> None:
    family = {name: held for name, held in _without(**TWO_COUPLES).items() if name not in missing}

    assert _lanes(family, also=THEIR_CHILDREN, absent=missing)["COUSIN"] == {read}


def test_a_great_aunt_is_read_from_both_great_grandparents() -> None:
    family = _without(GGF=("GM0", "X1"), GGM=("GM1", "Y1"), GAUNT=("GM0", "Y1"))

    lanes = _lanes(family)

    assert lanes["GGF"] == {("maternal1", "untransmitted0")}
    assert lanes["GAUNT"] == {("maternal1", "untransmitted0")}
    del family["GGM"]
    assert _lanes(family)["GAUNT"] == {("maternal1", "unknown0")}
    # A generation further back too.
    family |= {"GGGF": ("GM0", "Z1"), "GGAUNT": ("GM0", "W0")}
    assert _lanes(family)["GGAUNT"] == {("maternal1", "unknown0")}


# --- a couple who are related ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("grandmother", "read"),
    [
        (("A0", "B1"), ("paternal0", "maternal1")),
        (("A1", "B1"), ("untransmitted0", "maternal1")),
        # B0 came down to both parents: it is one homolog with two names, and she is read by neither.
        (("A0", "B0"), ("paternal0", "unknown0")),
    ],
)
def test_a_member_of_both_parents_lines_is_read_from_her_child_and_from_her_parents(
    grandmother: tuple[str, str], read: tuple[str, str]
) -> None:
    # The father is the brother of the mother's mother.
    family = _without(
        GGF=("A0", "A1"), GGM=("B0", "B1"), FATHER=("A0", "B0"), MGM=grandmother, MOTHER=("GF0", grandmother[1]),
        E1=("A0", grandmother[1]), E2=("B0", "GF0"),
    )

    assert _lanes(family, also=(("GGF", "FATHER"), ("GGM", "FATHER")))["MGM"] == {read}


# --- relatives of unknown degree -----------------------------------------------------------------


@pytest.mark.parametrize("recognised", [False, True])
@pytest.mark.parametrize(
    ("linked", "held", "read"),
    [
        # Of the mother, he shares the one homolog.
        ("MOTHER", ("Q0", "GM0"), ("untransmitted0", "maternal1")),
        # Of her sister or her mother: he may be her brother, with her other homolog.
        ("AUNT", ("GF0", "GM0"), ("unknown0", "maternal1")),
        ("MGM", ("GF0", "GM0"), ("unknown0", "maternal1")),
    ],
)
def test_a_relative_has_no_other_homolog_of_a_parent_only_where_he_is_linked_to_that_parent(
    linked: str, held: tuple[str, str], read: tuple[str, str], recognised: bool
) -> None:
    family = _without(AUNT=("GF1", "GM0"), REL=held)

    assert _lanes(family, linked=(linked, "REL"), recognised=recognised)["REL"] == {read}


def test_a_relative_link_holds_for_every_sample_of_both_persons() -> None:
    links = [
        {"relationship_type": "relative", "sample_id_a": "MOTHER", "sample_id_b": "INDEX"},
        {"relationship_type": "same_individual", "sample_id_a": "MOTHER", "sample_id_b": "MOTHER2"},
        {"relationship_type": "same_individual", "sample_id_a": "INDEX", "sample_id_b": "INDEX2"},
    ]
    pedigree = build_pedigree([{"sample_id": name, "role": "relative"} for name in ("MOTHER", "INDEX")], links)

    assert set(relative_links(links)) == {
        (member, linked) for member in ("INDEX", "INDEX2") for linked in ("MOTHER", "MOTHER2")
    }
    assert pedigree.relatives("INDEX2") == {"MOTHER", "MOTHER2"}
    assert pedigree.relatives("MOTHER2") == {"INDEX", "INDEX2"}


# --- the disease haplotype and the calls ----------------------------------------------------------

ROI = {"roi_query": "GENE1", "roi_label": "GENE1", "roi_source": "gene", "roi_chr": "1", "roi_start": 15 * MB,
       "roi_end": 15 * MB + 100_000}


def _analysis(
    monkeypatch: pytest.MonkeyPatch, homologs: Homologs, *, affected: tuple[str, ...], also: Pairs = ()
) -> PgtIndicationOut:
    names = list(homologs)
    genotypes = phased_genotypes(homologs, start=4_000, end=30 * MB, step=4_000)
    context = pgt_context({name: ROLES[name] for name in names}, _links(names, also), affected=affected)
    blocks = stored_blocks(context, genotypes, chrom="1", chrom_size=30 * MB)
    return analysed_indication(monkeypatch, context, genotypes, blocks, model="AD", roi=ROI)


# Dominant, on the grandmother's homolog GM0, which the mother, her sister and E1 carry.
AFFECTED = ("MOTHER", "AUNT")
CALLED = {"E1": "affected_or_at_risk", "E2": "unaffected_non_carrier"}


@pytest.mark.parametrize("donor", [False, True])
@pytest.mark.parametrize(
    ("missing", "aunt", "affected", "resolved"),
    [
        # Both grandparents in the file: she shares the grandmother's homolog and not his.
        ((), ("GF1", "GM0"), AFFECTED, True),
        # She shares both of the mother's: nothing tells the disease's from the other one.
        ((), ("GF0", "GM0"), AFFECTED, False),
        ((), ("GF0", "GM0"), (*AFFECTED, "MGM"), True),
        # One grandparent in the file: she may share the other one's homolog too.
        (("MGM",), ("GF0", "GM0"), AFFECTED, False),
        (("MGF",), ("GF0", "GM0"), AFFECTED, False),
        (("MGF",), ("GF1", "GM0"), AFFECTED, False),
        (("MGF",), ("GF1", "GM0"), (*AFFECTED, "MGM"), True),
    ],
)
def test_an_affected_aunt_resolves_the_haplotype_only_where_she_shares_one_for_sure(
    monkeypatch, donor: bool, missing: tuple[str, ...], aunt: tuple[str, str], affected: tuple[str, ...], resolved: bool
) -> None:
    homologs = _without(*missing, *(["FATHER"] if donor else []), AUNT=aunt)

    indication = _analysis(monkeypatch, homologs, affected=affected)

    assert indication.disease_haplotype_resolved is resolved
    # Her markers and the grandmother's bear out their blocks.
    assert (indication.gated_members, indication.unused_relatives) == ([], [])
    calls = {embryo.sample: embryo.call for embryo in indication.embryos}
    assert calls == (CALLED if resolved else dict.fromkeys(CALLED, "uninformative"))


def test_affected_children_of_an_aunt_and_the_father_s_brother_resolve_no_haplotype_of_the_father_s(monkeypatch) -> None:
    # The disease homolog is the grandfather's GF0, and he is not in the file. Both children have F0
    # of their father too: that they share it for sure does not make it the disease's.
    family = {name: held for name, held in _without(**TWO_COUPLES).items() if name != "MGF"}
    family["COUSIN2"] = family["COUSIN"]

    indication = _analysis(monkeypatch, family, affected=("AUNT", "COUSIN", "COUSIN2"), also=THEIR_CHILDREN)

    assert not indication.disease_haplotype_resolved
    assert {embryo.call for embryo in indication.embryos} == {"uninformative"}


def test_a_homolog_both_related_parents_carry_resolves_no_haplotype_on_one_side(monkeypatch) -> None:
    # First cousins: the disease homolog G0 of their grandmother came down both lines. She and the
    # father are recorded as affected, and nobody else's status is known: E2 has it of the mother.
    family = _without(
        GGM=("G0", "G1"), PGF=("G0", "X0"), FATHER=("G0", "F1"), MGM=("G0", "GM1"), MOTHER=("GF0", "G0"),
        E1=("G0", "GF0"), E2=("F1", "G0"),
    )

    indication = _analysis(monkeypatch, family, affected=("GGM", "FATHER"), also=(("GGM", "PGF"),))

    assert not indication.disease_haplotype_resolved
    assert {embryo.call for embryo in indication.embryos} == {"uninformative"}


def test_an_affected_child_whose_block_was_not_read_on_one_side_rules_out_no_homolog_there(monkeypatch) -> None:
    # Two affected children with F0 and the disease homolog GF0 of the mother's. The second has no call where
    # the mother is heterozygous around the region of interest: read alone they would share F0 only, and E1,
    # with F1 and GF0, would read as unaffected.
    family = {
        "FATHER": ("F0", "F1"), "MOTHER": MOTHER, "COUSIN": ("F0", "GF0"), "COUSIN2": ("F0", "GF0"),
        "E1": ("F1", "GF0"), "E2": ("F0", "GM0"),
    }
    links = tuple((parent, child) for child in ("COUSIN", "COUSIN2") for parent in ("FATHER", "MOTHER"))
    genotypes = [
        (pos, names, [".|." if name == "COUSIN2" and pos < 15_600_000 and calls[names.index("MOTHER")] in ("0|1", "1|0")
                      else call for name, call in zip(names, calls)])
        for pos, names, calls in phased_genotypes(family, start=9 * MB, end=30 * MB, step=4_000)
    ]
    monkeypatch.setattr(f"{__name__}.phased_genotypes", lambda *_args, **_kwargs: genotypes)

    indication = _analysis(monkeypatch, family, affected=("COUSIN", "COUSIN2"), also=links)

    assert indication.disease_haplotypes == []
    assert {embryo.call for embryo in indication.embryos} == {"uninformative"}
