"""What the carrier summary is compared against (``variant_carrier_state``), on fakes of
ClickHouse and Postgres: each family's desired state from the assembly's rows in Postgres, the
generations the summary holds, and the comparison kept while its fingerprint holds. Each input
moving the fingerprint is shown on real stores in
``integration/test_variant_carrier_fingerprint_clickhouse.py``.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.services import variant_carrier_state as state
from backend.app.services.variant_carrier_state import (
    CarrierSummaryInconsistent,
    FamilyCarrierState,
    Generation,
)

_STATE = FamilyCarrierState(
    projects=("p1", "p2"),
    shown_samples=("MOTHER", "PROBAND"),
    shared_samples=("MOTHER",),
    data_version="3:99",
)
_APPLIED = Generation(generation=42, state=_STATE, source_project="p1")
_RECORD = ("f1", 42, ["p1", "p2"], ["MOTHER", "PROBAND"], ["MOTHER"], [], [], "p1", "3:99")


class _ClickHouse:
    """Records each statement; answers from ``answers`` (a text it holds -> rows): the first
    that matches, used once."""

    def __init__(self) -> None:
        self.answers: list[tuple[str, Any]] = []
        self.statements: list[str] = []

    async def execute(self, query: str, params: Any = None, *, retry: bool = True) -> Any:
        flat = " ".join(query.split())
        self.statements.append(flat)
        for index, (text_part, rows) in enumerate(self.answers):
            if text_part in flat:
                del self.answers[index]
                return rows
        return []


@pytest.fixture
def clickhouse(monkeypatch: pytest.MonkeyPatch) -> _ClickHouse:
    fake = _ClickHouse()
    monkeypatch.setattr(state, "execute_clickhouse", fake.execute)
    return fake


class _Session:
    """A Postgres session answering the ``inputs`` statements: the digest alone, or the digest
    with the rows as arrays. Records each statement."""

    def __init__(self, digest: str, inputs: list[tuple[str, str, str]]) -> None:
        self.digest = digest
        self.inputs = inputs
        self.statements: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: Any = None) -> Any:
        flat = " ".join(str(statement).split())
        self.statements.append((flat, dict(params or {})))
        digest, inputs = self.digest, self.inputs
        row = (digest, [k for k, _, _ in inputs], [a for _, a, _ in inputs], [b for _, _, b in inputs])

        class _Result:
            def one(self) -> Any:
                return row

            def scalar_one(self) -> Any:
                return digest

            def all(self) -> Any:
                return [(a, b) for k, a, b in inputs if k == "same_individual"]

        return _Result()


# --- desired --------------------------------------------------------------------------------


def test_a_familys_state_is_its_projects_on_the_assembly_its_shown_members_and_those_shown_twice() -> None:
    inputs = [
        ("project", "f1", "p2"),
        ("project", "f1", "p1"),
        ("project", "f2", "p1"),
        ("member", "f1", "PROBAND"),
        ("member", "f1", "MOTHER"),
        ("member", "f2", "MOTHER"),
    ]
    assert state._desired_from(inputs) == {
        "f1": (("p1", "p2"), ("MOTHER", "PROBAND"), ("MOTHER",), ()),
        "f2": (("p1",), ("MOTHER",), ("MOTHER",), ()),
    }


def test_a_family_without_shown_members_is_its_projects_alone() -> None:
    assert state._desired_from([("project", "f1", "p1")]) == {"f1": (("p1",), (), (), ())}


def test_a_person_sampled_twice_is_one_carrier_in_and_across_families() -> None:
    # f1 links MOTHER2 to MOTHER; f2 shows MOTHER2 alone. The person is MOTHER in both, and
    # shown by both families.
    inputs = [
        ("project", "f1", "p1"),
        ("project", "f2", "p1"),
        ("member", "f1", "MOTHER"),
        ("member", "f1", "MOTHER2"),
        ("member", "f1", "PROBAND"),
        ("member", "f2", "MOTHER2"),
        ("same_individual", "MOTHER2", "MOTHER"),
    ]
    assert state._desired_from(inputs) == {
        "f1": (("p1",), ("MOTHER", "MOTHER2", "PROBAND"), ("MOTHER",), (("MOTHER2", "MOTHER"),)),
        "f2": (("p1",), ("MOTHER2",), ("MOTHER",), (("MOTHER2", "MOTHER"),)),
    }


def test_the_desired_states_are_read_in_one_statement_and_filtered_to_the_families_asked_for() -> None:
    session = _Session("d", [("project", "f1", "p1"), ("project", "f2", "p1"), ("member", "f2", "PROBAND")])
    assert asyncio.run(state._desired_states(session, "a1", ["f2", "f3"])) == {"f2": (("p1",), ("PROBAND",), (), ())}
    ((statement, params),) = session.statements
    assert "p.assembly_id = CAST(:assembly_id AS uuid)" in statement
    assert "fr.relationship_type = :same_individual" in statement
    assert params == {"assembly_id": "a1", "same_individual": "same_individual"}


def test_the_same_individual_links_are_those_the_states_read() -> None:
    session = _Session("d", [("member", "f1", "M"), ("same_individual", "M2", "M")])
    assert asyncio.run(state.same_individual_links(session, "a1")) == [("M2", "M")]
    assert "WHERE kind = 'same_individual'" in session.statements[0][0]


def test_the_data_versions_are_count_and_sum_of_each_familys_tokens(clickhouse: _ClickHouse) -> None:
    clickhouse.answers = [("family_data_version", [("f1", 3, 99), ("f2", 1, 7)])]
    assert asyncio.run(state._data_versions("GRCh38", ["f1", "f2"])) == {"f1": "3:99", "f2": "1:7"}
    assert "WHERE family_guid IN %(families)s" in clickhouse.statements[0]
    assert asyncio.run(state._data_versions("GRCh38", [])) == {}


# --- applied --------------------------------------------------------------------------------


def test_markers_are_read_by_family_from_the_head_of_the_table(clickhouse: _ClickHouse) -> None:
    clickhouse.answers = [("HAVING n != 0", [("f1", 42, 1), ("f2", 7, -1)])]
    assert asyncio.run(state.applied_generations("GRCh38", ["f1", "f2"])) == {"f1": {42: 1}, "f2": {7: -1}}
    assert "WHERE c.xpos = 0 AND c.key = 0 AND c.family_guid IN %(families)s GROUP BY" in clickhouse.statements[0]
    assert asyncio.run(state.applied_generations("GRCh38", [])) == {}


def test_markers_that_sum_to_more_than_one_generation_are_inconsistent(clickhouse: _ClickHouse) -> None:
    clickhouse.answers = [("HAVING n != 0", [("f1", 1, 1), ("f1", 2, 1)])]
    with pytest.raises(CarrierSummaryInconsistent):
        asyncio.run(state.applied_contributions("GRCh38", ["f1"]))


def test_a_marker_without_its_record_is_inconsistent(clickhouse: _ClickHouse) -> None:
    clickhouse.answers = [("HAVING n != 0", [("f1", 42, 1)])]
    with pytest.raises(CarrierSummaryInconsistent):
        asyncio.run(state.applied_contributions("GRCh38", ["f1"]))


def test_a_generation_reads_back_what_it_was_computed_from(clickhouse: _ClickHouse) -> None:
    clickhouse.answers = [("HAVING n != 0", [("f1", 42, 1)]), ("carrier_generations", [_RECORD])]
    assert asyncio.run(state.applied_contributions("GRCh38", ["f1"])) == {"f1": _APPLIED}
    clickhouse.answers = [
        ("HAVING n != 0", [("f1", 42, 1)]),
        ("carrier_generations", [("f1", 42, ["p1"], ["M", "M2"], [], ["M2"], ["M"], "p1", "3:99")]),
    ]
    applied = asyncio.run(state.applied_contributions("GRCh38", ["f1"]))["f1"]
    assert applied.state.persons == (("M2", "M"),)


def test_a_rebuild_is_requested_by_a_record_of_no_family(clickhouse: _ClickHouse) -> None:
    clickhouse.answers = [("WHERE family_guid = ''", [(1,)])]
    assert asyncio.run(state.rebuild_requested("GRCh38")) is True
    assert asyncio.run(state.rebuild_requested("GRCh38")) is False


# --- the comparison and its fingerprint ------------------------------------------------------

_INPUTS = [("project", "f1", "p1"), ("project", "f1", "p2"), ("member", "f1", "MOTHER"), ("member", "f1", "PROBAND")]


def _answer_round(clickhouse: _ClickHouse, *, versions: str = "v1", markers: str = "m1", rebuild: int = 0) -> None:
    """The ClickHouse answers of a round: the fingerprint, then (if asked) the whole read and
    the records."""
    clickhouse.answers = [
        ("count() FROM", [(versions, markers, rebuild)]),
        ("SELECT v.rows", [([("f1", 3, 99)], versions, [("f1", 42, 1)], markers)]),
        ("carrier_generations", [_RECORD]),
    ]


@pytest.fixture
def nothing_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state, "_kept", {})


def test_an_unchanged_fingerprint_reads_two_statements_and_serves_the_kept_comparison(
    clickhouse: _ClickHouse, nothing_kept: None
) -> None:
    session = _Session("pg1", _INPUTS)
    _answer_round(clickhouse)
    first = asyncio.run(state.cohort_comparison(session, "a1", "GRCh38"))
    assert first.desired == {"f1": FamilyCarrierState(("p1", "p2"), ("MOTHER", "PROBAND"), (), "3:99")}
    assert first.applied == {"f1": _APPLIED}
    assert first.rebuild_requested is False
    # The fingerprint (one Postgres and one ClickHouse statement), then the whole read.
    assert len(session.statements) == 2 and len(clickhouse.statements) == 3

    session.statements.clear()
    clickhouse.statements.clear()
    _answer_round(clickhouse)
    second = asyncio.run(state.cohort_comparison(session, "a1", "GRCh38"))
    assert (second.desired, second.applied) == (first.desired, first.applied)
    # Nothing moved: the fingerprint alone.
    assert len(session.statements) == 1 and "md5(" in session.statements[0][0]
    assert len(clickhouse.statements) == 1 and "sipHash128" in clickhouse.statements[0]


@pytest.mark.parametrize(
    "moved",
    [
        {"postgres": "pg2"},
        {"versions": "v2"},
        {"markers": "m2"},
    ],
)
def test_a_fingerprint_that_moved_reads_the_whole_comparison_again(
    clickhouse: _ClickHouse, nothing_kept: None, moved: dict[str, str]
) -> None:
    session = _Session("pg1", _INPUTS)
    _answer_round(clickhouse)
    asyncio.run(state.cohort_comparison(session, "a1", "GRCh38"))
    session.digest = moved.get("postgres", "pg1")
    session.inputs = [*_INPUTS, ("member", "f1", "FATHER1")]
    session.statements.clear()
    clickhouse.statements.clear()
    _answer_round(clickhouse, versions=moved.get("versions", "v1"), markers=moved.get("markers", "m1"))
    comparison = asyncio.run(state.cohort_comparison(session, "a1", "GRCh38"))
    assert comparison.desired["f1"].shown_samples == ("FATHER1", "MOTHER", "PROBAND")
    assert len(session.statements) == 2 and len(clickhouse.statements) == 3


def test_a_rebuild_request_is_read_with_every_fingerprint(clickhouse: _ClickHouse, nothing_kept: None) -> None:
    session = _Session("pg1", _INPUTS)
    _answer_round(clickhouse)
    asyncio.run(state.cohort_comparison(session, "a1", "GRCh38"))
    _answer_round(clickhouse, rebuild=1)
    assert asyncio.run(state.cohort_comparison(session, "a1", "GRCh38")).rebuild_requested is True


def test_the_comparison_kept_is_keyed_by_the_digests_of_the_rows_it_read(
    clickhouse: _ClickHouse, nothing_kept: None
) -> None:
    # The rows moved between the fingerprint and the whole read: the comparison is kept under
    # the digests read with its rows, so the next fingerprint (of those rows) serves it.
    session = _Session("pg1", _INPUTS)
    clickhouse.answers = [
        ("count() FROM", [("v1", "m1", 0)]),
        ("SELECT v.rows", [([("f1", 4, 7)], "v2", [], "m0")]),
    ]
    first = asyncio.run(state.cohort_comparison(session, "a1", "GRCh38"))
    assert first.desired["f1"].data_version == "4:7" and first.applied == {}
    clickhouse.statements.clear()
    clickhouse.answers = [("count() FROM", [("v2", "m0", 0)])]
    assert asyncio.run(state.cohort_comparison(session, "a1", "GRCh38")).desired == first.desired
    assert len(clickhouse.statements) == 1


def test_an_inconsistent_summary_is_kept_as_its_reason(clickhouse: _ClickHouse, nothing_kept: None) -> None:
    session = _Session("pg1", _INPUTS)
    clickhouse.answers = [
        ("count() FROM", [("v1", "m1", 0)]),
        ("SELECT v.rows", [([], "v1", [("f1", 1, 1), ("f1", 2, 1)], "m1")]),
    ]
    comparison = asyncio.run(state.cohort_comparison(session, "a1", "GRCh38"))
    assert isinstance(comparison.applied, CarrierSummaryInconsistent)


def test_the_comparison_of_some_families_is_read_now(clickhouse: _ClickHouse) -> None:
    session = _Session("pg1", _INPUTS)
    clickhouse.answers = [
        ("family_data_version", [("f1", 3, 99)]),
        ("HAVING n != 0", [("f1", 42, 1), ("f1", 43, 1)]),
        ("WHERE family_guid = ''", [(0,)]),
    ]
    comparison = asyncio.run(state.family_comparison(session, "a1", "GRCh38", ["f1"]))
    assert comparison.desired["f1"].data_version == "3:99"
    assert isinstance(comparison.applied, CarrierSummaryInconsistent)
    assert comparison.rebuild_requested is False
