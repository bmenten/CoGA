"""The embryo calls where the pedigree leaves open which of the embryos' parents the disease came from
(REQ-PGT-005, TF-06 H5): an affected child or cousin recorded with one parent, whose other one may be
the embryos' other parent or of that one's family, and embryos whose parents are related, so that one
disease haplotype may have come down to both. First what the pedigree tells of each member
(``haplotype_pedigree.member_places``), then from the phased genotypes to the calls, with only the
stores stubbed (``_pgt_haplotype_pipeline``).

Each member is written by the homologs they hold: the father's F0 and F1, the mother's M0 and M1. The
embryo ``E_01`` has F0 and M1; under an X-linked model ``SON_1`` has M1 and ``DAUGHTER_1`` F0 and M1.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

import pytest

from backend.app.schemas.pgt import PgtIndicationOut
from backend.app.services.haplotype_pedigree import build_pedigree, marks_related, member_places
from backend.tests._pgt_haplotype_pipeline import analysed_indication, pgt_context, phased_genotypes, stored_blocks

MB = 1_000_000
AT_RISK, CARRIER, UNAFFECTED, WITHHELD = "affected_or_at_risk", "carrier", "unaffected_non_carrier", "uninformative"
MEN = {
    "FATHER", "PARTNER", "GRANDFATHER", "PATERNAL_GRANDFATHER", "MATERNAL_GRANDFATHER", "UNCLE", "BROTHER", "SON", "NEPHEW",
}
ROLES = {
    **dict.fromkeys(["FATHER", "FATHER_2", "PARTNER", "GRANDFATHER", "PATERNAL_GRANDFATHER", "MATERNAL_GRANDFATHER"], "father"),
    **dict.fromkeys(["MOTHER", "MOTHER_2", "GRANDMOTHER", "PATERNAL_GRANDMOTHER", "MATERNAL_GRANDMOTHER"], "mother"),
    "CHILD": "proband",
}
Parents = Mapping[str, tuple[str | None, str | None]]
COUPLE = ("FATHER", "MOTHER")


def _links(parents: Parents) -> list[dict[str, Any]]:
    """The links of each child to its recorded father and mother."""
    return [
        {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": child, "role_a": role}
        for child, both in parents.items()
        for parent, role in zip(both, ("father", "mother"))
        if parent
    ]


def _relative(name: str, other: str) -> dict[str, Any]:
    return {"relationship_type": "relative", "sample_id_a": name, "sample_id_b": other}


def _couple(context: str, partners: tuple[str, str] = ("FATHER", "MOTHER")) -> dict[str, Any]:
    man, woman = partners
    return {"relationship_type": "couple", "sample_id_a": man, "sample_id_b": woman, "metadata": {"context": context}}


def _same(one: str, other: str) -> dict[str, Any]:
    return {"relationship_type": "same_individual", "sample_id_a": one, "sample_id_b": other}


def _member(name: str) -> tuple[str, str]:
    """A member's role and sex."""
    embryo = name.startswith(("E_", "SON_", "DAUGHTER_"))
    return ROLES.get(name, "embryo" if embryo else "relative"), "male" if name in MEN or name.startswith("SON_") else "female"


def _places(parents: Parents, *links: dict[str, Any], unsexed: Collection[str] = ()) -> dict[str, Any]:
    recorded = [*_links(parents), *links]
    names = {str(link[end]) for link in recorded for end in ("sample_id_a", "sample_id_b")}
    rows = [
        {"sample_id": name, "role": role, "sex": "und" if name in unsexed else sex}
        for name in sorted(names)
        for role, sex in [_member(name)]
    ]
    return dict(member_places(build_pedigree(rows, recorded)))


# --- What the pedigree tells of each member ---------------------------------------


@pytest.mark.parametrize(
    ("parents", "links", "expected"),
    [
        pytest.param(
            {"CHILD": COUPLE, "HALF": (None, "MOTHER"), "OTHER_HALF": ("FATHER", None)}, [],
            {"HALF": "paternal", "OTHER_HALF": "maternal"}, id="a child recorded with one of the couple",
        ),
        pytest.param({"HALF": ("PARTNER", "MOTHER")}, [], {}, id="a child whose other parent is another man"),
        pytest.param(
            {"HALF": (None, "MOTHER_2")},
            [_same("MOTHER_2", "MOTHER")], {"HALF": "paternal"}, id="a child of the mother's other sample",
        ),
        pytest.param(
            {"HALF": ("MOTHER_2", "MOTHER")},
            [_same("MOTHER_2", "MOTHER")], {"HALF": "paternal"},
            id="a child recorded under both samples of its mother, who are one parent",
        ),
        pytest.param(
            {"MOTHER": (None, "GRANDMOTHER"), "AUNT": (None, "GRANDMOTHER"), "COUSIN": (None, "AUNT")}, [],
            {"AUNT": "paternal", "COUSIN": "paternal"}, id="an aunt and a cousin recorded with one parent, and no ancestor",
        ),
        pytest.param(
            {"MOTHER": ("GRANDFATHER", "GRANDMOTHER"), "AUNT": ("GRANDFATHER", "GRANDMOTHER"), "COUSIN": ("UNCLE", "AUNT")}, [],
            {}, id="an aunt and a cousin with both parents recorded",
        ),
        pytest.param(
            {"MOTHER": (None, "GRANDMOTHER"), "FATHER": (None, "PATERNAL_GRANDMOTHER"),
             "BROTHER": (None, "PATERNAL_GRANDMOTHER"), "AUNT": ("GRANDFATHER", "GRANDMOTHER"), "COUSIN": ("BROTHER", "AUNT"),
             "GRANDCHILD": (None, "COUSIN")}, [],
            {"BROTHER": "maternal", "GRANDCHILD": "maternal+paternal"},
            id="a child of both lines, open to neither, and its own child recorded with it alone, open to both",
        ),
        pytest.param(
            {"FATHER": ("PATERNAL_GRANDFATHER", "PATERNAL_GRANDMOTHER"), "BROTHER": ("PATERNAL_GRANDFATHER", None),
             "NEPHEW": ("BROTHER", None)}, [],
            {"BROTHER": "maternal", "NEPHEW": "maternal"}, id="a brother and a nephew recorded with their father alone",
        ),
        # An ancestor of both parents says of nobody which line they are of.
        pytest.param(
            {"FATHER": (None, "PATERNAL_GRANDMOTHER"), "MOTHER": (None, "MATERNAL_GRANDMOTHER"),
             "PATERNAL_GRANDMOTHER": (None, "GRANDMOTHER"), "MATERNAL_GRANDMOTHER": (None, "GRANDMOTHER"),
             "AUNT": ("MATERNAL_GRANDFATHER", "MATERNAL_GRANDMOTHER"), "COUSIN": (None, "AUNT"), "HALF": (None, "MOTHER")}, [],
            {"COUSIN": "paternal", "HALF": "paternal"}, id="relatives of one of two related parents",
        ),
        pytest.param(
            {"FATHER": (None, "GRANDMOTHER"), "MOTHER": (None, "MATERNAL_GRANDMOTHER"),
             "MATERNAL_GRANDMOTHER": (None, "GRANDMOTHER"), "AUNT": ("GRANDFATHER", "GRANDMOTHER"), "COUSIN": (None, "AUNT")}, [],
            {"COUSIN": "maternal+paternal"}, id="a grandchild of the ancestor the two parents share",
        ),
        # A brother or sister whose own parents are not recorded is linked by an unknown degree.
        pytest.param(
            {"COUSIN": (None, "AUNT")}, [_relative("MOTHER", "AUNT")], {"COUSIN": "paternal"},
            id="a cousin recorded with one parent, a relative of the mother's",
        ),
        pytest.param(
            {"COUSIN": ("UNCLE", "AUNT")}, [_relative("MOTHER", "AUNT")], {}, id="a cousin recorded with both",
        ),
        pytest.param(
            {"HALF": ("PARTNER", "MOTHER")}, [_relative("FATHER", "PARTNER")], {"HALF": "paternal"},
            id="a child whose other parent is a relative of the father's",
        ),
        pytest.param(
            {"HALF": ("PARTNER", "MOTHER"), "FATHER": (None, "PATERNAL_GRANDMOTHER"), "BROTHER": ("UNCLE", "PATERNAL_GRANDMOTHER")},
            [_relative("BROTHER", "PARTNER")], {"HALF": "paternal"}, id="or a relative of his brother's",
        ),
        pytest.param({}, [_relative("MOTHER", "AUNT"), _relative("FATHER", "UNCLE")], {}, id="relatives of one of the couple"),
    ],
)
def test_whose_other_parent_may_be_of_the_other_line(parents, links, expected) -> None:
    places = _places({"E_00": COUPLE, **parents}, *links)
    assert {name: "+".join(place["open_sides"]) for name, place in places.items() if place["open_sides"]} == expected


def test_the_partner_of_the_embryos_one_known_parent_may_be_their_other_one() -> None:
    known = {"E_00": (None, "MOTHER"), "CHILD": ("PARTNER", "MOTHER"), "HALF": (None, "MOTHER")}
    # A child of that partner's with another woman is no relative of the mother's.
    places = _places({**known, "OTHER": ("PARTNER", None)})
    assert {name: "+".join(place["open_sides"]) for name, place in places.items() if place["open_sides"]} == {
        "E_00": "paternal", "CHILD": "paternal", "HALF": "paternal",
    }


@pytest.mark.parametrize(
    ("parents", "links", "expected"),
    [
        pytest.param({}, [], None, id="nothing recorded"),
        pytest.param(
            {"FATHER": (None, "PATERNAL_GRANDMOTHER"), "MOTHER": (None, "MATERNAL_GRANDMOTHER"),
             "PATERNAL_GRANDMOTHER": (None, "GRANDMOTHER"), "MATERNAL_GRANDMOTHER": (None, "GRANDMOTHER")}, [],
            "any", id="cousins through two sisters",
        ),
        # His X is his mother's, so none came to him from his father.
        pytest.param(
            {"FATHER": ("PATERNAL_GRANDFATHER", None), "MOTHER": (None, "MATERNAL_GRANDMOTHER"),
             "PATERNAL_GRANDFATHER": (None, "GRANDMOTHER"), "MATERNAL_GRANDMOTHER": (None, "GRANDMOTHER")}, [],
            "autosomes", id="cousins through his father",
        ),
        # Her father has an X of the grandmother, and she has his.
        pytest.param(
            {"FATHER": (None, "PATERNAL_GRANDMOTHER"), "MOTHER": ("MATERNAL_GRANDFATHER", None),
             "PATERNAL_GRANDMOTHER": (None, "GRANDMOTHER"), "MATERNAL_GRANDFATHER": (None, "GRANDMOTHER")}, [],
            "any", id="cousins through her father",
        ),
        pytest.param({}, [_relative("FATHER", "MOTHER")], "any", id="a link of unknown degree between the two"),
        pytest.param(
            {"FATHER": ("PATERNAL_GRANDFATHER", None)}, [_relative("PATERNAL_GRANDFATHER", "MOTHER")],
            "autosomes", id="a link of unknown degree to his father",
        ),
        pytest.param(
            {"FATHER": (None, "PATERNAL_GRANDMOTHER"), "BROTHER": (None, "PATERNAL_GRANDMOTHER")},
            [_relative("MOTHER", "BROTHER")], "any", id="a link of unknown degree between his brother and her",
        ),
        pytest.param(
            {"FATHER": (None, "PATERNAL_GRANDMOTHER"), "BROTHER": (None, "PATERNAL_GRANDMOTHER"), "COUSIN": ("BROTHER", None)},
            [_relative("MOTHER", "COUSIN")], "any", id="a link of unknown degree between his brother's child and her",
        ),
        pytest.param({}, [_couple("consanguineous")], "any", id="a couple marked as consanguineous"),
        pytest.param({}, [_couple("reproductive")], None, id="a couple marked as nothing of the kind"),
        pytest.param(
            {"FATHER": ("PATERNAL_GRANDFATHER", "PATERNAL_GRANDMOTHER")},
            [_couple("consanguineous", ("PATERNAL_GRANDFATHER", "PATERNAL_GRANDMOTHER"))], None,
            id="his parents marked as consanguineous",
        ),
        # Recorded with their father alone, the two may have their mother in common, and an X of hers.
        pytest.param(
            {"FATHER": ("GRANDFATHER", None), "MOTHER": ("MATERNAL_GRANDFATHER", None),
             "MATERNAL_GRANDFATHER": ("GRANDFATHER", None)}, [],
            "any", id="an uncle and a niece, her father his brother",
        ),
        pytest.param(
            {"FATHER": ("GRANDFATHER", "PATERNAL_GRANDMOTHER"), "MOTHER": ("MATERNAL_GRANDFATHER", None),
             "MATERNAL_GRANDFATHER": ("GRANDFATHER", "GRANDMOTHER")}, [],
            "autosomes", id="an uncle and a niece, her father his half-brother",
        ),
        # A child of his brother and her sister is a relative of both, and does not relate the two.
        pytest.param(
            {"FATHER": (None, "PATERNAL_GRANDMOTHER"), "BROTHER": (None, "PATERNAL_GRANDMOTHER"),
             "MOTHER": (None, "MATERNAL_GRANDMOTHER"), "AUNT": (None, "MATERNAL_GRANDMOTHER"), "COUSIN": ("BROTHER", "AUNT")},
            [_relative("KIN", "FATHER"), _relative("KIN", "MOTHER"), _relative("COUSIN", "FATHER"), _relative("COUSIN", "MOTHER")],
            None, id="relatives of both",
        ),
    ],
)
def test_whether_the_embryos_parents_are_related_and_through_which_chromosomes(parents, links, expected) -> None:
    places = _places({"E_00": COUPLE, **parents}, *links)
    assert {name: place["parents_related"] for name, place in places.items() if place["parents_related"]} == (
        dict.fromkeys(COUPLE, expected) if expected else {}
    )


@pytest.mark.parametrize(
    ("links", "unsexed"),
    [([], ["PATERNAL_GRANDFATHER"]), ([], ["FATHER"]), ([_same("FATHER", "FATHER_2")], ["FATHER_2"])],
)
def test_a_father_has_no_x_of_his_father_where_a_sex_is_not_recorded(links, unsexed) -> None:
    places = _places(
        {"E_00": COUPLE, "FATHER": ("PATERNAL_GRANDFATHER", None), "MOTHER": (None, "MATERNAL_GRANDMOTHER"),
         "PATERNAL_GRANDFATHER": (None, "GRANDMOTHER"), "MATERNAL_GRANDMOTHER": (None, "GRANDMOTHER")},
        *links, unsexed=unsexed,
    )
    assert places["FATHER"]["parents_related"] == "autosomes"


def test_the_contexts_that_mark_a_couple_as_related() -> None:
    # The drawn pedigree reads the same cases (coupleContext.test.ts).
    fixtures = Path(__file__).parents[2] / "frontend/src/lib/__tests__/fixtures"
    cases = json.loads((fixtures / "coupleContextCases.json").read_text(encoding="utf-8"))
    assert [context for context in cases["related"] if not marks_related(context)] == []
    assert [context for context in cases["not_related"] if marks_related(context)] == []


def test_each_member_names_every_sample_of_its_recorded_parents() -> None:
    places = _places(
        {"E_00": COUPLE, "HALF": (None, "MOTHER_2"), "MOTHER": ("GRANDFATHER", None)}, _same("MOTHER_2", "MOTHER")
    )
    assert {name: place["parents"] for name, place in places.items() if place["parents"]} == {
        "E_00": ["FATHER", "MOTHER", "MOTHER_2"], "HALF": ["MOTHER", "MOTHER_2"],
        "MOTHER": ["GRANDFATHER"], "MOTHER_2": ["GRANDFATHER"],
    }


def test_embryos_with_one_known_parent_have_no_related_parents() -> None:
    places = _places({"E_00": (None, "MOTHER"), "CHILD": ("PARTNER", "MOTHER")}, _relative("PARTNER", "MOTHER"))
    assert {place["parents_related"] for place in places.values()} == {None}


# --- From the genotypes to the calls ----------------------------------------------

AUTOSOMAL = {f"E_{f}{m}": (f"F{f}", f"M{m}") for f in "01" for m in "01"}
X_LINKED = {"DAUGHTER_0": ("F0", "M0"), "DAUGHTER_1": ("F0", "M1"), "SON_0": ("M0",), "SON_1": ("M1",)}


def _indication(
    monkeypatch: pytest.MonkeyPatch,
    model: str,
    homologs: Mapping[str, tuple[str, ...]],
    parents: Parents,
    *,
    affected: Collection[str],
    statuses: Mapping[str, Mapping[str, str]] | None = None,
    links: Collection[dict[str, Any]] = (),
) -> PgtIndicationOut:
    """The couple, or the one of them ``homologs`` holds, with every embryo they can have; ``homologs``
    of the relatives, ``parents`` of each, and what else is recorded of a member (``statuses``)."""
    x_linked = model.startswith("XL")
    embryos = X_LINKED if x_linked else AUTOSOMAL
    couple = tuple(name if name in homologs else None for name in COUPLE)
    held = {**homologs, **embryos}
    unread = {str(link[end]) for link in links for end in ("sample_id_a", "sample_id_b")} | {
        name for both in parents.values() for name in both if name
    }
    context = pgt_context(
        {name: _member(name) for name in [*held, *sorted(unread - held.keys())]},
        [*_links({**dict.fromkeys(embryos, couple), **parents}), *links],
        affected=affected,
    )
    for row in context.sample_rows:
        row.update((statuses or {}).get(row["sample_id"], {}))
    genotypes = phased_genotypes(held, start=9 * MB, end=21 * MB, step=4_000)
    chrom, size = ("X", 156_040_895) if x_linked else ("1", 248_956_422)
    return analysed_indication(
        monkeypatch, context, genotypes, stored_blocks(context, genotypes, chrom=chrom, chrom_size=size), model=model,
        roi={
            "roi_query": "GENE", "roi_label": "GENE", "roi_source": "gene",
            "roi_chr": chrom, "roi_start": 15 * MB, "roi_end": 15 * MB + 100_000,
        },
    )


def _calls(indication: PgtIndicationOut) -> list[str | None]:
    return [embryo.call for embryo in indication.embryos]


def _undecided(indication: PgtIndicationOut) -> set[tuple[str, ...]]:
    return {tuple(embryo.undecided_sides) for embryo in indication.embryos}


BOTH = {"FATHER": ("F0", "F1"), "MOTHER": ("M0", "M1")}
NOT_CARRIER = {"clinical_status": "unaffected", "carrier_status": "not_carrier"}


@pytest.mark.parametrize(
    ("other_parent", "statuses", "resolved"),
    [
        # The two share F0 as well: the second child may be the father's too.
        (None, {}, False),
        (None, {"FATHER": {"clinical_status": "unaffected"}}, False),
        # What tells: her father, or whose the disease is.
        ("PARTNER", {}, True),
        (None, {"FATHER": NOT_CARRIER}, True),
        (None, {"MOTHER": {"carrier_status": "carrier", "carrier_type": "obligate"}}, True),
    ],
)
def test_two_affected_children_one_recorded_with_the_mother_alone(monkeypatch, other_parent, statuses, resolved) -> None:
    indication = _indication(
        monkeypatch, "AD", {**BOTH, "CHILD": ("F0", "M0"), "HALF": ("P0", "M0")},
        {"CHILD": COUPLE, "HALF": (other_parent, "MOTHER")}, affected=["CHILD", "HALF"], statuses=statuses,
    )
    assert _calls(indication) == ([AT_RISK, UNAFFECTED, AT_RISK, UNAFFECTED] if resolved else [WITHHELD] * 4)
    assert _undecided(indication) == ({()} if resolved else {("paternal",)})
    assert indication.disease_haplotype_resolved is resolved
    half = next(member for member in indication.members if member.sample == "HALF")
    assert half.open_sides == ([] if other_parent else ["paternal"])


def test_the_disease_of_a_child_recorded_with_one_parent_may_be_the_other_s(monkeypatch) -> None:
    # The two are the couple's, and their disease is F0: the record alone read M0 as theirs.
    family = {**BOTH, "CHILD": ("F0", "M0"), "SISTER": ("F0", "M0")}
    indication = _indication(
        monkeypatch, "AD", family, {"CHILD": COUPLE, "SISTER": (None, "MOTHER")}, affected=["CHILD", "SISTER"]
    )
    assert _calls(indication) == [WITHHELD] * 4
    # Recorded as his too, she shares both homologs with her brother or sister: nothing singles one out.
    recorded = _indication(monkeypatch, "AD", family, {"CHILD": COUPLE, "SISTER": COUPLE}, affected=["CHILD", "SISTER"])
    assert (_calls(recorded), _undecided(recorded)) == ([WITHHELD] * 4, {()})


@pytest.mark.parametrize(
    ("uncle", "expected"),
    [(None, [WITHHELD] * 4), ("UNCLE", [AT_RISK, UNAFFECTED, AT_RISK, UNAFFECTED])],
)
def test_an_affected_cousin_recorded_with_one_parent(monkeypatch, uncle, expected) -> None:
    indication = _indication(
        monkeypatch, "AD",
        {**BOTH, "GRANDMOTHER": ("M0", "N0"), "AUNT": ("Q0", "M0"), "COUSIN": ("P0", "M0"), "CHILD": ("F0", "M0")},
        {"MOTHER": (None, "GRANDMOTHER"), "AUNT": ("GRANDFATHER", "GRANDMOTHER"), "COUSIN": (uncle, "AUNT"), "CHILD": COUPLE},
        affected=["CHILD", "COUSIN"],
    )
    assert _calls(indication) == expected


def test_an_affected_child_recorded_with_one_of_two_related_parents(monkeypatch) -> None:
    # Cousins through his father, whose X he does not have: the two children may share F0 all the same.
    indication = _indication(
        monkeypatch, "XLD", {"FATHER": ("F0",), "MOTHER": ("M0", "M1"), "CHILD": ("F0", "M0"), "HALF": ("P0", "M0")},
        {"CHILD": COUPLE, "HALF": (None, "MOTHER"), "FATHER": ("PATERNAL_GRANDFATHER", None),
         "PATERNAL_GRANDFATHER": (None, "GRANDMOTHER"), "MOTHER": (None, "GRANDMOTHER")},
        affected=["CHILD", "HALF"],
    )
    assert (_calls(indication), _undecided(indication)) == ([WITHHELD] * 4, {("paternal",)})


def test_an_affected_grandchild_of_the_ancestor_two_related_parents_share(monkeypatch) -> None:
    # She shares M0 through that ancestor, and may have F0, or M1, from the father she is not recorded with.
    indication = _indication(
        monkeypatch, "XLD",
        {"FATHER": ("F0",), "MOTHER": ("M0", "M1"), "CHILD": ("F0", "M0"), "GRANDMOTHER": ("M0", "N0"),
         "MATERNAL_GRANDMOTHER": ("M0", "Q0"), "AUNT": ("R0", "M0"), "COUSIN": ("F0", "M0")},
        {"CHILD": COUPLE, "FATHER": ("PATERNAL_GRANDFATHER", None), "PATERNAL_GRANDFATHER": (None, "GRANDMOTHER"),
         "MOTHER": (None, "MATERNAL_GRANDMOTHER"), "MATERNAL_GRANDMOTHER": (None, "GRANDMOTHER"),
         "AUNT": ("GRANDFATHER", "GRANDMOTHER"), "COUSIN": (None, "AUNT")},
        affected=["CHILD", "COUSIN"],
    )
    assert (_calls(indication), _undecided(indication)) == ([WITHHELD] * 4, {("paternal", "maternal")})


def test_a_son_recorded_with_the_mother_alone_has_her_x(monkeypatch) -> None:
    # Whoever his father is, his one X is hers: the disease the two share is on it.
    indication = _indication(
        monkeypatch, "XLD", {"FATHER": ("F0",), "MOTHER": ("M0", "M1"), "CHILD": ("F0", "M1"), "SON": ("M1",)},
        {"CHILD": COUPLE, "SON": (None, "MOTHER")}, affected=["CHILD", "SON"],
    )
    assert _calls(indication) == [UNAFFECTED, AT_RISK, UNAFFECTED, AT_RISK]
    assert next(member for member in indication.members if member.sample == "SON").open_sides == ["paternal"]


@pytest.mark.parametrize("partner", [None, "PARTNER"])
@pytest.mark.parametrize("mother", [None, "affected"])
def test_the_mother_s_two_affected_children_where_the_embryos_father_is_not_recorded(monkeypatch, partner, mother) -> None:
    # He may be the children's father, with a disease haplotype of his the embryos have.
    indication = _indication(
        monkeypatch, "AD", {"MOTHER": ("M0", "M1"), "CHILD": ("F0", "M0"), "HALF": ("F0", "M0")},
        {"CHILD": (partner, "MOTHER"), "HALF": (partner, "MOTHER")},
        affected=["CHILD", "HALF", *(["MOTHER"] if mother else [])],
    )
    assert _calls(indication) == ([AT_RISK, UNAFFECTED, AT_RISK, UNAFFECTED] if mother else [WITHHELD] * 4)
    assert _undecided(indication) == ({()} if mother else {("paternal",)})


@pytest.mark.parametrize(
    ("mother", "expected"),
    [({}, [WITHHELD] * 4), ({"clinical_status": "affected"}, [AT_RISK, UNAFFECTED, AT_RISK, UNAFFECTED])],
)
def test_no_disease_haplotype_where_no_block_names_the_father_s_homologs(monkeypatch, mother, expected) -> None:
    # The embryos name two fathers, so the blocks read none. Her two affected children share F0 as well.
    indication = _indication(
        monkeypatch, "AD", {**BOTH, "CHILD": ("F0", "M0"), "SISTER": ("F0", "M0")},
        {"CHILD": COUPLE, "SISTER": COUPLE, "E_11": ("PARTNER", "MOTHER")},
        affected=["CHILD", "SISTER"], statuses={"MOTHER": mother},
    )
    assert _calls(indication) == expected
    assert _undecided(indication) == ({("paternal",)} if WITHHELD in expected else {()})


def test_brothers_recorded_with_their_father_alone_may_have_one_x(monkeypatch) -> None:
    # Theirs is their mother's, who is not recorded, and their affected daughters share it: F0, not M0.
    indication = _indication(
        monkeypatch, "XLD",
        {"FATHER": ("F0",), "MOTHER": ("M0", "M1"), "CHILD": ("F0", "M0"), "BROTHER": ("F0",), "AUNT": ("Q0", "M0"),
         "COUSIN": ("F0", "M0"), "MATERNAL_GRANDMOTHER": ("M0", "N0")},
        {"CHILD": COUPLE, "FATHER": ("PATERNAL_GRANDFATHER", None), "BROTHER": ("PATERNAL_GRANDFATHER", None),
         "MOTHER": (None, "MATERNAL_GRANDMOTHER"), "AUNT": (None, "MATERNAL_GRANDMOTHER"), "COUSIN": ("BROTHER", "AUNT")},
        affected=["CHILD", "COUSIN"],
    )
    assert _calls(indication) == [WITHHELD] * 4


COUSINS = {
    "FATHER": (None, "PATERNAL_GRANDMOTHER"), "MOTHER": (None, "MATERNAL_GRANDMOTHER"),
    "PATERNAL_GRANDMOTHER": (None, "GRANDMOTHER"), "MATERNAL_GRANDMOTHER": (None, "GRANDMOTHER"),
}


@pytest.mark.parametrize(
    ("mother", "expected", "undecided"),
    [
        ({}, [AT_RISK, AT_RISK, WITHHELD, WITHHELD], {(), ("maternal",)}),
        ({"clinical_status": "unaffected"}, [AT_RISK, AT_RISK, WITHHELD, WITHHELD], {(), ("maternal",)}),
        (NOT_CARRIER, [AT_RISK, AT_RISK, UNAFFECTED, UNAFFECTED], {()}),
    ],
)
@pytest.mark.parametrize("related", [COUSINS, "consanguineous"])
def test_a_dominant_disorder_of_related_parents(monkeypatch, related, mother, expected, undecided) -> None:
    pedigree: dict[str, Any] = (
        {"parents": {"CHILD": COUPLE, **related}} if isinstance(related, dict)
        else {"parents": {"CHILD": COUPLE}, "links": [_couple(related)]}
    )
    indication = _indication(
        monkeypatch, "AD", {**BOTH, "CHILD": ("F0", "M0")}, affected=["FATHER", "CHILD"],
        statuses={"MOTHER": mother}, **pedigree,
    )
    assert _calls(indication) == expected
    assert _undecided(indication) == undecided
    assert {member.parents_related for member in indication.members if member.parent_side} == {"any"}


@pytest.mark.parametrize(
    ("parents", "father", "expected"),
    [
        # Nothing says he does not have the X she has the disease on; a son has none of his.
        (COUSINS, {}, [WITHHELD, WITHHELD, UNAFFECTED, AT_RISK]),
        (COUSINS, {"clinical_status": "unaffected"}, [UNAFFECTED, CARRIER, UNAFFECTED, AT_RISK]),
        ({}, {}, [UNAFFECTED, CARRIER, UNAFFECTED, AT_RISK]),
        # Related through his father, whose X he does not have.
        ({**COUSINS, "FATHER": ("PATERNAL_GRANDFATHER", None), "PATERNAL_GRANDFATHER": (None, "GRANDMOTHER")}, {},
         [UNAFFECTED, CARRIER, UNAFFECTED, AT_RISK]),
    ],
)
def test_an_x_linked_recessive_disorder_of_related_parents(monkeypatch, parents, father, expected) -> None:
    indication = _indication(
        monkeypatch, "XLR", {"FATHER": ("F0",), "MOTHER": ("M0", "M1"), "SON": ("M1",)},
        {"SON": COUPLE, **parents}, affected=["SON"], statuses={"FATHER": father},
    )
    assert _calls(indication) == expected
