"""Sample QC of relatives beyond the first degree: a grandparent, an aunt, a cousin, and a member
joined by a link of unknown degree, each compared with what the pedigree records of the pair
(``pedigree_relationships``), graded (``sample_integrity_qc._GRADING``) and read by the sign-out
gate."""

from __future__ import annotations

import random

import pytest

from backend.app.schemas.signed_record_qc import SnapshotSampleQc
from backend.app.services import signout_gate_messages as sgm
from backend.app.services.sample_integrity_qc import (
    MIN_RELATEDNESS_SITES,
    PedigreeSpec,
    RelatednessCheck,
    SampleIntegrityReport,
    _relationship_status,
    evaluate_sample_integrity,
    profile_for,
    resolve_application,
)
from backend.tests._signed_record_fixture import built, relatedness_check, sample_qc, sex_check
from backend.tests._simulated_genotypes import child, founder

_WGS = profile_for("wgs")
_REL = "metrics"
_SECOND = "Recorded second-degree relatives (grandparent, half-sibling, aunt or uncle) but genotypes look"
_THIRD = "Recorded third-degree relatives (first cousin, great-grandparent) but genotypes look"
_DISTANT = "Recorded relatives beyond the third degree but genotypes look"
_UNKNOWN = "Recorded as relatives of unknown degree but genotypes look"
_LINKED = "Related through a link of unknown degree"
_READINGS = ("duplicate", "parent-child", "sibling", "second-degree", "third-degree", "unrelated")


@pytest.mark.parametrize(
    ("expected", "inferred", "status", "message"),
    [
        # Second degree: its own band and the one below pass, a first-degree reading short of a
        # parent and child warns, and a reading no true pair gives fails.
        ("second-degree", "second-degree", "pass", f"Consistent with second-degree relatives — looks second-degree ({_REL})."),
        ("second-degree", "third-degree", "pass", f"Consistent with second-degree relatives — looks third-degree ({_REL})."),
        ("second-degree", "sibling", "warn", f"{_SECOND} sibling ({_REL}) — closer than the second degree; check the pedigree."),
        ("second-degree", "unrelated", "fail", f"{_SECOND} unrelated ({_REL}) — possible sample swap or wrong pedigree."),
        ("second-degree", "parent-child", "fail", f"{_SECOND} parent-child ({_REL}) — possible sample swap or wrong pedigree."),
        ("second-degree", "duplicate", "fail", f"{_SECOND} duplicate ({_REL}) — possible sample swap or wrong pedigree."),
        # Third degree: a true pair can read unrelated, so that warns and never fails.
        ("third-degree", "third-degree", "pass", f"Consistent with third-degree relatives — looks third-degree ({_REL})."),
        ("third-degree", "second-degree", "pass", f"Consistent with third-degree relatives — looks second-degree ({_REL})."),
        (
            "third-degree", "unrelated", "warn",
            f"{_THIRD} unrelated ({_REL}) — a third-degree pair can share this little; the relationship is not confirmed.",
        ),
        ("third-degree", "sibling", "fail", f"{_THIRD} sibling ({_REL}) — possible sample swap or wrong pedigree."),
        ("third-degree", "parent-child", "fail", f"{_THIRD} parent-child ({_REL}) — possible sample swap or wrong pedigree."),
        ("third-degree", "duplicate", "fail", f"{_THIRD} duplicate ({_REL}) — possible sample swap or wrong pedigree."),
        # Beyond the third degree.
        ("distant", "unrelated", "pass", f"Consistent with relatives beyond the third degree — looks unrelated ({_REL})."),
        ("distant", "third-degree", "pass", f"Consistent with relatives beyond the third degree — looks third-degree ({_REL})."),
        ("distant", "second-degree", "warn", f"{_DISTANT} second-degree ({_REL}) — closer than recorded; check the pedigree."),
        ("distant", "sibling", "fail", f"{_DISTANT} sibling ({_REL}) — possible sample swap or wrong pedigree."),
        ("distant", "parent-child", "fail", f"{_DISTANT} parent-child ({_REL}) — possible sample swap or wrong pedigree."),
        ("distant", "duplicate", "fail", f"{_DISTANT} duplicate ({_REL}) — possible sample swap or wrong pedigree."),
        # A link of unknown degree: any degree up to the third.
        ("relative", "parent-child", "pass", f"Consistent with relatives of unknown degree — looks parent-child ({_REL})."),
        ("relative", "sibling", "pass", f"Consistent with relatives of unknown degree — looks sibling ({_REL})."),
        ("relative", "second-degree", "pass", f"Consistent with relatives of unknown degree — looks second-degree ({_REL})."),
        ("relative", "third-degree", "pass", f"Consistent with relatives of unknown degree — looks third-degree ({_REL})."),
        ("relative", "unrelated", "warn", f"{_UNKNOWN} unrelated ({_REL}) — a distant relative, or a possible sample swap."),
        ("relative", "duplicate", "fail", f"{_UNKNOWN} duplicate ({_REL}) — possible sample duplication or swap."),
        # Related through such a link: nothing is expected, and only a duplicate is wrong.
        *(
            ("possibly-related", reading, "pass", f"{_LINKED}, no relationship expected — looks {reading} ({_REL}).")
            for reading in _READINGS[1:]
        ),
        ("possibly-related", "duplicate", "fail", f"{_LINKED} but genotypes look duplicate ({_REL}) — possible sample duplication or swap."),
    ],
)
def test_a_relative_beyond_the_first_degree_is_graded_by_the_recorded_degree(
    expected: str, inferred: str, status: str, message: str
) -> None:
    assert _relationship_status(expected, inferred, 5_000, _REL) == (status, message)
    # Too few shared sites warns whatever the reading.
    assert _relationship_status(expected, inferred, MIN_RELATEDNESS_SITES - 1, _REL) == (
        "warn",
        f"Too few shared sites to assess relatedness ({_REL}).",
    )


@pytest.mark.parametrize("expected", ["second-degree", "third-degree", "distant", "relative", "possibly-related"])
def test_every_reading_of_every_recorded_kind_has_a_sentence(expected: str) -> None:
    for inferred in _READINGS:
        status, message = _relationship_status(expected, inferred, 5_000, _REL)
        assert status in ("pass", "warn", "fail")
        assert message.endswith(".") and f"{inferred} ({_REL})" in message


# --- A family of three generations -------------------------------------------

_THREE_GENERATIONS = PedigreeSpec(
    recorded_sex={},
    parents_of={
        "FATHER": {"father": "GRANDFATHER", "mother": "GRANDMOTHER"},
        "CHILD": {"father": "FATHER", "mother": "MOTHER"},
    },
)


def _three_generations(seed: int) -> dict[str, list[tuple[int, int]]]:
    rng = random.Random(seed)
    grandfather, grandmother, mother = founder(rng), founder(rng), founder(rng)
    father = child(rng, grandfather, grandmother)
    return {
        "GRANDFATHER": grandfather,
        "GRANDMOTHER": grandmother,
        "FATHER": father,
        "MOTHER": mother,
        "CHILD": child(rng, father, mother),
    }


def _pair(report: SampleIntegrityReport, a: str, b: str) -> RelatednessCheck:
    [check] = [c for c in report.relatedness_checks if {c.sample_a, c.sample_b} == {a, b}]
    return check


def _evaluate(autosomal: dict[str, list[tuple[int, int]]], spec: PedigreeSpec) -> SampleIntegrityReport:
    return evaluate_sample_integrity(autosomal, {}, spec, profile=_WGS)


def _statuses(report: SampleIntegrityReport) -> set[str]:
    """The statuses of the relatedness checks: these families hold no chrX to read a sex from."""
    return {check.status for check in report.relatedness_checks}


def test_a_grandparent_and_grandchild_are_compared_as_second_degree_and_listed() -> None:
    report = _evaluate(_three_generations(61), _THREE_GENERATIONS)

    for grandparent in ("GRANDFATHER", "GRANDMOTHER"):
        check = _pair(report, "CHILD", grandparent)
        assert (check.expected_relationship, check.inferred_relationship, check.status) == (
            "second-degree", "second-degree", "pass",
        )
        assert check.message.startswith("Consistent with second-degree relatives — looks second-degree (kinship 0.1")
    assert not any("Unexpected relatedness" in check.message for check in report.relatedness_checks)
    # The grandparents and the mother married into the family: unrelated as expected, not listed.
    assert {(c.sample_a, c.sample_b) for c in report.relatedness_checks} == {
        ("CHILD", "FATHER"), ("CHILD", "MOTHER"), ("FATHER", "MOTHER"), ("GRANDFATHER", "GRANDMOTHER"),
        ("FATHER", "GRANDFATHER"), ("FATHER", "GRANDMOTHER"), ("CHILD", "GRANDFATHER"), ("CHILD", "GRANDMOTHER"),
    }
    assert _statuses(report) == {"pass"}


def test_the_line_holds_through_a_parent_without_genotypes() -> None:
    autosomal = _three_generations(62)
    del autosomal["FATHER"]

    report = _evaluate(autosomal, _THREE_GENERATIONS)

    assert _pair(report, "CHILD", "GRANDFATHER").status == "pass"
    assert _pair(report, "CHILD", "GRANDFATHER").expected_relationship == "second-degree"


def test_another_person_in_a_grandparents_place_fails_where_the_parent_between_has_no_genotypes() -> None:
    autosomal = _three_generations(63)
    del autosomal["FATHER"]
    autosomal["GRANDFATHER"] = founder(random.Random(64))

    report = _evaluate(autosomal, _THREE_GENERATIONS)

    wrong = _pair(report, "CHILD", "GRANDFATHER")
    assert (wrong.expected_relationship, wrong.inferred_relationship, wrong.status) == (
        "second-degree", "unrelated", "fail",
    )
    assert wrong.message.startswith(f"{_SECOND} unrelated (kinship ")
    assert wrong.message.endswith("— possible sample swap or wrong pedigree.")
    assert report.overall_status == "fail"


def test_a_grandparent_the_pedigree_does_not_record_still_warns_as_unexpected() -> None:
    autosomal = _three_generations(65)
    del autosomal["FATHER"]
    spec = PedigreeSpec(recorded_sex={}, parents_of={"CHILD": {"mother": "MOTHER"}})

    unrecorded = _pair(_evaluate(autosomal, spec), "CHILD", "GRANDFATHER")

    assert (unrecorded.expected_relationship, unrecorded.status) == ("unrelated", "warn")
    assert unrecorded.message.startswith("Unexpected relatedness — looks second-degree (")


def test_a_relative_beyond_the_third_degree_is_compared_as_distant_and_listed() -> None:
    # CHILD and the child of CHILD's first cousin, the members between them without genotypes.
    spec = PedigreeSpec(
        recorded_sex={},
        parents_of={
            "FATHER": {"father": "GRANDFATHER", "mother": "GRANDMOTHER"},
            "AUNT": {"father": "GRANDFATHER", "mother": "GRANDMOTHER"},
            "CHILD": {"father": "FATHER", "mother": "MOTHER"},
            "COUSIN": {"mother": "AUNT"},
            "COUSINS_CHILD": {"mother": "COUSIN"},
        },
    )
    rng = random.Random(71)
    n = 20_000
    grandparents = founder(rng, n), founder(rng, n)
    father, aunt = child(rng, *grandparents), child(rng, *grandparents)
    cousin = child(rng, founder(rng, n), aunt)
    autosomal = {"CHILD": child(rng, father, founder(rng, n)), "COUSINS_CHILD": child(rng, founder(rng, n), cousin)}

    distant = _pair(_evaluate(autosomal, spec), "CHILD", "COUSINS_CHILD")

    assert (distant.expected_relationship, distant.status) == ("distant", "pass")
    assert distant.inferred_relationship in ("third-degree", "unrelated")
    assert distant.message.startswith("Consistent with relatives beyond the third degree — looks ")


# --- Parents the pedigree records as relatives --------------------------------

_COUSIN_PARENTS = PedigreeSpec(
    recorded_sex={},
    parents_of={
        "BROTHER": {"father": "ANCESTOR1", "mother": "ANCESTOR2"},
        "SISTER": {"father": "ANCESTOR1", "mother": "ANCESTOR2"},
        "FATHER1": {"father": "BROTHER"},
        "MOTHER": {"mother": "SISTER"},
        "CHILD": {"father": "FATHER1", "mother": "MOTHER"},
    },
)


def test_parents_recorded_as_cousins_are_compared_as_third_degree() -> None:
    rng = random.Random(66)
    n = 20_000
    ancestors = founder(rng, n), founder(rng, n)
    brother, sister = child(rng, *ancestors), child(rng, *ancestors)
    father, mother = child(rng, brother, founder(rng, n)), child(rng, founder(rng, n), sister)

    report = _evaluate({"FATHER1": father, "MOTHER": mother, "CHILD": child(rng, father, mother)}, _COUSIN_PARENTS)

    parents = _pair(report, "FATHER1", "MOTHER")
    assert (parents.expected_relationship, parents.inferred_relationship, parents.status) == (
        "third-degree", "third-degree", "pass",
    )
    assert parents.message.startswith("Consistent with third-degree relatives — looks third-degree (")


def test_parents_recorded_as_relatives_are_no_unrelated_baseline_for_the_parent_child_cut() -> None:
    # Recorded as cousins, the two read unrelated: a warning, since a true third-degree pair
    # can. Their IBS0 is not the family's unrelated baseline, so the fixed cut applies.
    rng = random.Random(67)
    father, mother = founder(rng), founder(rng)

    report = _evaluate({"FATHER1": father, "MOTHER": mother, "CHILD": child(rng, father, mother)}, _COUSIN_PARENTS)

    parents = _pair(report, "FATHER1", "MOTHER")
    assert (parents.expected_relationship, parents.inferred_relationship, parents.status) == (
        "third-degree", "unrelated", "warn",
    )
    assert parents.message.startswith(f"{_THIRD} unrelated (")
    assert "(parent-child below 0.80%)" in _pair(report, "CHILD", "FATHER1").message
    # Parents the pedigree expects unrelated are the baseline.
    trio = PedigreeSpec(recorded_sex={}, parents_of={"CHILD": _COUSIN_PARENTS.parents_of["CHILD"]})
    unrelated = _evaluate({"FATHER1": father, "MOTHER": mother, "CHILD": child(rng, father, mother)}, trio)
    assert "an eighth of the parents'" in _pair(unrelated, "CHILD", "FATHER1").message
    assert _pair(unrelated, "FATHER1", "MOTHER").message.startswith("Parents are unrelated — no consanguinity (")


# --- A member joined by a link of unknown degree ------------------------------

_LINKED_INDEX = PedigreeSpec(
    recorded_sex={},
    parents_of={"CHILD": {"father": "FATHER1", "mother": "MOTHER"}},
    relatives=[("INDEX", "MOTHER")],
)


def _family_with_index(seed: int, *, index_is_the_mothers_sibling: bool) -> dict[str, list[tuple[int, int]]]:
    rng = random.Random(seed)
    grandparents = founder(rng), founder(rng)
    father, mother = founder(rng), child(rng, *grandparents)
    index = child(rng, *grandparents) if index_is_the_mothers_sibling else founder(rng)
    return {"FATHER1": father, "MOTHER": mother, "CHILD": child(rng, father, mother), "INDEX": index}


def test_a_linked_member_who_is_a_close_relative_passes_and_is_no_surprise_to_the_child() -> None:
    report = _evaluate(_family_with_index(68, index_is_the_mothers_sibling=True), _LINKED_INDEX)

    linked = _pair(report, "INDEX", "MOTHER")
    assert (linked.expected_relationship, linked.inferred_relationship, linked.status) == ("relative", "sibling", "pass")
    assert linked.message.startswith("Consistent with relatives of unknown degree — looks sibling (")
    # The mother's child is the index's niece or nephew: related through the link, as listed.
    through = _pair(report, "CHILD", "INDEX")
    assert (through.expected_relationship, through.inferred_relationship, through.status) == (
        "possibly-related", "second-degree", "pass",
    )
    assert through.message.startswith(f"{_LINKED}, no relationship expected — looks second-degree (")
    # The father and the index: expected unrelated, read unrelated, not listed.
    assert not [c for c in report.relatedness_checks if {c.sample_a, c.sample_b} == {"FATHER1", "INDEX"}]
    assert _statuses(report) == {"pass"}


def test_a_linked_member_who_reads_unrelated_warns() -> None:
    report = _evaluate(_family_with_index(69, index_is_the_mothers_sibling=False), _LINKED_INDEX)

    linked = _pair(report, "INDEX", "MOTHER")
    assert (linked.expected_relationship, linked.inferred_relationship, linked.status) == ("relative", "unrelated", "warn")
    assert linked.message.startswith(f"{_UNKNOWN} unrelated (")
    assert linked.message.endswith("— a distant relative, or a possible sample swap.")
    assert _pair(report, "CHILD", "INDEX").status == "pass"
    assert _statuses(report) == {"pass", "warn"}


def test_a_linked_member_who_is_a_duplicate_of_a_family_member_fails() -> None:
    autosomal = _family_with_index(70, index_is_the_mothers_sibling=True)
    autosomal["INDEX"] = autosomal["CHILD"]

    report = _evaluate(autosomal, _LINKED_INDEX)

    duplicate = _pair(report, "CHILD", "INDEX")
    assert (duplicate.expected_relationship, duplicate.inferred_relationship, duplicate.status) == (
        "possibly-related", "duplicate", "fail",
    )
    assert duplicate.message.startswith(f"{_LINKED} but genotypes look duplicate (")


def test_two_relatives_linked_to_the_mother_who_are_siblings_are_no_recorded_unrelated_pair() -> None:
    rng = random.Random(72)
    grandparents = founder(rng), founder(rng)
    father, mother = founder(rng), child(rng, *grandparents)
    autosomal = {
        "FATHER1": father,
        "MOTHER": mother,
        "CHILD": child(rng, father, mother),
        "INDEX1": child(rng, *grandparents),
        "INDEX2": child(rng, *grandparents),
    }
    spec = PedigreeSpec(
        recorded_sex={},
        parents_of={"CHILD": {"father": "FATHER1", "mother": "MOTHER"}},
        relatives=[("INDEX1", "MOTHER"), ("INDEX2", "MOTHER")],
    )

    report = _evaluate(autosomal, spec)

    between = _pair(report, "INDEX1", "INDEX2")
    assert (between.expected_relationship, between.inferred_relationship, between.status) == (
        "possibly-related", "sibling", "pass",
    )
    assert _statuses(report) == {"pass"}


def test_two_members_joined_only_by_a_link_are_a_family_and_no_couple() -> None:
    # A couple is expected unrelated, and its summary says so: not what a link records.
    roles = {"PROBAND": "proband", "RELATIVE": "relative"}

    def application(related: list[tuple[str, str]]) -> str:
        return resolve_application(analysis_types=(), roles=roles, parents_of={}, related=related, person_count=2)

    assert application([("PROBAND", "RELATIVE")]) == "unknown"
    assert application([]) == "couple"


# --- The sign-out gate --------------------------------------------------------

_NO_SITES = "Too few shared sites to assess relatedness (kinship 0.000, IBS0 0.00%, 0 sites)."


def _qc(**checks: object) -> SnapshotSampleQc:
    return built(SnapshotSampleQc, sample_qc(**checks))


def _unread(expected: str) -> dict[str, object]:
    return relatedness_check(
        "CHILD", "RELATIVE", expected_relationship=expected, inferred_relationship="indeterminate",
        informative_sites=0, status="warn", message=_NO_SITES,
    )


@pytest.mark.parametrize(
    ("expected", "gates"),
    [
        ("second-degree", True),
        ("third-degree", True),
        ("relative", True),
        # The pedigree asserts nothing of these, so nothing went unverified.
        ("distant", False),
        ("possibly-related", False),
        ("unrelated", False),
    ],
)
def test_a_recorded_relationship_that_could_not_be_read_gates_the_sign_out(expected: str, gates: bool) -> None:
    reasons = sgm._unverifiable_swap_checks(_qc(relatedness_checks=[_unread(expected)]))

    assert reasons == (
        ["Samples CHILD and RELATIVE: too few shared sites to assess relatedness (kinship 0.000, IBS0 0.00%, 0 sites)."]
        if gates
        else []
    )


@pytest.mark.parametrize(
    ("expected", "anchors"),
    [
        ("parent-child", True),
        ("sibling", True),
        ("second-degree", True),
        ("same-individual", True),
        # A true pair of these can read as unrelated: its reading does not say who the sample is.
        ("third-degree", False),
        ("relative", False),
        ("distant", False),
        ("possibly-related", False),
    ],
)
def test_only_a_relationship_an_unrelated_person_fails_covers_a_sample_whose_sex_is_unread(
    expected: str, anchors: bool
) -> None:
    qc = _qc(
        relatedness_checks=[relatedness_check("CHILD", "RELATIVE", expected_relationship=expected)],
        sex_checks=[sex_check("RELATIVE", inferred_sex="indeterminate", status="skip")],
    )

    assert sgm._unverifiable_swap_checks(qc) == (
        []
        if anchors
        else ["Sample RELATIVE: sex/identity could not be verified, and no relatedness check anchors this sample."]
    )
