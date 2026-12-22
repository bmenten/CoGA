"""An X-linked recessive disorder's embryo calls where the embryos have an egg or sperm donor
(REQ-PGT-005, TF-06 H5): a donor is no member, so the indication states that she is not a carrier or
that he is unaffected, and what nobody recorded of a parent is never read as clear. From the phased
genotypes to the calls, with only the stores stubbed (``_pgt_haplotype_pipeline``).

Each member is written by the homologs they hold on chrX: the father's F0, the mother's M0 and M1,
another man's G0 and the donors' D0 and D1.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

import pytest

from backend.app.schemas.pgt import PgtIndicationOut
from backend.tests._pgt_haplotype_pipeline import analysed_indication, pgt_context, phased_genotypes, stored_blocks

MB = 1_000_000
AT_RISK, CARRIER, UNAFFECTED, WITHHELD = "affected_or_at_risk", "carrier", "unaffected_non_carrier", "uninformative"

ROLES = {
    "FATHER": ("father", "male"), "MOTHER": ("mother", "female"), "MAN": ("father", "male"),
    "SON": ("proband", "male"), "DAUGHTER": ("sibling", "female"),
}
MOTHERS, FATHERS = {"MOTHER": "mother"}, {"FATHER": "father"}
# The mother's embryos by a sperm donor, one of each sex with each of her homologs.
OF_THE_MOTHER = {
    "EMB_SON_M0": ("M0",), "EMB_SON_M1": ("M1",), "EMB_DAUGHTER_M0": ("D0", "M0"), "EMB_DAUGHTER_M1": ("D0", "M1"),
}
# The father's embryos by an egg donor.
OF_THE_FATHER = {"EMB_SON": ("D0",), "EMB_DAUGHTER": ("F0", "D0"), "EMB_DAUGHTER_2": ("F0", "D1")}


def _indication(
    monkeypatch: pytest.MonkeyPatch,
    homologs: Mapping[str, tuple[str, ...]],
    parents: Mapping[str, Mapping[str, str]],
    *,
    affected: Collection[str],
    clear_donor: str | None,
    carrier_status: Mapping[str, str] | None = None,
    unread: Collection[str] = (),
    roi: tuple[int, int] = (15 * MB, 15 * MB + 100_000),
    written_twice: bool = False,
) -> PgtIndicationOut:
    """The members who hold ``homologs`` with their recorded ``parents`` (each parent's role), and
    those ``unread``, who are not in the phased file. A man's one allele is written once, or twice."""
    context = pgt_context(
        {name: ROLES.get(name, ("embryo", "male" if "SON" in name else "female")) for name in [*homologs, *unread]},
        [
            {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": child, "role_a": role}
            for child, named in parents.items()
            for parent, role in named.items()
        ],
        affected=affected,
        carrier_status=carrier_status,
    )
    genotypes = phased_genotypes(homologs, start=roi[0] - 11 * MB, end=roi[1] + 14 * MB, step=4_000)
    genotypes = [(pos, names, calls) for pos, names, calls in genotypes if pos < 155_700_000]
    if written_twice:
        genotypes = [
            (pos, names, [call if "|" in call else f"{call}|{call}" for call in calls]) for pos, names, calls in genotypes
        ]
    return analysed_indication(
        monkeypatch,
        context,
        genotypes,
        stored_blocks(context, genotypes, chrom="X", chrom_size=156_040_895),
        model="XLR",
        roi={
            "roi_query": "GENE", "roi_label": "GENE", "roi_source": "gene",
            "roi_chr": "X", "roi_start": roi[0], "roi_end": roi[1],
        },
        clear_donor=clear_donor,
    )


def _calls(indication: PgtIndicationOut) -> dict[str, str | None]:
    return {embryo.sample: embryo.call for embryo in indication.embryos}


@pytest.mark.parametrize(
    ("clear_donor", "expected"),
    [
        # Nobody recorded whether the donor is a carrier: each embryo has an X of hers.
        (None, [WITHHELD, WITHHELD, WITHHELD]),
        # He gives his X to each daughter and to no son.
        ("egg", [UNAFFECTED, CARRIER, CARRIER]),
        # No embryo has a sperm donor: the statement is about nobody.
        ("sperm", [WITHHELD, WITHHELD, WITHHELD]),
    ],
)
def test_an_affected_father_s_embryos_by_an_egg_donor_are_called_once_she_is_stated_no_carrier(
    monkeypatch, clear_donor: str | None, expected: list[str]
) -> None:
    indication = _indication(
        monkeypatch, {"FATHER": ("F0",), **OF_THE_FATHER}, dict.fromkeys(OF_THE_FATHER, FATHERS),
        affected=["FATHER"], clear_donor=clear_donor,
    )
    assert _calls(indication) == dict(zip(OF_THE_FATHER, expected, strict=True))
    # The donor is no member, and a statement of a parent who is recorded is not read.
    assert {member.sample for member in indication.members} == {"FATHER", *OF_THE_FATHER}
    assert indication.clear_donor == (clear_donor if clear_donor == "egg" else None)


@pytest.mark.parametrize(
    ("others", "options"),
    [
        # The mother of the couple, who is not the embryos' mother: no parent's lanes name her homologs.
        pytest.param({"MOTHER": ("M0", "M1")}, {}, id="the intended mother in the file"),
        # His own block is then stored, with lanes that name no parent.
        pytest.param({}, {"written_twice": True}, id="a man's one allele written twice"),
        # The X between the PARs ends at 155,701,382.
        pytest.param({}, {"roi": (154_835_792, 155_026_868)}, id="a region within 1 Mb of PAR2"),
    ],
)
def test_an_egg_donor_s_son_is_called_whatever_the_blocks_at_the_region_are(monkeypatch, others, options) -> None:
    indication = _indication(
        monkeypatch, {"FATHER": ("F0",), **others, **OF_THE_FATHER}, dict.fromkeys(OF_THE_FATHER, FATHERS),
        affected=["FATHER"], clear_donor="egg", **options,
    )
    assert _calls(indication) == dict(zip(OF_THE_FATHER, [UNAFFECTED, CARRIER, CARRIER], strict=True))


def test_a_son_of_an_egg_donor_who_was_not_read_is_not_called(monkeypatch) -> None:
    # No son has a block on her X: only his blocks elsewhere tell one who was read from one who was not.
    homologs = {"FATHER": ("F0",), "EMB_SON": ("D0",), "EMB_DAUGHTER": ("F0", "D1")}
    indication = _indication(
        monkeypatch, homologs, dict.fromkeys(["EMB_SON", "EMB_DAUGHTER", "EMB_SON_UNREAD"], FATHERS),
        affected=["FATHER"], clear_donor="egg", unread=["EMB_SON_UNREAD"],
    )
    assert _calls(indication) == {"EMB_SON": UNAFFECTED, "EMB_DAUGHTER": CARRIER, "EMB_SON_UNREAD": WITHHELD}
    unread = next(embryo for embryo in indication.embryos if embryo.sample == "EMB_SON_UNREAD")
    assert unread.roi_not_covered


@pytest.mark.parametrize(
    ("clear_donor", "daughters"), [(None, [WITHHELD, WITHHELD]), ("egg", [WITHHELD, WITHHELD]), ("sperm", [UNAFFECTED, CARRIER])]
)
@pytest.mark.parametrize("fathers", [{}, {"MAN": "father"}], ids=["a father who is not recorded", "a man who is recorded"])
def test_a_daughter_is_called_beside_an_affected_one_once_the_embryos_father_is_known_to_be_unaffected(
    monkeypatch, fathers: dict[str, str], clear_donor: str | None, daughters: list[str]
) -> None:
    # The mother's affected daughter may have the X of the embryos' father: whoever hers is recorded
    # to be, he may be theirs too. The affected son tells the mother's homolog, and her sons are called.
    indication = _indication(
        monkeypatch,
        {"MOTHER": ("M0", "M1"), "MAN": ("G0",), "SON": ("M1",), "DAUGHTER": ("G0", "M1"), **OF_THE_MOTHER},
        {**dict.fromkeys([*OF_THE_MOTHER, "SON"], MOTHERS), "DAUGHTER": {**MOTHERS, **fathers}},
        affected=["SON", "DAUGHTER"], carrier_status={"MOTHER": "carrier"}, clear_donor=clear_donor,
    )
    assert _calls(indication) == dict(zip(OF_THE_MOTHER, [UNAFFECTED, AT_RISK, *daughters], strict=True))
    withheld = [embryo.undecided_sides for embryo in indication.embryos if embryo.call == WITHHELD]
    assert withheld == [["paternal"]] * daughters.count(WITHHELD)


@pytest.mark.parametrize("fathers", [{}, {"SON": {"MAN": "father"}}], ids=["linked to no child", "the son's father"])
def test_a_daughter_is_not_called_while_an_affected_man_may_be_the_embryos_father(
    monkeypatch, fathers: dict[str, dict[str, str]]
) -> None:
    calls = {
        (man, clear_donor): _calls(
            _indication(
                monkeypatch,
                {"MOTHER": ("M0", "M1"), "MAN": ("G0",), "SON": ("M1",), **OF_THE_MOTHER},
                {**dict.fromkeys(OF_THE_MOTHER, MOTHERS), "SON": {**MOTHERS, **fathers.get("SON", {})}},
                affected=["SON", *(["MAN"] if man == "affected" else [])], carrier_status={"MOTHER": "carrier"},
                clear_donor=clear_donor,
            )
        )
        for man in ("affected", "unknown")
        for clear_donor in (None, "sperm")
    }
    withheld = calls.pop(("affected", None))
    assert withheld == dict(zip(OF_THE_MOTHER, [UNAFFECTED, AT_RISK, WITHHELD, WITHHELD], strict=True))
    # A donor who is stated to be unaffected is another man, and of a man without a status nothing says
    # that he may be affected.
    for called in calls.values():
        assert called == dict(zip(OF_THE_MOTHER, [UNAFFECTED, AT_RISK, UNAFFECTED, CARRIER], strict=True))


@pytest.mark.parametrize(
    ("affected_children", "expected", "undecided"),
    [
        # Which of her X's an affected daughter has the disease on is not told, and an embryo with her
        # mother's X may have the same other one too: the X of a donor is not read.
        ({"DAUGHTER": ("D0", "M1")}, [WITHHELD, AT_RISK, WITHHELD, WITHHELD], {"EMB_SON_M0": ["maternal"], "EMB_DAUGHTER_M1": ["paternal"]}),
        # The affected son shows the mother's M1, and the daughter, who has nothing of the donor's, M0.
        ({"SON": ("M1",), "DAUGHTER": ("D0", "M0")}, [WITHHELD, AT_RISK, WITHHELD, CARRIER], {"EMB_SON_M0": ["maternal"], "EMB_DAUGHTER_M0": ["maternal"]}),
    ],
    ids=["an affected daughter alone", "an affected son and daughter with different homologs"],
)
def test_a_sperm_donor_stated_unaffected_leaves_open_what_an_affected_daughter_does_not_tell(
    monkeypatch, affected_children, expected: list[str], undecided: dict[str, list[str]]
) -> None:
    indication = _indication(
        monkeypatch, {"MOTHER": ("M0", "M1"), **affected_children, **OF_THE_MOTHER},
        dict.fromkeys([*OF_THE_MOTHER, *affected_children], MOTHERS),
        affected=affected_children, carrier_status={"MOTHER": "carrier"}, clear_donor="sperm",
    )
    assert _calls(indication) == dict(zip(OF_THE_MOTHER, expected, strict=True))
    sides = {embryo.sample: embryo.undecided_sides for embryo in indication.embryos}
    assert {name: sides[name] for name in undecided} == undecided


def test_an_egg_donor_s_embryo_beside_the_mother_s_own_is_not_called(monkeypatch) -> None:
    # The mother is recorded, so a donor is not read: her own embryos are called by her status, and an
    # embryo without her is no child of the couple.
    homologs = {"FATHER": ("F0",), "MOTHER": ("M0", "M1"), "EMB_SON_M0": ("M0",), "EMB_DAUGHTER_M1": ("F0", "M1"), **OF_THE_FATHER}
    parents = {
        **dict.fromkeys(["EMB_SON_M0", "EMB_DAUGHTER_M1"], {**FATHERS, **MOTHERS}), **dict.fromkeys(OF_THE_FATHER, FATHERS),
    }
    for clear_donor in (None, "egg"):
        indication = _indication(
            monkeypatch, homologs, parents, affected=["FATHER"], carrier_status={"MOTHER": "not_carrier"},
            clear_donor=clear_donor,
        )
        assert _calls(indication) == {
            "EMB_SON_M0": UNAFFECTED, "EMB_DAUGHTER_M1": CARRIER, **dict.fromkeys(OF_THE_FATHER, WITHHELD),
        }
        assert indication.clear_donor is None
