"""An X-linked recessive disorder's embryo calls where a relative may show that a homolog read as clear
carries the disease (REQ-PGT-005, TF-06 H5; the owner's decisions of 2026-12-23): a man or a carrier of
the father's family, and a woman with the disease who has the mother's other X, or who may have it; and
where a relative who is not a carrier shows that it does not. From the phased genotypes to the calls, with
only the stores stubbed (``_pgt_haplotype_pipeline``).

Each member is written by the X's they hold: the father's F0, the mother's M0 and M1. The affected SON
has M1, and each embryo, a son and a daughter, one of hers.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

import pytest

from backend.app.schemas.pgt import PgtIndicationOut
from backend.tests._pgt_haplotype_pipeline import analysed_indication, pgt_context, phased_genotypes, stored_blocks

MB = 1_000_000
ROI = (15 * MB, 15 * MB + 100_000)
PAR1 = (MB, MB + 100_000)
AT_RISK, CARRIER, UNAFFECTED, WITHHELD = "affected_or_at_risk", "carrier", "unaffected_non_carrier", "uninformative"
EVERY_EMBRYO_CALLED = [UNAFFECTED, AT_RISK, UNAFFECTED, CARRIER]

COUPLE = ("FATHER", "MOTHER")
X = {
    "FATHER": ("F0",), "MOTHER": ("M0", "M1"), "SON": ("M1",),
    "EMB_SON_M0": ("M0",), "EMB_SON_M1": ("M1",), "EMB_DAUGHTER_M0": ("F0", "M0"), "EMB_DAUGHTER_M1": ("F0", "M1"),
}
EMBRYOS = [name for name in X if name.startswith("EMB_")]
MEN = {
    "FATHER", "EX", "HUSBAND", "GRANDFATHER", "SON", "BROTHER", "HALF_BROTHER", "HIS_BROTHER", "EMB_SON_M0", "EMB_SON_M1",
}
ROLES = {
    "FATHER": "father", "EX": "father", "GRANDFATHER": "father", "MOTHER": "mother", "OTHER_WOMAN": "mother",
    "GRANDMOTHER": "mother", "SON": "proband", **dict.fromkeys(EMBRYOS, "embryo"),
}
# The father's family: his mother, who has F0 and F1.
HIS_MOTHER = {"FATHER": (None, "GRANDMOTHER"), "BROTHER": (None, "GRANDMOTHER"), "SISTER": (None, "GRANDMOTHER")}


def _indication(
    monkeypatch: pytest.MonkeyPatch,
    relatives: Mapping[str, tuple[str, ...]],
    parents: Mapping[str, tuple[str | None, str | None]],
    *,
    affected: Collection[str],
    unaffected: Collection[str] = (),
    carriers: Collection[str] = (),
    clear: Collection[str] = (),
    unread: Collection[str] = (),
    clear_donor: str | None = None,
    couple: Mapping[str, tuple[str, ...]] = X,
    same_person: Collection[tuple[str, str]] = (),
    near: Mapping[str, tuple[str, ...]] = {},
    no_markers: Collection[str] = (),
    unsexed: Collection[str] = (),
    linked_as_parent: Collection[str] = (),
    roi: tuple[int, int] = ROI,
) -> PgtIndicationOut:
    """The indication of the ``couple``, its son, its embryos and these ``relatives``, of whom the
    ``unread`` are not in the phased file. ``clear``: recorded as not a carrier; ``near``: the homologs a
    member's genotypes show up to 250 kb from the ``roi``, in place of its own; ``no_markers``: who has no
    genotype up to 1.05 Mb from it, though their blocks reach over it; ``unsexed``: whose sex is not recorded,
    and whose role is a relative's, as of a member added in the Members table; ``linked_as_parent``: whose
    links to their children say neither father nor mother."""
    homologs = {**couple, **relatives}
    children = {name: COUPLE for name in homologs if name == "SON" or name in EMBRYOS}
    recorded = {child: both for child, both in {**children, **parents}.items() if child in homologs}
    context = pgt_context(
        {name: (ROLES.get(name, "relative"), "male" if name in MEN else "female") for name in homologs},
        [
            {
                "relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": child,
                "role_a": "parent" if parent in linked_as_parent else role,
            }
            for child, both in recorded.items()
            for parent, role in zip(both, ("father", "mother"))
            if parent in homologs
        ]
        + [{"relationship_type": "same_individual", "sample_id_a": a, "sample_id_b": b} for a, b in same_person],
        affected=affected,
        carrier_status={**dict.fromkeys(carriers, "carrier"), **dict.fromkeys(clear, "not_carrier")},
    )
    for row in context.sample_rows:
        if row["sample_id"] in unaffected:
            row["clinical_status"] = "unaffected"
        if row["sample_id"] in unsexed:
            row.update(role="relative", sex="und")
    read = {name: held for name, held in homologs.items() if name not in unread}
    start, end = roi
    span = {"start": max(4_000, start - 6 * MB), "end": end + (6 * MB if roi == ROI else MB), "step": 4_000}
    # The same homologs are drawn, so that a site's alleles are the same in both.
    genotypes = [
        shown if start - 250_000 <= own[0] <= end + 250_000 else own
        for own, shown in zip(phased_genotypes(read, **span), phased_genotypes({**read, **near}, **span))
    ]
    genotypes = [
        (pos, names, [".|." if name in no_markers else gt for name, gt in zip(names, gts)])
        if start - 1.05 * MB <= pos <= end + 1.05 * MB
        else (pos, names, gts)
        for pos, names, gts in genotypes
    ]
    return analysed_indication(
        monkeypatch,
        context,
        genotypes,
        stored_blocks(context, genotypes, chrom="X", chrom_size=156_040_895),
        model="XLR",
        roi={
            "roi_query": "GENE", "roi_label": "GENE", "roi_source": "gene",
            "roi_chr": "X", "roi_start": start, "roi_end": end,
        },
        clear_donor=clear_donor,
    )


def _calls(indication: PgtIndicationOut) -> list[str | None]:
    called = {embryo.sample: embryo.call for embryo in indication.embryos}
    return [called[embryo] for embryo in EMBRYOS if embryo in called]


# --- The father's family, his own status not recorded ----------------------------------------


@pytest.mark.parametrize(
    ("relatives", "options", "daughters"),
    [
        pytest.param(
            {"BROTHER": ("F1",)}, {"affected": ["BROTHER"], "unread": ["BROTHER"]}, [WITHHELD, WITHHELD],
            id="an affected brother who was not read",
        ),
        pytest.param(
            {"BROTHER": ("F1",)}, {"affected": ["BROTHER"]}, [UNAFFECTED, CARRIER], id="an affected brother with another X"
        ),
        pytest.param(
            {"BROTHER": ("F0",)}, {"affected": ["BROTHER"]}, [CARRIER, AT_RISK], id="an affected brother with his X"
        ),
        pytest.param(
            {"BROTHER": ("F1",)}, {"affected": ["BROTHER"], "unread": ["BROTHER"], "unaffected": ["FATHER"]},
            [UNAFFECTED, CARRIER], id="an affected brother who was not read, the father unaffected",
        ),
        pytest.param(
            {"SISTER": ("P0", "F1")}, {"carriers": ["SISTER"], "unread": ["SISTER"]}, [WITHHELD, WITHHELD],
            id="a carrier sister who was not read",
        ),
        pytest.param({}, {"carriers": ["GRANDMOTHER"]}, [WITHHELD, WITHHELD], id="his mother, a carrier"),
    ],
)
def test_the_disease_in_the_father_s_family_holds_back_the_daughters_until_his_status_is_recorded(
    monkeypatch, relatives, options, daughters
) -> None:
    # An uncle or an aunt is read against his mother's X's.
    indication = _indication(
        monkeypatch, {"GRANDMOTHER": ("F0", "F1"), **relatives}, HIS_MOTHER,
        **{**options, "affected": ["SON", *options.get("affected", [])], "carriers": ["MOTHER", *options.get("carriers", [])]},
    )
    assert _calls(indication) == [UNAFFECTED, AT_RISK, *daughters]


@pytest.mark.parametrize(
    ("relatives", "parents", "options"),
    [
        pytest.param({"GRANDFATHER": ("P0",)}, {"FATHER": ("GRANDFATHER", None)}, {"affected": ["GRANDFATHER"]}, id="his father"),
        pytest.param(
            {"HALF_BROTHER": ("W0",), "OTHER_WOMAN": ("W0", "W1")}, {"HALF_BROTHER": ("FATHER", "OTHER_WOMAN")},
            {"affected": ["HALF_BROTHER"]}, id="his son by another woman",
        ),
        pytest.param(
            {"BROTHER": ("M1",), "GRANDMOTHER": ("M1", "N1")},
            {"MOTHER": (None, "GRANDMOTHER"), "BROTHER": (None, "GRANDMOTHER")}, {"affected": ["BROTHER"]},
            id="the mother's brother",
        ),
        pytest.param({"SISTER": ("F0", "M1")}, {"SISTER": COUPLE}, {"carriers": ["SISTER"]}, id="the couple's carrier daughter"),
    ],
)
def test_who_cannot_have_the_disease_on_the_father_s_x_holds_nobody_back(monkeypatch, relatives, parents, options) -> None:
    unread = [name for name in relatives if name in ("GRANDFATHER", "HALF_BROTHER", "BROTHER")]
    indication = _indication(
        monkeypatch, relatives, parents, unread=unread,
        **{**options, "affected": ["SON", *options.get("affected", [])], "carriers": ["MOTHER", *options.get("carriers", [])]},
    )
    assert _calls(indication) == EVERY_EMBRYO_CALLED


def test_the_father_s_carrier_daughter_by_another_woman_has_his_x(monkeypatch) -> None:
    indication = _indication(
        monkeypatch, {"SISTER": ("F0", "W0"), "OTHER_WOMAN": ("W0", "W1")}, {"SISTER": ("FATHER", "OTHER_WOMAN")},
        affected=["SON"], carriers=["MOTHER", "SISTER"],
    )
    assert _calls(indication) == [UNAFFECTED, AT_RISK, WITHHELD, WITHHELD]


def test_where_a_man_has_two_homologs_his_affected_son_may_have_the_father_s(monkeypatch) -> None:
    # A pseudo-autosomal region: the disease haplotype M1 is read from the mother's affected brother.
    couple = {
        name: ("F0", *held) if name.startswith("EMB_SON") else held for name, held in X.items() if name != "SON"
    }
    indication = _indication(
        monkeypatch,
        {"BROTHER": ("P1", "M1"), "GRANDMOTHER": ("M1", "N1"), "HALF_BROTHER": ("F1", "W0"), "OTHER_WOMAN": ("W0", "W1")},
        {"MOTHER": (None, "GRANDMOTHER"), "BROTHER": (None, "GRANDMOTHER"), "HALF_BROTHER": ("FATHER", "OTHER_WOMAN")},
        affected=["BROTHER", "HALF_BROTHER"], carriers=["MOTHER"], unread=["HALF_BROTHER", "OTHER_WOMAN"],
        couple={**couple, "FATHER": ("F0", "F1")}, roi=PAR1,
    )
    assert _calls(indication) == [WITHHELD, AT_RISK, WITHHELD, WITHHELD]


# --- An affected daughter of the mother's, beside the affected son -----------------------------

OTHER_X_WITHHELD = [WITHHELD, AT_RISK, WITHHELD, CARRIER]


@pytest.mark.parametrize(
    ("ex", "mother", "unread", "expected"),
    [
        pytest.param({}, {}, [], OTHER_X_WITHHELD, id="with her other X, nothing recorded of her father"),
        pytest.param({"unaffected": ["EX"]}, {"unaffected": ["MOTHER"]}, [], OTHER_X_WITHHELD, id="her father unaffected"),
        pytest.param({"affected": ["EX"]}, {}, [], EVERY_EMBRYO_CALLED, id="her father affected"),
        pytest.param({"carriers": ["EX"]}, {}, [], EVERY_EMBRYO_CALLED, id="her father a carrier"),
        pytest.param({}, {"unaffected": ["MOTHER"]}, [], EVERY_EMBRYO_CALLED, id="nothing recorded of her father, the mother unaffected"),
        pytest.param({"unaffected": ["EX"]}, {}, ["DAUGHTER"], OTHER_X_WITHHELD, id="not read"),
        pytest.param({"affected": ["EX"]}, {}, ["DAUGHTER"], EVERY_EMBRYO_CALLED, id="not read, her father affected"),
        pytest.param(
            {"unaffected": ["EX"]}, {"unaffected": ["MOTHER"]}, ["DAUGHTER"], EVERY_EMBRYO_CALLED,
            id="not read, the mother unaffected",
        ),
    ],
)
def test_an_affected_daughter_of_the_mother_s_may_be_ill_on_her_other_x(monkeypatch, ex, mother, unread, expected) -> None:
    indication = _indication(
        monkeypatch, {"EX": ("G0",), "DAUGHTER": ("G0", "M0")}, {"DAUGHTER": ("EX", "MOTHER")},
        affected=["SON", "DAUGHTER", *ex.get("affected", [])],
        unaffected=["FATHER", *ex.get("unaffected", []), *mother.get("unaffected", [])],
        carriers=ex.get("carriers", []), unread=["EX", *unread],
    )
    assert _calls(indication) == expected


def test_an_affected_daughter_with_the_son_s_x_of_the_mother_s_says_nothing_of_the_other(monkeypatch) -> None:
    indication = _indication(
        monkeypatch, {"DAUGHTER": ("F0", "M1")}, {"DAUGHTER": COUPLE}, affected=["SON", "DAUGHTER"], unaffected=["FATHER"]
    )
    assert _calls(indication) == EVERY_EMBRYO_CALLED


@pytest.mark.parametrize(
    "record",
    [{"affected": ["DAUGHTER"]}, {"carriers": ["DAUGHTER"]}, {"affected": ["DAUGHTER"], "unaffected": ["MOTHER"]}],
    ids=["affected", "a carrier", "affected, the mother unaffected"],
)
def test_a_daughter_s_x_clears_the_other_only_where_her_markers_bear_it_out(monkeypatch, record) -> None:
    # Her block names the son's X through a stretch at the ROI whose markers name the mother's other one.
    indication = _indication(
        monkeypatch, {"DAUGHTER": ("F0", "M1")}, {"DAUGHTER": COUPLE}, affected=["SON", *record.get("affected", [])],
        carriers=record.get("carriers", []), unaffected=["FATHER", *record.get("unaffected", [])],
        near={"DAUGHTER": ("F0", "M0")},
    )
    assert [(gated.sample, gated.markers_off_block) for gated in indication.gated_members] == [("DAUGHTER", ["maternal"])]
    assert _calls(indication) == [WITHHELD] * 4


@pytest.mark.parametrize(
    ("record", "calls"),
    [
        pytest.param({"unaffected": ["MOTHER"]}, [UNAFFECTED, AT_RISK, WITHHELD, WITHHELD], id="the mother unaffected"),
        pytest.param({"clear": ["MOTHER"]}, [UNAFFECTED, AT_RISK, WITHHELD, WITHHELD], id="the mother not a carrier"),
    ],
)
def test_a_carrier_daughter_s_x_clears_the_father_s_only_where_her_markers_bear_it_out(monkeypatch, record, calls) -> None:
    # With the son's X she has the disease from her mother, and with the other one from her father, of whom
    # nothing is recorded.
    daughter = {"relatives": {"DAUGHTER": ("F0", "M1")}, "parents": {"DAUGHTER": COUPLE}, "affected": ["SON"], "carriers": ["DAUGHTER"]}
    assert _calls(_indication(monkeypatch, **daughter, **record)) == EVERY_EMBRYO_CALLED
    assert _calls(_indication(monkeypatch, **{**daughter, "relatives": {"DAUGHTER": ("F0", "M0")}}, **record)) == calls
    indication = _indication(monkeypatch, **daughter, **record, near={"DAUGHTER": ("F0", "M0")})
    assert [(gated.sample, gated.markers_off_block) for gated in indication.gated_members] == [("DAUGHTER", ["maternal"])]
    assert _calls(indication) == [WITHHELD] * 4


@pytest.mark.parametrize(
    "record",
    [
        pytest.param({"affected": ["SON", "DAUGHTER", "FATHER"]}, id="affected, her father too"),
        pytest.param({"affected": ["SON", "DAUGHTER", "MOTHER"]}, id="affected, the mother too"),
        pytest.param({"affected": ["SON", "DAUGHTER"], "clear": ["MOTHER"]}, id="affected, the mother not a carrier"),
        pytest.param(
            {"affected": ["SON", "DAUGHTER"], "clear": ["MOTHER"], "unaffected": ["FATHER"]},
            id="affected, the mother not a carrier and her father unaffected",
        ),
        pytest.param({"affected": ["SON"], "unaffected": ["FATHER"]}, id="no status recorded"),
    ],
)
def test_a_daughter_whose_x_clears_nothing_is_not_checked(monkeypatch, record) -> None:
    indication = _indication(
        monkeypatch, {"DAUGHTER": ("F0", "M1")}, {"DAUGHTER": COUPLE}, **record, near={"DAUGHTER": ("F0", "M0")}
    )
    assert indication.gated_members == []


def test_an_affected_daughter_with_the_mother_s_other_x_withholds_that_x_alone_whatever_her_markers(monkeypatch) -> None:
    indication = _indication(
        monkeypatch, {"DAUGHTER": ("F0", "M0")}, {"DAUGHTER": COUPLE}, affected=["SON", "DAUGHTER"],
        unaffected=["FATHER"], near={"DAUGHTER": ("F0", "M1")},
    )
    assert indication.gated_members == []
    assert _calls(indication) == OTHER_X_WITHHELD


# --- A carrier daughter of the couple's, beside the affected son ---------------------------------

BOTH_SIDES_WITHHELD = [WITHHELD, AT_RISK, WITHHELD, WITHHELD]
DAUGHTERS_WITHHELD = [UNAFFECTED, AT_RISK, WITHHELD, WITHHELD]


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        pytest.param({"unaffected": ["FATHER"]}, OTHER_X_WITHHELD, id="the father unaffected"),
        pytest.param({"unaffected": ["FATHER", "MOTHER"]}, OTHER_X_WITHHELD, id="both parents unaffected"),
        pytest.param({}, BOTH_SIDES_WITHHELD, id="nothing recorded of either parent"),
        pytest.param({"unaffected": ["MOTHER"]}, DAUGHTERS_WITHHELD, id="the mother unaffected, nothing recorded of the father"),
        pytest.param({"affected": ["FATHER"]}, [UNAFFECTED, AT_RISK, CARRIER, AT_RISK], id="the father affected"),
        pytest.param({"carriers": ["FATHER"]}, [UNAFFECTED, AT_RISK, CARRIER, AT_RISK], id="the father a carrier"),
        pytest.param({"unaffected": ["FATHER"], "unread": ["DAUGHTER"]}, EVERY_EMBRYO_CALLED, id="not read, the father unaffected"),
        pytest.param({"unread": ["DAUGHTER"]}, EVERY_EMBRYO_CALLED, id="not read, nothing recorded of either parent"),
    ],
)
def test_a_carrier_daughter_with_the_mother_s_other_x_has_the_disease_on_it_or_from_the_father(
    monkeypatch, record, expected
) -> None:
    indication = _indication(
        monkeypatch, {"DAUGHTER": ("F0", "M0")}, {"DAUGHTER": COUPLE},
        **{
            **record,
            "affected": ["SON", *record.get("affected", [])],
            "carriers": ["DAUGHTER", *record.get("carriers", [])],
        },
    )
    assert _calls(indication) == expected


@pytest.mark.parametrize(
    ("father", "expected"),
    [
        ({"unaffected": ["FATHER"]}, OTHER_X_WITHHELD),
        ({}, OTHER_X_WITHHELD),
        ({"affected": ["FATHER"]}, [WITHHELD, AT_RISK, WITHHELD, AT_RISK]),
    ],
    ids=["the father unaffected", "nothing recorded of the father", "the father affected"],
)
def test_no_status_of_the_father_s_explains_a_son_recorded_as_a_carrier(monkeypatch, father, expected) -> None:
    indication = _indication(
        monkeypatch, {"BROTHER": ("M0",)}, {"BROTHER": COUPLE}, affected=["SON", *father.get("affected", [])],
        unaffected=["MOTHER", *father.get("unaffected", [])], carriers=["BROTHER"],
    )
    assert _calls(indication) == expected


@pytest.mark.parametrize(
    ("father", "expected"),
    [
        ({"unaffected": ["FATHER"]}, OTHER_X_WITHHELD),
        ({}, [WITHHELD, AT_RISK, WITHHELD, WITHHELD]),
        ({"affected": ["FATHER"]}, [WITHHELD, AT_RISK, WITHHELD, AT_RISK]),
    ],
    ids=["the father unaffected", "nothing recorded of the father", "the father affected"],
)
def test_a_carrier_child_without_a_recorded_sex_may_be_a_son_or_a_daughter(monkeypatch, father, expected) -> None:
    # A daughter may have the disease from a father without a status; none of his explains a son.
    indication = _indication(
        monkeypatch, {"CHILD": ("M0", "M0")}, {"CHILD": COUPLE}, affected=["SON", *father.get("affected", [])],
        unaffected=["MOTHER", *father.get("unaffected", [])], carriers=["CHILD"], unsexed=["CHILD"],
    )
    assert _calls(indication) == expected


# --- The mother's own mother and sister, with her other X alone ------------------------------------

# Her parents: M0 is from the one and M1, the son's, from the other.
M0_FROM_HER_MOTHER = {"GRANDFATHER": ("M1",), "GRANDMOTHER": ("M0", "N0")}
M0_FROM_HER_FATHER = {"GRANDFATHER": ("M0",), "GRANDMOTHER": ("M1", "N0")}
HER_PARENTS = {"MOTHER": ("GRANDFATHER", "GRANDMOTHER"), "SISTER": ("GRANDFATHER", "GRANDMOTHER")}


def _with_the_disease(relative: str, status: str) -> dict[str, list[str]]:
    """The son and this relative recorded with the disease: she as affected or as a carrier."""
    return {"affected": ["SON", relative]} if status == "affected" else {"affected": ["SON"], "carriers": [relative]}


@pytest.mark.parametrize("status", ["affected", "carrier"])
@pytest.mark.parametrize(
    ("unaffected", "expected"),
    [
        (["FATHER"], OTHER_X_WITHHELD),
        ([], OTHER_X_WITHHELD),
        (["FATHER", "MOTHER"], EVERY_EMBRYO_CALLED),
        (["MOTHER"], EVERY_EMBRYO_CALLED),
    ],
    ids=["the father unaffected", "nothing recorded of either parent", "both parents unaffected", "the mother unaffected"],
)
def test_the_mother_s_mother_with_the_disease_and_her_other_x_alone_has_it_there_or_on_her_own(
    monkeypatch, status, unaffected, expected
) -> None:
    indication = _indication(
        monkeypatch, M0_FROM_HER_MOTHER, HER_PARENTS, unaffected=unaffected, **_with_the_disease("GRANDMOTHER", status)
    )
    assert _calls(indication) == expected


NO_PARENT = ("GRANDFATHER", "GRANDMOTHER", "OTHER_WOMAN", "EX")


@pytest.mark.parametrize("status", ["affected", "carrier"])
@pytest.mark.parametrize(
    ("grandparents", "sister", "options", "expected"),
    [
        pytest.param(M0_FROM_HER_FATHER, ("M0", "N0"), {}, OTHER_X_WITHHELD, id="with it alone"),
        pytest.param(
            M0_FROM_HER_FATHER, ("M0", "N0"), {"unread": ["GRANDFATHER"]}, OTHER_X_WITHHELD,
            id="with it alone, which her father who was not read gave both",
        ),
        pytest.param(
            M0_FROM_HER_FATHER, ("M0", "N0"), {"unread": ["GRANDMOTHER"]}, EVERY_EMBRYO_CALLED,
            id="her mother not read, so her X from her may be the son's",
        ),
        pytest.param(
            M0_FROM_HER_FATHER, ("M0", "N0"), {"unaffected": ["GRANDFATHER"]}, EVERY_EMBRYO_CALLED,
            id="their father unaffected",
        ),
        pytest.param(
            M0_FROM_HER_FATHER, ("M0", "N0"), {"unaffected": ["MOTHER"]}, EVERY_EMBRYO_CALLED, id="the mother unaffected"
        ),
        pytest.param(M0_FROM_HER_FATHER, ("M0", "M1"), {}, EVERY_EMBRYO_CALLED, id="with both X's of the mother's"),
        pytest.param(M0_FROM_HER_FATHER, ("M0", "N0"), {"unread": ["SISTER"]}, EVERY_EMBRYO_CALLED, id="not read"),
        pytest.param(M0_FROM_HER_MOTHER, ("M1", "M0"), {}, EVERY_EMBRYO_CALLED, id="the son's X from their father"),
    ],
)
def test_the_mother_s_sister_with_the_disease_and_her_other_x_alone_has_it_there_or_on_her_own(
    monkeypatch, status, grandparents, sister, options, expected
) -> None:
    indication = _indication(
        monkeypatch, {**grandparents, "SISTER": sister}, HER_PARENTS, **_with_the_disease("SISTER", status),
        unaffected=["FATHER", *options.get("unaffected", [])], unread=options.get("unread", []),
    )
    assert _calls(indication) == expected


@pytest.mark.parametrize(
    ("unsexed", "linked_as_parent"),
    [((), ()), (NO_PARENT, ()), (NO_PARENT, ("OTHER_WOMAN",))],
    ids=["", "no parent's sex recorded", "nor what her other mother is"],
)
@pytest.mark.parametrize("status", ["affected", "carrier"])
@pytest.mark.parametrize(
    ("relatives", "parents"),
    [
        pytest.param(
            {"GRANDMOTHER": ("M1", "N0"), "SISTER": ("M0", "N0")},
            {"MOTHER": (None, "GRANDMOTHER"), "SISTER": (None, "GRANDMOTHER")}, id="their father not recorded",
        ),
        pytest.param(
            {**M0_FROM_HER_FATHER, "SISTER": ("M0", "N0")}, {**HER_PARENTS, "SISTER": (None, "GRANDMOTHER")},
            id="their father recorded for the mother alone",
        ),
        pytest.param(
            {**M0_FROM_HER_FATHER, "OTHER_WOMAN": ("W0", "W1"), "SISTER": ("M0", "W0")},
            {**HER_PARENTS, "SISTER": ("GRANDFATHER", "OTHER_WOMAN")}, id="her mother another woman",
        ),
    ],
)
def test_the_mother_s_sister_without_the_son_s_x_has_the_one_of_their_father_s(
    monkeypatch, status, relatives, parents, unsexed, linked_as_parent
) -> None:
    # He was not read. Their mother has the son's X, so the mother's other one is his.
    indication = _indication(
        monkeypatch, relatives, parents, **_with_the_disease("SISTER", status), unaffected=["FATHER"],
        unread=[name for name in relatives if name in ("GRANDFATHER", "OTHER_WOMAN")], unsexed=unsexed,
        linked_as_parent=linked_as_parent,
    )
    assert _calls(indication) == OTHER_X_WITHHELD


@pytest.mark.parametrize("unaffected", ["EX", "GRANDFATHER"], ids=["her own father unaffected", "the mother's father unaffected"])
@pytest.mark.parametrize(
    ("unsexed", "linked_as_parent"),
    [((), ()), (NO_PARENT, ()), (NO_PARENT, ("EX",))],
    ids=["", "no parent's sex recorded", "nor what her other parent is"],
)
def test_another_man_s_status_does_not_clear_the_x_the_mother_s_half_sister_has_from_their_mother(
    monkeypatch, unaffected, unsexed, linked_as_parent
) -> None:
    indication = _indication(
        monkeypatch, {**M0_FROM_HER_MOTHER, "EX": ("E0",), "SISTER": ("E0", "M0")}, {**HER_PARENTS, "SISTER": ("EX", "GRANDMOTHER")},
        affected=["SON"], carriers=["SISTER"], unaffected=["FATHER", unaffected], unread=["EX"], unsexed=unsexed,
        linked_as_parent=linked_as_parent,
    )
    assert _calls(indication) == OTHER_X_WITHHELD


# A child of the father's brother and the mother's sister joins the two families.
JOINED_BY_A_COUSIN = (
    {"HIS_MOTHER": ("F0", "F1"), "HIS_BROTHER": ("F1",), "SISTER": ("M1", "N0"), "COUSIN": ("F1", "N0")},
    {
        "FATHER": (None, "HIS_MOTHER"), "HIS_BROTHER": (None, "HIS_MOTHER"), "SISTER": ("GRANDFATHER", "GRANDMOTHER"),
        "COUSIN": ("HIS_BROTHER", "SISTER"),
    },
)


@pytest.mark.parametrize("joined", [({}, {}), JOINED_BY_A_COUSIN], ids=["", "the pedigree joins him to the father"])
@pytest.mark.parametrize(
    ("carrier", "hers"),
    [("BROTHER", M0_FROM_HER_MOTHER), ("GRANDFATHER", M0_FROM_HER_FATHER)],
    ids=["her brother", "her father"],
)
@pytest.mark.parametrize(
    ("x", "unsexed"), [(("M0",), False), (("M0", "M0"), True)], ids=["", "his sex not recorded, his X read as two copies"]
)
def test_an_unaffected_mother_does_not_clear_the_one_x_of_a_carrier_man_of_her_family(
    monkeypatch, carrier, hers, joined, x, unsexed
) -> None:
    relatives, parents = joined
    indication = _indication(
        monkeypatch, {**hers, carrier: x, **relatives}, {**HER_PARENTS, "BROTHER": HER_PARENTS["MOTHER"], **parents},
        affected=["SON"], carriers=[carrier], unaffected=["FATHER", "MOTHER"], unsexed=[carrier] if unsexed else [],
    )
    assert _calls(indication) == OTHER_X_WITHHELD


@pytest.mark.parametrize(
    ("unaffected", "expected"),
    [([], OTHER_X_WITHHELD), (["MOTHER"], EVERY_EMBRYO_CALLED), (["GRANDFATHER"], EVERY_EMBRYO_CALLED)],
    ids=["nothing recorded", "the mother unaffected", "the sisters' father unaffected"],
)
def test_what_clears_the_x_of_a_carrier_sister_whom_the_pedigree_joins_to_the_father(monkeypatch, unaffected, expected) -> None:
    relatives, parents = JOINED_BY_A_COUSIN
    indication = _indication(
        monkeypatch, {**M0_FROM_HER_FATHER, **relatives, "SISTER": ("M0", "N0")}, {**HER_PARENTS, **parents},
        affected=["SON"], carriers=["SISTER"], unaffected=["FATHER", *unaffected],
    )
    assert _calls(indication) == expected


@pytest.mark.parametrize(
    ("sister", "her_parents"),
    [(("E0", "M0"), (None, "GRANDMOTHER")), (("M1", "M0"), HER_PARENTS["SISTER"])],
    ids=["a half-sister by their mother", "a full sister, who has both"],
)
@pytest.mark.parametrize("unread", [[], ["GRANDFATHER"]], ids=["", "he was not read"])
def test_the_sisters_father_does_not_clear_the_x_that_is_their_mother_s(monkeypatch, sister, her_parents, unread) -> None:
    # He is unaffected. He has the son's X himself, or their mother is seen to have the mother's other one.
    relatives, parents = JOINED_BY_A_COUSIN
    indication = _indication(
        monkeypatch, {**M0_FROM_HER_MOTHER, **relatives, "SISTER": sister, "COUSIN": ("F1", sister[0])},
        {**HER_PARENTS, **parents, "SISTER": her_parents},
        affected=["SON"], carriers=["SISTER"], unaffected=["FATHER", "GRANDFATHER"], unread=unread,
    )
    assert _calls(indication) == OTHER_X_WITHHELD


def test_a_sister_s_own_father_does_not_clear_an_x_that_may_be_the_mother_s_mother_s(monkeypatch) -> None:
    # Nothing tells which of the mother's parents is her father: the one with the son's X may be.
    relatives, parents = JOINED_BY_A_COUSIN
    indication = _indication(
        monkeypatch, {**M0_FROM_HER_MOTHER, **relatives, "EX": ("E0",), "SISTER": ("E0", "M0"), "COUSIN": ("F1", "E0")},
        {**HER_PARENTS, **parents, "SISTER": ("EX", "GRANDMOTHER")},
        affected=["SON"], carriers=["SISTER"], unaffected=["FATHER", "EX"], unread=["EX"],
        unsexed=["GRANDFATHER", "GRANDMOTHER"], linked_as_parent=["EX", "GRANDFATHER", "GRANDMOTHER"],
    )
    assert _calls(indication) == OTHER_X_WITHHELD


@pytest.mark.parametrize(
    "parents",
    [
        {"MOTHER": ("GRANDMOTHER", None), "SISTER": ("GRANDFATHER", "GRANDMOTHER")},
        {"SISTER": ("GRANDFATHER", "GRANDMOTHER"), "MOTHER": ("GRANDMOTHER", None)},
        {"MOTHER": (None, "GRANDMOTHER"), "SISTER": ("GRANDMOTHER", None)},
    ],
    ids=["the mother's father and the sister's mother", "the same, the sister's links first", "the other way round"],
)
@pytest.mark.parametrize("status", ["affected", "carrier"])
def test_one_linked_as_a_father_and_as_a_mother_is_taken_for_neither(monkeypatch, parents, status) -> None:
    # Their sex is not recorded and they have the son's X: the sister's X may be the mother's other one.
    indication = _indication(
        monkeypatch, {**M0_FROM_HER_FATHER, "SISTER": ("M0", "N0")}, parents, **_with_the_disease("SISTER", status),
        unaffected=["FATHER"], unread=["GRANDFATHER"], unsexed=["GRANDMOTHER"],
    )
    assert _calls(indication) == OTHER_X_WITHHELD


@pytest.mark.parametrize("status", ["affected", "carrier"])
def test_a_half_sister_s_mother_linked_as_a_father_too_may_still_be_another_woman(monkeypatch, status) -> None:
    # Their father was not read. His one X is the mother's other one, and each daughter of his has it.
    indication = _indication(
        monkeypatch, {**M0_FROM_HER_FATHER, "OTHER_WOMAN": ("W0", "W1"), "SISTER": ("M0", "W0"), "NIECE": ("W1", "N1")},
        {**HER_PARENTS, "SISTER": ("GRANDFATHER", "OTHER_WOMAN"), "NIECE": ("OTHER_WOMAN", None)},
        **_with_the_disease("SISTER", status), unaffected=["FATHER"],
        unread=["GRANDFATHER", "OTHER_WOMAN", "NIECE"], unsexed=["OTHER_WOMAN"],
    )
    assert _calls(indication) == OTHER_X_WITHHELD


def test_no_father_clears_an_x_beside_a_parent_linked_as_a_father_and_as_a_mother(monkeypatch) -> None:
    # The mother's father is unaffected and was not read; her other parent is seen to have the X.
    relatives, parents = JOINED_BY_A_COUSIN
    indication = _indication(
        monkeypatch, {**M0_FROM_HER_MOTHER, **relatives, "SISTER": ("E0", "M0"), "COUSIN": ("F1", "E0"), "NIECE": ("N0", "W0")},
        {**HER_PARENTS, **parents, "SISTER": (None, "GRANDMOTHER"), "NIECE": ("GRANDMOTHER", None)},
        affected=["SON"], carriers=["SISTER"], unaffected=["FATHER", "GRANDFATHER"],
        unread=["GRANDFATHER", "NIECE"], unsexed=["GRANDMOTHER"],
    )
    assert _calls(indication) == OTHER_X_WITHHELD


def test_a_woman_linked_as_a_parent_beside_the_sisters_mother_is_not_their_father(monkeypatch) -> None:
    indication = _indication(
        monkeypatch, {"GRANDMOTHER": ("M1", "N0"), "OTHER_WOMAN": ("W0", "W1"), "SISTER": ("M0", "N0")},
        {"MOTHER": ("OTHER_WOMAN", "GRANDMOTHER"), "SISTER": ("OTHER_WOMAN", "GRANDMOTHER")},
        affected=["SON"], carriers=["SISTER"], unaffected=["FATHER", "OTHER_WOMAN"], unread=["OTHER_WOMAN"],
        linked_as_parent=["OTHER_WOMAN"],
    )
    assert _calls(indication) == OTHER_X_WITHHELD


def test_a_man_linked_as_a_parent_beside_a_father_is_no_woman(monkeypatch) -> None:
    indication = _indication(
        monkeypatch, {**M0_FROM_HER_MOTHER, "BROTHER": ("M0",), "HUSBAND": ("H0",), "NIECE": ("H0", "M0")},
        {**HER_PARENTS, "BROTHER": HER_PARENTS["MOTHER"], "NIECE": ("HUSBAND", "BROTHER")},
        affected=["SON"], carriers=["BROTHER"], unaffected=["FATHER", "MOTHER"], unread=["HUSBAND", "NIECE"],
        linked_as_parent=["BROTHER"],
    )
    assert _calls(indication) == OTHER_X_WITHHELD


def test_an_unaffected_mother_does_not_clear_the_x_of_a_carrier_niece_whom_the_pedigree_joins_to_the_father(monkeypatch) -> None:
    relatives, parents = JOINED_BY_A_COUSIN
    indication = _indication(
        monkeypatch, {**M0_FROM_HER_FATHER, **relatives, "SISTER": ("M0", "N0"), "COUSIN": ("F1", "M0")}, {**HER_PARENTS, **parents},
        affected=["SON"], carriers=["COUSIN"], unaffected=["FATHER", "MOTHER"],
    )
    assert _calls(indication) == OTHER_X_WITHHELD


# --- The father's affected daughter, beside the affected son --------------------------------------


@pytest.mark.parametrize(
    ("relatives", "options", "expected"),
    [
        pytest.param({}, {"unaffected": ["FATHER"]}, OTHER_X_WITHHELD, id="her mother not recorded"),
        pytest.param({}, {"unaffected": ["FATHER"], "unread": ["DAUGHTER"]}, OTHER_X_WITHHELD, id="her mother not recorded, not read"),
        pytest.param({}, {}, BOTH_SIDES_WITHHELD, id="her mother not recorded, nothing recorded of either parent"),
        pytest.param({}, {"unaffected": ["FATHER", "MOTHER"]}, EVERY_EMBRYO_CALLED, id="the embryos' mother unaffected"),
        pytest.param({}, {"unaffected": ["MOTHER"]}, DAUGHTERS_WITHHELD, id="the mother unaffected, nothing recorded of the father"),
        pytest.param(
            {"OTHER_WOMAN": ("W0", "W1")}, {"unaffected": ["FATHER"], "unread": ["OTHER_WOMAN"]}, EVERY_EMBRYO_CALLED,
            id="her mother another woman",
        ),
        pytest.param({}, {"carriers": ["FATHER"]}, [UNAFFECTED, AT_RISK, CARRIER, AT_RISK], id="the father a carrier"),
    ],
)
def test_the_father_s_affected_daughter_recorded_without_a_mother_may_be_ill_on_the_mother_s_other_x(
    monkeypatch, relatives, options, expected
) -> None:
    indication = _indication(
        monkeypatch, {"DAUGHTER": ("F0", "W0"), **relatives}, {"DAUGHTER": ("FATHER", "OTHER_WOMAN")},
        affected=["SON", "DAUGHTER"], **options,
    )
    assert _calls(indication) == expected


# --- A relative who is not a carrier and has the mother's other X -------------------------------------

BROTHER = {"BROTHER": ("M0",)}


@pytest.mark.parametrize(
    ("relatives", "parents", "record"),
    [
        pytest.param({}, {}, {"affected": ["MOTHER"], "unaffected": ["FATHER"]}, id="an affected mother"),
        pytest.param({"DAUGHTER": ("F0", "M0")}, {"DAUGHTER": COUPLE}, {"carriers": ["DAUGHTER"]}, id="a carrier daughter"),
        pytest.param({"DAUGHTER": ("F0", "M0")}, {"DAUGHTER": COUPLE}, {"affected": ["DAUGHTER"]}, id="an affected daughter"),
        pytest.param(M0_FROM_HER_MOTHER, HER_PARENTS, {"affected": ["GRANDMOTHER"]}, id="the mother's affected mother"),
        pytest.param({"DAUGHTER": ("F0", "W0")}, {"DAUGHTER": ("FATHER", None)}, {"affected": ["DAUGHTER"]}, id="the father's daughter"),
    ],
)
def test_a_son_of_the_couple_s_who_is_no_carrier_clears_the_mother_s_other_x(monkeypatch, relatives, parents, record) -> None:
    def calls(**brother: list[str]) -> list[str | None]:
        options = {
            key: [*{"affected": ["SON"], "unaffected": ["FATHER"]}.get(key, []), *record.get(key, []), *brother.get(key, [])]
            for key in ("affected", "unaffected", "carriers", "clear")
        }
        return _calls(_indication(monkeypatch, {**BROTHER, **relatives}, {"BROTHER": COUPLE, **parents}, **options))

    assert calls(clear=["BROTHER"]) == EVERY_EMBRYO_CALLED
    # He may still become ill.
    assert calls(unaffected=["BROTHER"]) == OTHER_X_WITHHELD


@pytest.mark.parametrize(
    ("markers", "off_block", "without"),
    [({"near": {"BROTHER": ("M1",)}}, ["maternal"], []), ({"no_markers": ["BROTHER"]}, [], ["maternal"])],
    ids=["his markers name the son's X", "he has no marker"],
)
def test_a_son_s_x_clears_the_mother_s_other_only_where_his_markers_bear_it_out(
    monkeypatch, markers, off_block, without
) -> None:
    options = {"unaffected": ["FATHER"], "clear": ["BROTHER"], **markers}
    indication = _indication(
        monkeypatch, {**BROTHER, "DAUGHTER": ("F0", "M0")}, {"BROTHER": COUPLE, "DAUGHTER": COUPLE},
        affected=["SON", "DAUGHTER"], **options,
    )
    [gated] = indication.gated_members
    assert (gated.sample, gated.markers_off_block, gated.sides_without_markers) == ("BROTHER", off_block, without)
    assert _calls(indication) == [WITHHELD] * 4
    # No call rests on him where nobody puts that X in doubt.
    assert _indication(monkeypatch, BROTHER, {"BROTHER": COUPLE}, affected=["SON"], **options).gated_members == []


@pytest.mark.parametrize(
    ("markers", "expected"),
    [
        ({}, EVERY_EMBRYO_CALLED),
        ({"near": {"BROTHER": ("M1",)}}, OTHER_X_WITHHELD),
        ({"no_markers": ["BROTHER"]}, OTHER_X_WITHHELD),
    ],
    ids=["with it at the ROI", "his markers name the son's X", "he has no marker"],
)
def test_a_brother_of_the_mother_s_who_is_no_carrier_clears_her_other_x(monkeypatch, markers, expected) -> None:
    # He is no child of the couple's and has no phasing QC: his markers tell which X of her mother's he has.
    indication = _indication(
        monkeypatch, {**M0_FROM_HER_MOTHER, "BROTHER": ("M0",), "DAUGHTER": ("F0", "M0")},
        {**HER_PARENTS, "BROTHER": ("GRANDFATHER", "GRANDMOTHER"), "DAUGHTER": COUPLE},
        affected=["SON", "DAUGHTER"], unaffected=["FATHER"], clear=["BROTHER"], **markers,
    )
    assert indication.gated_members == []
    assert _calls(indication) == expected


def test_an_embryo_recorded_as_no_carrier_clears_nothing_for_its_siblings(monkeypatch) -> None:
    indication = _indication(
        monkeypatch, {"DAUGHTER": ("F0", "M0")}, {"DAUGHTER": COUPLE}, affected=["SON", "DAUGHTER"],
        unaffected=["FATHER"], clear=["EMB_SON_M0"],
    )
    assert _calls(indication) == OTHER_X_WITHHELD


# --- A person sampled twice: what is recorded of one sample holds for the other -----------------


@pytest.mark.parametrize("affected", [["SON"], ["SON_2"], ["SON", "SON_2"]], ids="-".join)
def test_the_affected_son_s_status_counts_whichever_sample_it_is_recorded_for(monkeypatch, affected) -> None:
    indication = _indication(
        monkeypatch, {"SON_2": ("M1",), "DAUGHTER": ("F0", "M0")}, {"DAUGHTER": COUPLE}, affected=[*affected, "DAUGHTER"],
        unaffected=["FATHER"], unread=["SON_2"], same_person=[("SON", "SON_2")],
    )
    assert _calls(indication) == OTHER_X_WITHHELD


@pytest.mark.parametrize("affected", [["DAUGHTER"], ["DAUGHTER_2"], ["DAUGHTER", "DAUGHTER_2"]], ids="-".join)
@pytest.mark.parametrize(
    ("hers", "expected"), [("M0", OTHER_X_WITHHELD), ("M1", EVERY_EMBRYO_CALLED)], ids=["the other X", "the son's X"]
)
def test_an_affected_daughter_was_read_where_one_of_her_samples_was(monkeypatch, affected, hers, expected) -> None:
    indication = _indication(
        monkeypatch, {"EX": ("G0",), "DAUGHTER": ("G0", hers), "DAUGHTER_2": ("G0", hers)}, {"DAUGHTER": ("EX", "MOTHER")},
        affected=["SON", *affected], unaffected=["FATHER", "EX", "MOTHER"], unread=["EX", "DAUGHTER_2"],
        same_person=[("DAUGHTER", "DAUGHTER_2")],
    )
    assert _calls(indication) == expected


# --- An affected daughter of the father's alone ----------------------------------------------

NO_SON = {name: held for name, held in X.items() if name != "SON"}
BY_AN_EGG_DONOR = {name: held for name, held in NO_SON.items() if name != "MOTHER"}


@pytest.mark.parametrize("couple", [NO_SON, BY_AN_EGG_DONOR], ids=["the mother", "an egg donor"])
@pytest.mark.parametrize(
    ("relatives", "options", "expected"),
    [
        pytest.param({}, {"unaffected": ["FATHER"]}, dict.fromkeys(("son", "daughter"), WITHHELD), id="her mother not recorded"),
        pytest.param(
            {"OTHER_WOMAN": ("W0", "W1")}, {"unaffected": ["FATHER"], "unread": ["OTHER_WOMAN"]},
            {"son": UNAFFECTED, "daughter": CARRIER}, id="her mother another woman",
        ),
        pytest.param({}, {"affected": ["FATHER"]}, {"son": UNAFFECTED, "daughter": CARRIER}, id="the father affected"),
    ],
)
def test_the_father_s_affected_daughter_may_be_ill_on_an_x_of_a_mother_recorded_as_no_carrier(
    monkeypatch, couple, relatives, options, expected
) -> None:
    indication = _indication(
        monkeypatch, {"DAUGHTER": ("F0", "W0"), **relatives}, {"DAUGHTER": ("FATHER", "OTHER_WOMAN")}, couple=couple,
        **{**options, "affected": ["DAUGHTER", *options.get("affected", [])]},
        clear=["MOTHER"], clear_donor=None if "MOTHER" in couple else "egg",
    )
    assert _calls(indication) == [expected["son"]] * 2 + [expected["daughter"]] * 2
    undecided = {side for embryo in indication.embryos for side in embryo.undecided_sides}
    assert undecided == ({"maternal"} if expected["son"] == WITHHELD else set())


def test_the_father_s_affected_daughter_holds_the_mother_s_other_x_open_beside_the_couple_s(monkeypatch) -> None:
    # The couple's daughter shows F0 and M0; of the father's own, the X from her mother is not seen.
    indication = _indication(
        monkeypatch, {"DAUGHTER": ("F0", "M0"), "SISTER": ("F0", "M1")}, {"DAUGHTER": COUPLE, "SISTER": ("FATHER", None)},
        couple=NO_SON, affected=["DAUGHTER", "SISTER"], unaffected=["FATHER"], clear=["MOTHER"],
    )
    assert _calls(indication) == [AT_RISK, WITHHELD, AT_RISK, WITHHELD]
