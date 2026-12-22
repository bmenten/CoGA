"""The relationship the recorded pedigree expects of each pair of samples
(``pedigree_relationships``): derived from the recorded parents per person, by pedigree kinship."""

from __future__ import annotations

import random

import pytest

from backend.app.services.pedigree_relationships import pair_key, pedigree_relationships


def _parents(**children: tuple[str, ...]) -> dict[str, dict[str, str]]:
    """``CHILD=("FATHER", "MOTHER")`` as the pedigree's parents per child; an empty name is a
    parent not recorded."""
    return {
        child: {role: parent for role, parent in zip(("father", "mother"), parents) if parent}
        for child, parents in children.items()
    }


# Four generations around CHILD. GREAT_GF and GREAT_GM have GRANDFATHER and GREAT_UNCLE.
# GRANDFATHER has FATHER and AUNT with GRANDMOTHER, and HALF_AUNT with SECOND_WIFE. FATHER has
# CHILD and SIB with MOTHER, and HALF_SIB with FORMER_PARTNER. AUNT has COUSIN with UNCLE_IN_LAW,
# and COUSIN has COUSINS_CHILD with COUSINS_PARTNER.
_FOUR_GENERATIONS = _parents(
    GRANDFATHER=("GREAT_GF", "GREAT_GM"),
    GREAT_UNCLE=("GREAT_GF", "GREAT_GM"),
    FATHER=("GRANDFATHER", "GRANDMOTHER"),
    AUNT=("GRANDFATHER", "GRANDMOTHER"),
    HALF_AUNT=("GRANDFATHER", "SECOND_WIFE"),
    CHILD=("FATHER", "MOTHER"),
    SIB=("FATHER", "MOTHER"),
    HALF_SIB=("FATHER", "FORMER_PARTNER"),
    COUSIN=("UNCLE_IN_LAW", "AUNT"),
    COUSINS_CHILD=("COUSINS_PARTNER", "COUSIN"),
)


@pytest.mark.parametrize(
    ("relative", "kind"),
    [
        ("FATHER", "parent-child"),
        ("MOTHER", "parent-child"),
        ("SIB", "sibling"),
        # Second degree: a quarter of the genome shared.
        ("GRANDFATHER", "second-degree"),
        ("GRANDMOTHER", "second-degree"),
        ("HALF_SIB", "second-degree"),
        ("AUNT", "second-degree"),
        # Third degree: an eighth.
        ("GREAT_GF", "third-degree"),
        ("GREAT_GM", "third-degree"),
        ("COUSIN", "third-degree"),
        ("HALF_AUNT", "third-degree"),
        ("GREAT_UNCLE", "third-degree"),
        # Beyond the third degree.
        ("COUSINS_CHILD", "distant"),
        # Married into the family: no common recorded ancestor, so expected unrelated.
        ("UNCLE_IN_LAW", None),
        ("SECOND_WIFE", None),
        ("FORMER_PARTNER", None),
        ("COUSINS_PARTNER", None),
    ],
)
def test_each_relative_of_a_child_is_expected_by_its_degree(relative: str, kind: str | None) -> None:
    expected = pedigree_relationships(_FOUR_GENERATIONS, [], []).expected

    assert expected.get(pair_key("CHILD", relative)) == kind


def test_the_two_parents_of_a_child_are_the_co_parents_and_expected_unrelated() -> None:
    pedigree = pedigree_relationships(_FOUR_GENERATIONS, [], [])

    assert pedigree.coparents == {
        ("GREAT_GF", "GREAT_GM"),
        ("GRANDFATHER", "GRANDMOTHER"),
        ("GRANDFATHER", "SECOND_WIFE"),
        ("FATHER", "MOTHER"),
        ("FATHER", "FORMER_PARTNER"),
        ("AUNT", "UNCLE_IN_LAW"),
        ("COUSIN", "COUSINS_PARTNER"),
    }
    assert pedigree.coparents.isdisjoint(pedigree.expected)


def test_double_first_cousins_come_out_second_degree() -> None:
    # Two brothers have a child each with two sisters: the cousins share all four grandparents,
    # a quarter of the genome like half-siblings.
    parents = _parents(
        BROTHER1=("GF1", "GM1"),
        BROTHER2=("GF1", "GM1"),
        SISTER1=("GF2", "GM2"),
        SISTER2=("GF2", "GM2"),
        COUSIN1=("BROTHER1", "SISTER1"),
        COUSIN2=("BROTHER2", "SISTER2"),
    )

    assert pedigree_relationships(parents, [], []).expected[("COUSIN1", "COUSIN2")] == "second-degree"


def test_children_sharing_their_only_recorded_parent_are_siblings_and_their_children_cousins() -> None:
    parents = _parents(
        SISTER1=("", "GRANDMOTHER"),
        SISTER2=("", "GRANDMOTHER"),
        COUSIN1=("", "SISTER1"),
        COUSIN2=("", "SISTER2"),
    )
    expected = pedigree_relationships(parents, [], []).expected

    assert expected[("SISTER1", "SISTER2")] == "sibling"
    assert expected[("COUSIN1", "SISTER2")] == "second-degree"
    assert expected[("COUSIN1", "COUSIN2")] == "third-degree"


@pytest.mark.parametrize(
    "ancestors",
    [
        {},
        {"FATHER1": ("GRANDFATHER", "")},
        {"MOTHER": ("GRANDFATHER", "")},
        {"FATHER1": ("GRANDFATHER", ""), "MOTHER": ("", "GRANDMOTHER"), "GRANDMOTHER": ("", "ANCESTOR")},
    ],
)
def test_full_siblings_on_one_shared_parent_are_read_alike_whatever_other_ancestors_are_recorded(
    ancestors: dict[str, tuple[str, str]],
) -> None:
    # SIBLING1 records the mother alone and SIBLING2 both parents: full siblings, so each is an
    # aunt or uncle of the other's child and the two children are cousins, also where the
    # father's or the mother's own ancestors are recorded.
    parents = _parents(
        SIBLING1=("", "MOTHER"),
        SIBLING2=("FATHER1", "MOTHER"),
        NIECE=("", "SIBLING1"),
        COUSIN=("", "SIBLING2"),
        **ancestors,
    )
    expected = pedigree_relationships(parents, [], []).expected

    assert expected[("SIBLING1", "SIBLING2")] == "sibling"
    assert expected[("NIECE", "SIBLING2")] == "second-degree"
    assert expected[("COUSIN", "SIBLING1")] == "second-degree"
    assert expected[("COUSIN", "NIECE")] == "third-degree"
    # The father SIBLING2 alone records stays SIBLING2's alone.
    assert ("FATHER1", "SIBLING1") not in expected
    assert expected[("FATHER1", "SIBLING2")] == "parent-child"


def _random_pedigree(rng: random.Random) -> dict[str, dict[str, str]]:
    """An acyclic pedigree of up to twelve people: each records no parent, one or two, among
    the people before it."""
    people = [f"MEMBER{index}" for index in range(rng.randint(4, 12))]
    parents: dict[str, dict[str, str]] = {}
    for index, person in enumerate(people[2:], start=2):
        recorded = rng.sample(people[:index], rng.choice([0, 1, 2, 2]))
        if recorded:
            parents[person] = dict(zip(rng.sample(["father", "mother"], 2), recorded))
    return parents


def test_recording_a_founders_own_ancestors_changes_nothing_between_the_others() -> None:
    # What the pedigree expects of two members does not depend on how far back the ancestors of
    # a third are recorded.
    rng = random.Random(20261222)
    for _ in range(300):
        parents = _random_pedigree(rng)
        members = {*parents, *(parent for recorded in parents.values() for parent in recorded.values())}
        extended = dict(parents)
        for founder in sorted(members - parents.keys()):
            if rng.random() < 0.5:
                extended[founder] = {"father": f"ANCESTOR-{founder}"}
                extended[f"ANCESTOR-{founder}"] = {"mother": f"ANCESTRESS-{founder}"}

        expected = pedigree_relationships(parents, [], []).expected
        with_ancestors = pedigree_relationships(extended, [], []).expected

        assert {pair: kind for pair, kind in with_ancestors.items() if set(pair) <= members} == expected, parents


def test_the_lines_of_half_siblings_whose_other_parents_are_related_add_up() -> None:
    # CHILD1 and CHILD2 share FATHER1 and their mothers are sisters: closer than half-siblings,
    # which stays second degree, and their children are as close as first cousins.
    parents = _parents(
        SISTER1=("GRANDFATHER", "GRANDMOTHER"),
        SISTER2=("GRANDFATHER", "GRANDMOTHER"),
        CHILD1=("FATHER1", "SISTER1"),
        CHILD2=("FATHER1", "SISTER2"),
        GRANDCHILD1=("PARTNER1", "CHILD1"),
        GRANDCHILD2=("PARTNER2", "CHILD2"),
    )
    expected = pedigree_relationships(parents, [], []).expected

    assert expected[("CHILD1", "CHILD2")] == "second-degree"
    assert expected[("GRANDCHILD1", "GRANDCHILD2")] == "third-degree"
    # The children of plain half-siblings are beyond the third degree.
    plain = pedigree_relationships({**parents, "SISTER2": {}}, [], []).expected
    assert plain[("GRANDCHILD1", "GRANDCHILD2")] == "distant"


def test_a_parent_who_shares_a_parent_with_their_child_is_that_childs_parent_by_both_lines() -> None:
    # GRANDFATHER is the father of MOTHER and of her CHILD: the two are parent and child, and
    # share a father. MOTHER is closer to her grandchild than a grandmother by one line.
    parents = _parents(
        MOTHER=("GRANDFATHER", "GRANDMOTHER"),
        CHILD=("GRANDFATHER", "MOTHER"),
        GRANDCHILD=("PARTNER", "CHILD"),
        GREAT_GRANDCHILD=("PARTNER2", "GRANDCHILD"),
    )
    expected = pedigree_relationships(parents, [], []).expected

    assert expected[("CHILD", "MOTHER")] == "parent-child"
    assert expected[("GRANDCHILD", "MOTHER")] == "second-degree"
    # A great-grandmother by one line is third degree: both lines together make it second.
    assert expected[("GREAT_GRANDCHILD", "MOTHER")] == "second-degree"


def test_a_parent_and_child_who_share_their_one_other_recorded_parent_are_no_siblings() -> None:
    # MOTHER records GRANDFATHER alone, and he is the father of her CHILD too. The two are parent
    # and child by both lines (kinship 3/8), not siblings with a further parent in common (1/2):
    # DESCENDANT, who comes from MOTHER through CHILD and through her other child SIBLING, is
    # her relative of the third degree (5/64), not of the second (6/64).
    parents = _parents(
        MOTHER=("GRANDFATHER", ""),
        CHILD=("GRANDFATHER", "MOTHER"),
        SIBLING=("PARTNER1", "MOTHER"),
        GRANDCHILD1=("PARTNER2", "CHILD"),
        GRANDCHILD2=("PARTNER3", "SIBLING"),
        BOTH_LINES=("GRANDCHILD2", "GRANDCHILD1"),
        DESCENDANT=("PARTNER4", "BOTH_LINES"),
    )
    expected = pedigree_relationships(parents, [], []).expected

    assert expected[("CHILD", "MOTHER")] == "parent-child"
    assert expected[("DESCENDANT", "MOTHER")] == "third-degree"


def test_related_parents_are_expected_by_their_degree_and_are_no_unrelated_co_parents() -> None:
    # FATHER1 and MOTHER are first cousins: their parents are brother and sister.
    parents = _parents(
        BROTHER=("ANCESTOR1", "ANCESTOR2"),
        SISTER=("ANCESTOR1", "ANCESTOR2"),
        FATHER1=("BROTHER", "BROTHERS_WIFE"),
        MOTHER=("SISTERS_HUSBAND", "SISTER"),
        CHILD=("FATHER1", "MOTHER"),
    )
    pedigree = pedigree_relationships(parents, [], [])

    assert pedigree.expected[("FATHER1", "MOTHER")] == "third-degree"
    assert ("FATHER1", "MOTHER") in pedigree.coparents
    # BROTHER is the child's grandfather and, through MOTHER, a great-uncle too: a kinship
    # above a grandparent's, which stays second degree and is never held for a first degree.
    assert pedigree.expected[("BROTHER", "CHILD")] == "second-degree"
    assert pedigree.expected[("ANCESTOR1", "CHILD")] == "second-degree"


def test_what_holds_between_two_people_holds_for_every_pair_of_their_samples() -> None:
    parents = _parents(MOTHER=("", "GRANDMOTHER"), CHILD=("", "MOTHER2"))
    same_individual = [("MOTHER", "MOTHER2"), ("GRANDMOTHER", "GRANDMOTHER2"), ("CHILD", "CHILD2")]
    expected = pedigree_relationships(parents, [], same_individual).expected

    # MOTHER records her mother and MOTHER2 her child: one person, so the line is unbroken.
    for grandmother in ("GRANDMOTHER", "GRANDMOTHER2"):
        for child in ("CHILD", "CHILD2"):
            assert expected[pair_key(grandmother, child)] == "second-degree"
        for mother in ("MOTHER", "MOTHER2"):
            assert expected[pair_key(grandmother, mother)] == "parent-child"
    assert expected[("CHILD", "CHILD2")] == "same-individual"
    assert expected[("MOTHER", "MOTHER2")] == "same-individual"


def test_two_samples_of_one_child_that_each_record_a_parent_without_a_role_keep_both_parents() -> None:
    parents = {"CHILD": {"parent": "PARENT1"}, "CHILD2": {"parent": "PARENT2"}}
    pedigree = pedigree_relationships(parents, [], [("CHILD", "CHILD2")])

    for child in ("CHILD", "CHILD2"):
        for parent in ("PARENT1", "PARENT2"):
            assert pedigree.expected[pair_key(child, parent)] == "parent-child"
    assert pedigree.coparents == {("PARENT1", "PARENT2")}


_PGT_FAMILY = _parents(MOTHER=("GRANDFATHER", ""), EMB1=("FATHER1", "MOTHER"), EMB2=("FATHER1", "MOTHER"))


def test_a_link_of_unknown_degree_expects_a_relative_and_relates_the_blood_relatives_of_both_sides() -> None:
    expected = pedigree_relationships(_PGT_FAMILY, [("INDEX", "MOTHER")], []).expected

    assert expected[("INDEX", "MOTHER")] == "relative"
    # The mother's blood relatives may be the index's: nothing is expected of them.
    assert expected[("EMB1", "INDEX")] == "possibly-related"
    assert expected[("EMB2", "INDEX")] == "possibly-related"
    assert expected[("GRANDFATHER", "INDEX")] == "possibly-related"
    # The father is no blood relative of the mother: he and the index stay expected unrelated.
    assert ("FATHER1", "INDEX") not in expected


def test_a_relative_linked_to_both_parents_leaves_them_expected_unrelated() -> None:
    pedigree = pedigree_relationships(_PGT_FAMILY, [("INDEX", "MOTHER"), ("FATHER1", "INDEX")], [])

    assert pedigree.expected[("FATHER1", "INDEX")] == "relative"
    assert ("FATHER1", "MOTHER") not in pedigree.expected
    assert ("FATHER1", "MOTHER") in pedigree.coparents
    # The link reaches the blood relatives of its two ends and no further: the father and the
    # mother's father stay expected unrelated.
    assert ("FATHER1", "GRANDFATHER") not in pedigree.expected


def test_two_relatives_linked_to_one_member_are_possibly_related_to_each_other() -> None:
    # Both are the mother's relatives, on the same side of her family or not: the pedigree
    # expects neither a relationship between them nor its absence.
    links = [("INDEX1", "MOTHER"), ("INDEX2", "MOTHER")]
    expected = pedigree_relationships(_PGT_FAMILY, links, []).expected

    assert expected[("INDEX1", "MOTHER")] == expected[("INDEX2", "MOTHER")] == "relative"
    assert expected[("INDEX1", "INDEX2")] == "possibly-related"
    assert ("FATHER1", "INDEX1") not in expected
    # What the recorded parents say of the two stands.
    sisters = _parents(INDEX1=("", "ANCESTOR"), INDEX2=("", "ANCESTOR"))
    assert pedigree_relationships({**_PGT_FAMILY, **sisters}, links, []).expected[("INDEX1", "INDEX2")] == "sibling"


def test_a_parent_linked_to_the_other_parents_family_leaves_the_parents_expected_unrelated() -> None:
    # The father is a relative of the mother's father: the couple may be related, which is what
    # their consanguinity check reads. It stays an expectation of unrelated, so it warns.
    pedigree = pedigree_relationships(_PGT_FAMILY, [("FATHER1", "GRANDFATHER")], [])

    assert pedigree.expected[("FATHER1", "GRANDFATHER")] == "relative"
    assert ("FATHER1", "MOTHER") not in pedigree.expected
    assert ("FATHER1", "MOTHER") in pedigree.coparents
    # What the recorded parents say of a pair stands beside the link, and no pair is of one person.
    assert pedigree.expected[("EMB1", "FATHER1")] == "parent-child"
    assert pedigree.expected[("EMB1", "EMB2")] == "sibling"
    assert all(one != other for one, other in pedigree.expected)


def test_the_recorded_parents_decide_where_a_link_names_the_same_two_members() -> None:
    plain = pedigree_relationships(_PGT_FAMILY, [], []).expected
    linked = pedigree_relationships(_PGT_FAMILY, [("EMB1", "GRANDFATHER")], []).expected

    assert linked[("EMB1", "GRANDFATHER")] == "second-degree"
    # The link adds nothing: no pair is related through it.
    assert linked == plain


def test_a_link_is_read_per_person() -> None:
    # The link names the second sample of each: it holds for the two people.
    expected = pedigree_relationships(
        _PGT_FAMILY, [("INDEX2", "MOTHER2")], [("INDEX", "INDEX2"), ("MOTHER", "MOTHER2")]
    ).expected

    for index in ("INDEX", "INDEX2"):
        for mother in ("MOTHER", "MOTHER2"):
            assert expected[pair_key(index, mother)] == "relative"
        assert expected[pair_key("EMB1", index)] == "possibly-related"
    # A link between two samples of one person says nothing more than that they are one.
    alone = pedigree_relationships({}, [("INDEX", "INDEX2")], [("INDEX", "INDEX2")]).expected
    assert alone == {("INDEX", "INDEX2"): "same-individual"}
