"""Structural-variant reviews and their CNV (ClinGen 2019) classification.

The client sends the criteria it applied; the server validates them and recomputes the
points and the class, so a stored classification cannot drift from its criteria.

Every save that changes the classification, the CNV scoring, the tags or the note is
recorded in the hash-chained clinical audit trail, in the same transaction, like a
small-variant review save.

The SV search's classification filter keeps an SV by the class its review shows on the SV page:
a bare class word in its text, else its most severe class tag, else its text.
"""

from __future__ import annotations

import asyncio
import json
import math
import types
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from backend.app.schemas import (
    ClassifiedFor,
    CnvAcmgClassificationPayload,
    CnvAcmgCriterion,
    StructuralVariantReviewUpdate,
)
from backend.app.services import clinical_audit_service as cas
from backend.app.services import cnv_acmg_points
from backend.app.services import structural_variant_review_pg as svr
from backend.app.services.access_control import CurrentUser
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.hash_chain import verify_chain
from backend.tests._query_results import SingleRow

FAMILY = "00000000-0000-0000-0000-00000000f001"
# A family that holds no analysis: its reviews are stored, and read, under none.
WHOLE = AnalysisScope()
CONTEXT = types.SimpleNamespace(family_uuid=FAMILY, family_id="FAM1", project_ids=["p1"], scope=WHOLE, assembly_id=None, assembly_name=None)
USER = CurrentUser(
    id="u1",
    username="reviewer",
    email="reviewer@example.org",
    role="viewer",
    created_at=datetime(2026, 9, 29, tzinfo=timezone.utc),
)


def _payload(kind: str, *criteria: tuple[str, float, bool], **derived) -> CnvAcmgClassificationPayload:
    return CnvAcmgClassificationPayload(
        kind=kind,
        criteria=[CnvAcmgCriterion(code=code, points=points, accepted=accepted) for code, points, accepted in criteria],
        **derived,
    )


# --- the classification is recomputed server-side -----------------------------------------


def test_the_client_total_and_class_are_ignored_and_recomputed() -> None:
    blob, total, class_key = svr._normalize_cnv_acmg_payload(
        _payload("loss", ("2A", 1.0, True), point_total=-2.0, classification="Benign - class 1")
    )
    assert (total, class_key) == (1.0, "cnv_class_5")
    assert blob["point_total"] == 1.0
    assert blob["classification"] == "Pathogenic - class 5"


def test_points_are_clamped_to_the_criterion_range() -> None:
    # 4A (reported de novo cases) allows 0 to 0.90 points.
    blob, total, class_key = svr._normalize_cnv_acmg_payload(_payload("loss", ("4A", 5.0, True)))
    assert blob["criteria"][0]["points"] == 0.9
    assert (total, class_key) == (0.9, "cnv_class_4")


def test_points_are_stored_to_two_decimals_and_the_total_is_their_sum() -> None:
    # A client may send any number. Stored as sent, 0.444 twice would show two rows of 0.44
    # beside a total of 0.89, and 2C-1 at 0.985 would read 0.99 (Pathogenic) in a client that
    # rounds half up and 0.98 (Likely pathogenic) here.
    blob, total, class_key = svr._normalize_cnv_acmg_payload(
        _payload("loss", ("4A", 0.444, True), ("5A", 0.444, True))
    )
    assert [criterion["points"] for criterion in blob["criteria"]] == [0.44, 0.44]
    assert (total, class_key) == (0.88, "cnv_class_3")

    blob, total, class_key = svr._normalize_cnv_acmg_payload(_payload("loss", ("2C-1", 0.985, True)))
    assert (blob["criteria"][0]["points"], total, class_key) == (0.98, 0.98, "cnv_class_4")

    # A shared maximum is read on the stored points: 0.454 and 0.452 are two rows of 0.45, at
    # the maximum, where their sum as sent (0.906) would read 0.91 and pass it.
    blob, total, _class = svr._normalize_cnv_acmg_payload(_payload("loss", ("4A", 0.454, True), ("4B", 0.452, True)))
    assert ([criterion["points"] for criterion in blob["criteria"]], total) == ([0.45, 0.45], 0.9)
    with pytest.raises(HTTPException):
        svr._normalize_cnv_acmg_payload(_payload("loss", ("4A", 0.456, True), ("4B", 0.45, True)))


def test_only_accepted_criteria_count_but_all_are_kept() -> None:
    blob, total, class_key = svr._normalize_cnv_acmg_payload(
        _payload("loss", ("2A", 1.0, False), ("3B", 0.45, True))
    )
    assert (total, class_key) == (0.45, "cnv_class_3")
    assert [c["code"] for c in blob["criteria"]] == ["2A", "3B"]


def test_a_gain_is_scored_on_the_gain_criteria() -> None:
    # Gain 2C (identical to an established benign gain) is worth -1.0: benign.
    _blob, total, class_key = svr._normalize_cnv_acmg_payload(_payload("gain", ("2C", -1.0, True)))
    assert (total, class_key) == (-1.0, "cnv_class_1")


def test_an_unknown_criterion_code_is_refused() -> None:
    with pytest.raises(HTTPException) as refused:
        svr._normalize_cnv_acmg_payload(_payload("loss", ("9Z", 1.0, True)))
    assert refused.value.status_code == 400


def test_a_repeated_criterion_code_is_refused() -> None:
    # The dialog holds one entry per criterion, and the range caps that entry. Counted
    # twice, 4A at its 0.90 maximum would score 1.80: Pathogenic instead of Likely pathogenic.
    with pytest.raises(HTTPException) as refused:
        svr._normalize_cnv_acmg_payload(_payload("loss", ("4A", 0.9, True), ("4A", 0.9, True)))
    assert refused.value.status_code == 400
    assert refused.value.detail == "Repeated CNV criterion: 4A"

    # Accepted once and not the other time is still the criterion twice.
    with pytest.raises(HTTPException) as refused:
        svr._normalize_cnv_acmg_payload(_payload("gain", ("2A", 1.0, True), ("3A", 0.0, True), ("2A", 1.0, False)))
    assert refused.value.detail == "Repeated CNV criterion: 2A"


@pytest.mark.parametrize("kind", ["loss", "gain"])
@pytest.mark.parametrize(
    ("first", "second"),
    [("1A", "1B"), ("3A", "3B"), ("3A", "3C"), ("3B", "3C"), ("4F", "4G"), ("4F", "4H"), ("4G", "4H")],
)
def test_two_accepted_rows_of_which_one_applies_are_refused(kind: str, first: str, second: str) -> None:
    # The two answers to one question, or two tiers of one count: accepted together they
    # count one observation twice (3B beside 3C scores 1.35, where the tables give 0.90).
    rows = cnv_acmg_points.CNV_GAIN_CRITERIA if kind == "gain" else cnv_acmg_points.CNV_LOSS_CRITERIA
    criteria = [(code, rows[code]["default"], True) for code in (second, "2A", first)]
    with pytest.raises(HTTPException) as refused:
        svr._normalize_cnv_acmg_payload(_payload(kind, *criteria))
    assert (refused.value.status_code, refused.value.detail) == (
        400,
        f"CNV criteria {first} and {second} cannot both be applied",
    )


@pytest.mark.parametrize("kind", ["loss", "gain"])
def test_one_accepted_row_of_those_of_which_one_applies_is_saved(kind: str) -> None:
    # The dialog sends every row: the others of a group are listed, not accepted, and count
    # for nothing.
    blob, total, class_key = svr._normalize_cnv_acmg_payload(
        _payload(
            kind,
            ("1A", 0.0, True),
            ("1B", -0.60, False),
            ("3A", 0.0, False),
            ("3B", 0.45, False),
            ("3C", 0.90, True),
            ("4F", 0.15, False),
            ("4G", 0.30, True),
            ("4H", 0.45, False),
        )
    )
    assert (total, class_key) == (1.2, "cnv_class_5")
    assert [criterion["code"] for criterion in blob["criteria"] if criterion["accepted"]] == ["1A", "3C", "4G"]


def test_three_accepted_tiers_of_one_count_are_refused_by_their_first_two() -> None:
    with pytest.raises(HTTPException) as refused:
        svr._normalize_cnv_acmg_payload(_payload("loss", ("3C", 0.90, True), ("3B", 0.45, True), ("3A", 0.0, True)))
    assert refused.value.detail == "CNV criteria 3A and 3B cannot both be applied"


def test_accepted_criteria_that_pass_the_maximum_they_share_are_refused() -> None:
    # The de novo rows 4A to 4C count at most 0.90 together: 0.90 and 0.45 would score a
    # Pathogenic from de novo case reports alone.
    with pytest.raises(HTTPException) as refused:
        svr._normalize_cnv_acmg_payload(_payload("loss", ("4A", 0.9, True), ("4B", 0.45, True)))
    assert (refused.value.status_code, refused.value.detail) == (
        400,
        "CNV criteria 4A, 4B, 4C together count at most 0.90 points",
    )
    # The points are read within each row's range first: 4A sent at 5.0 is its 0.90.
    with pytest.raises(HTTPException):
        svr._normalize_cnv_acmg_payload(_payload("gain", ("4A", 5.0, True), ("4C", 0.15, True)))


def test_criteria_at_the_maximum_they_share_and_unaccepted_ones_are_saved() -> None:
    # The highest segregation tier counts the 0.45 the tables print for the segregations.
    _blob, total, class_key = svr._normalize_cnv_acmg_payload(
        _payload("loss", ("4A", 0.45, True), ("4B", 0.45, True), ("4H", 0.45, True))
    )
    assert (total, class_key) == (1.35, "cnv_class_5")
    # A row that is listed but not accepted counts for nothing, as the dialog sends every row.
    blob, total, _class = svr._normalize_cnv_acmg_payload(
        _payload("loss", ("4A", 0.9, True), ("4B", 0.45, False), ("4C", 0.30, False))
    )
    assert total == 0.9 and [criterion["points"] for criterion in blob["criteria"]] == [0.9, 0.45, 0.30]


def test_an_unknown_kind_is_refused_even_past_the_schema() -> None:
    payload = CnvAcmgClassificationPayload.model_construct(
        kind="duplication", criteria=[CnvAcmgCriterion(code="2A", points=1.0, accepted=True)]
    )
    with pytest.raises(HTTPException) as refused:
        svr._normalize_cnv_acmg_payload(payload)
    assert refused.value.status_code == 400


def test_no_criteria_clears_the_classification() -> None:
    assert svr._normalize_cnv_acmg_payload(None) == (None, None, None)
    assert svr._normalize_cnv_acmg_payload(_payload("loss")) == (None, None, None)


# --- stored classifications are read back, or flagged ---------------------------------------


_EMPTY_ROW = {
    "variant_id": "sv1",
    "note_updated_by": None,
    "note_updated_at": None,
    "cnv_acmg": None,
    "classified_for": None,
    "classified_by": None,
    "classified_at": None,
}

def test_an_unreadable_stored_classification_is_flagged_not_dropped() -> None:
    review = svr._serialize_review({**_EMPTY_ROW, "cnv_acmg": ["not an object"]})
    assert review.cnv_acmg is None
    assert review.acmg_unreadable is True


def test_a_stored_json_null_is_no_classification() -> None:
    review = svr._serialize_review(_EMPTY_ROW)
    assert review.cnv_acmg is None
    assert review.acmg_unreadable is False


# --- the reads: a review selection, the summary, the reviews of the SVs listed ------------------
# The report lists its SVs with a review-tag search (``list_matching_structural_variant_review_ids``,
# whose ids the SV search narrows its SQL to: test_sv_filter_before_cap.py); the SV page shows the
# family's review counts and each listed SV's review.


class _ReviewRows:
    """A session holding the family's ``structural_variant_reviews`` rows; it records each
    statement with its parameters."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.executed: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):
        self.executed.append((" ".join(str(statement).split()), dict(params or {})))
        rows = self.rows
        return types.SimpleNamespace(mappings=lambda: types.SimpleNamespace(all=lambda: list(rows)))


_REVIEWED = [
    {"variant_id": "sv-a", "classification": "pathogenic", "tags": ["report"], "note": ""},
    {"variant_id": "sv-b", "classification": None, "tags": [], "note": "Seen in a relative."},
    {"variant_id": "sv-c", "classification": " benign ", "tags": ["artefact", " report "], "note": "  "},
    {"variant_id": "sv-d", "classification": "", "tags": [" "], "note": None},
    # A row without a variant id names no SV: never matched, never counted.
    {"variant_id": "", "classification": "pathogenic", "tags": ["report"], "note": "orphan"},
]


def _matching(session: _ReviewRows, **selection) -> set[str]:
    return asyncio.run(
        svr.list_matching_structural_variant_review_ids(session, family_uuid=FAMILY, scope=WHOLE, **selection)
    )


@pytest.mark.parametrize(
    ("selection", "expected"),
    [
        ({"classifications": ["pathogenic "]}, {"sv-a"}),
        ({"classifications": ["benign"]}, {"sv-c"}),
        ({"tags": ["report"]}, {"sv-a", "sv-c"}),
        ({"has_notes": True}, {"sv-b"}),
        # Every part of the selection must hold.
        ({"classifications": ["pathogenic"], "tags": ["artefact"]}, set()),
        ({"tags": ["report"], "has_notes": True}, set()),
        ({"classifications": ["pathogenic", "benign"], "tags": ["report"]}, {"sv-a", "sv-c"}),
    ],
    ids=[
        "classification-asked-with-a-space",
        "classification-stored-with-spaces",
        "tag",
        "notes",
        "classification-and-tag",
        "tag-and-notes",
        "classifications-and-tag",
    ],
)
def test_a_review_selection_matches_the_svs_whose_review_meets_all_of_it(selection: dict, expected: set[str]) -> None:
    session = _ReviewRows(_REVIEWED)
    assert _matching(session, **selection) == expected
    [(sql, params)] = session.executed
    assert "FROM structural_variant_reviews WHERE family_id = CAST(:family_id AS uuid)" in sql
    assert params == {"family_id": FAMILY}


def test_a_blank_review_selection_selects_nothing_and_reads_nothing() -> None:
    session = _ReviewRows(_REVIEWED)
    assert _matching(session, classifications=[" "], tags=[""], has_notes=False) == set()
    assert session.executed == []


def _sv_review(variant_id: str, classification=None, tags=(), cnv_class=None) -> dict:
    return {
        "variant_id": variant_id,
        "classification": classification,
        "tags": list(tags),
        "note": None,
        "cnv_class": cnv_class,
    }


# The reviews of the owner's before/after table, one per SV, with the class the SV table
# and cards show for each (normalizeReviewClassification of its text and its tags).
_SHOWN_CLASS_SV_REVIEWS = [
    _sv_review("sv-tag", tags=["acmg_class_4", "report"]),  # a class tag alone: LP
    _sv_review("sv-word", classification="VUS"),  # a bare class word: VUS
    _sv_review("sv-text-tag", classification="VUS - class 3", tags=["acmg_class_4"]),  # text and tag apart: LP
    _sv_review("sv-word-tag", classification="VUS", tags=["acmg_class_4"]),  # a class word before a tag: VUS
    # Scored in the CNV dialog, which writes its class label as the text: LP.
    _sv_review("sv-cnv", classification="Likely pathogenic - class 4", cnv_class="cnv_class_4"),
    # Scored VUS in the CNV dialog, then tagged class 5: P.
    _sv_review("sv-cnv-tag", classification="VUS - class 3", tags=["acmg_class_5"], cnv_class="cnv_class_3"),
    # Scored, its text cleared afterwards: the SV page shows no class, so no class filter keeps it.
    _sv_review("sv-cnv-only", cnv_class="cnv_class_4"),
    _sv_review("sv-free", classification="Some free text"),  # free text
    _sv_review("sv-free-tag", classification="Some free text", tags=["acmg_class_1"]),  # free text, tag: B
    _sv_review("sv-other-case", classification="Likely Pathogenic - class 4"),  # a label in another case
]


@pytest.mark.parametrize(
    ("wanted", "kept"),
    [
        ("Pathogenic - class 5", {"sv-cnv-tag"}),
        ("Likely pathogenic - class 4", {"sv-tag", "sv-text-tag", "sv-cnv", "sv-other-case"}),
        ("VUS - class 3", {"sv-word", "sv-word-tag"}),
        ("Likely benign - class 2", set()),
        ("Benign - class 1", {"sv-free-tag"}),
        # A bare class word asks for its class, as a review's text does.
        ("VUS", {"sv-word", "sv-word-tag"}),
        (" likely PATHOGENIC ", {"sv-tag", "sv-text-tag", "sv-cnv", "sv-other-case"}),
        # Free text keeps the reviews that show it: not one whose class tag shows a class.
        ("some free TEXT", {"sv-free"}),
        # A CNV class key or a tag key is no class the page shows.
        ("cnv_class_4", set()),
        ("acmg_class_4", set()),
    ],
)
def test_a_classification_filter_keeps_an_sv_by_the_class_its_review_shows(wanted: str, kept: set[str]) -> None:
    # The owner's decision of 2026-11-10, as for small variants: the filter keeps an SV by the
    # class its review shows (review_class_label), in any case, not by the classification text
    # alone, which would drop an SV the SV page shows as class 4 by its class tag, and keep one
    # shown as class 5 for text saying class 3. The CNV scoring's class counts as the page shows
    # it: through the text the CNV dialog writes, never on its own.
    session = _ReviewRows(_SHOWN_CLASS_SV_REVIEWS)
    assert _matching(session, classifications=[wanted]) == kept
    [(sql, params)] = session.executed
    assert "FROM structural_variant_reviews WHERE family_id = CAST(:family_id AS uuid)" in sql
    assert params == {"family_id": FAMILY}


def test_an_sv_classification_filter_with_several_classes_or_a_tag_filter() -> None:
    session = _ReviewRows(_SHOWN_CLASS_SV_REVIEWS)
    assert _matching(
        session, classifications=["Pathogenic - class 5", "Likely pathogenic - class 4", "VUS - class 3"]
    ) == {"sv-tag", "sv-word", "sv-text-tag", "sv-word-tag", "sv-cnv", "sv-cnv-tag", "sv-other-case"}
    # Every part of the selection must hold.
    assert _matching(session, classifications=["Likely pathogenic - class 4"], tags=["report"]) == {"sv-tag"}
    # The tag filters read the tags: the class tag finds the SVs that hold it.
    assert _matching(session, tags=["acmg_class_4"]) == {"sv-tag", "sv-text-tag", "sv-word-tag"}


def test_the_review_summary_counts_the_reviewed_svs_their_notes_and_tags() -> None:
    session = _ReviewRows(_REVIEWED)

    summary = asyncio.run(svr.get_structural_variant_review_summary(session, family_uuid=FAMILY, scope=WHOLE))

    # sv-d holds nothing but blanks: not reviewed. The row without an id is not counted.
    assert (summary.reviewed_variant_count, summary.note_count) == (3, 1)
    assert summary.tag_counts == {"artefact": 1, "report": 2}
    assert session.executed[0][1] == {"family_id": FAMILY}


def test_the_reviews_of_the_listed_svs_are_read_with_their_ids_bound_as_one_array() -> None:
    session = _ReviewRows(
        [
            {
                "variant_id": "sv-a",
                "classification": "pathogenic",
                "tags": ["report"],
                "note": None,
                "note_updated_by": None,
                "note_updated_at": None,
                "classified_for": None,
                "classified_by": None,
                "classified_at": None,
            },
            {
                "variant_id": None,
                "classification": "benign",
                "tags": [],
                "note": None,
                "note_updated_by": None,
                "note_updated_at": None,
                "classified_for": None,
                "classified_by": None,
                "classified_at": None,
            },
        ]
    )

    reviews = asyncio.run(
        svr.get_structural_variant_review_map(
            session, family_uuid=FAMILY, variant_ids=[" sv-a ", "sv-b", " "], scope=WHOLE
        )
    )

    assert list(reviews) == ["sv-a"]
    assert (reviews["sv-a"].classification, reviews["sv-a"].tags) == ("pathogenic", ["report"])
    # One text[] parameter, not one per id: an export reads up to 50,001 rows.
    [(sql, params)] = session.executed
    assert "variant_id = ANY(CAST(:variant_ids AS text[]))" in sql
    assert params == {"family_id": FAMILY, "variant_ids": ["sv-a", "sv-b"]}


def test_no_listed_sv_reads_no_review() -> None:
    session = _ReviewRows(_REVIEWED)
    assert (
        asyncio.run(svr.get_structural_variant_review_map(session, family_uuid=FAMILY, variant_ids=["", " "], scope=WHOLE))
        == {}
    )
    assert session.executed == []


# --- the save path ----------------------------------------------------------------------------


class _ReviewTable:
    """An in-memory structural_variant_reviews table behind the queries the service runs,
    with the clinical_audit_events rows the save appends (and their chain head)."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self.statements: list[str] = []
        self.audit: list[dict] = []

    async def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        params = params or {}
        lock = " LOCK" if "pg_advisory_xact_lock" in sql else " SHARE" if sql.endswith("FOR KEY SHARE") else ""
        self.statements.append(sql.split(" ")[0] + lock)
        if sql.startswith("SELECT id::text AS id"):
            return SingleRow(self.rows.get(params["variant_id"]))
        if sql.startswith("SELECT created_at, row_hash FROM clinical_audit_events"):
            return SingleRow(self.audit[-1] if self.audit else None)
        if sql.startswith("INSERT INTO clinical_audit_events"):
            self.audit.append(dict(params))
        elif sql.startswith("INSERT INTO structural_variant_reviews"):
            self.rows[params["variant_id"]] = self._row(params, review_id=f"r-{len(self.rows) + 1}")
        elif sql.startswith("UPDATE structural_variant_reviews"):
            existing = next(r for r in self.rows.values() if r["id"] == params["review_id"])
            self.rows[existing["variant_id"]] = self._row(params, review_id=existing["id"])
        elif sql.startswith("DELETE FROM structural_variant_reviews"):
            self.rows = {k: r for k, r in self.rows.items() if r["id"] != params["review_id"]}
        return SingleRow()

    @staticmethod
    def _row(params: dict, *, review_id: str) -> dict:
        return {
            "id": review_id,
            # The family holds no analysis: every review is stored under none.
            "analysis": "",
            "variant_id": params["variant_id"],
            "classification": params["classification"],
            "tags": json.loads(params["tags_json"]),
            "tag_metadata": json.loads(params["tag_metadata_json"]),
            "note": params["note"],
            "note_updated_by": params["note_updated_by"],
            "note_updated_at": params["note_updated_at"],
            "cnv_acmg": json.loads(params["cnv_acmg_json"]) if params["cnv_acmg_json"] else None,
            "cnv_point_total": params["cnv_point_total"],
            "cnv_class": params["cnv_class"],
            "cnv_evidence_snapshot": (
                json.loads(params["cnv_evidence_snapshot_json"]) if params["cnv_evidence_snapshot_json"] else None
            ),
            "classified_for": json.loads(params["classified_for_json"]) if params["classified_for_json"] else None,
            "classified_by": params["classified_by"],
            "classified_at": params["classified_at"],
            "updated_by": params["updated_by"],
            "updated_at": params["updated_at"],
        }

    async def commit(self) -> None:
        return None


def _save(
    table: _ReviewTable,
    payload: StructuralVariantReviewUpdate,
    variant_id: str = "sv1",
    user: CurrentUser = USER,
):
    return asyncio.run(
        svr.upsert_structural_variant_review(
            table, context=CONTEXT, variant_id=variant_id, payload=payload, user=user
        )
    )


def test_a_new_review_stores_the_recomputed_classification() -> None:
    table = _ReviewTable()
    review = _save(table, StructuralVariantReviewUpdate(cnv_acmg=_payload("loss", ("2A", 1.0, True), point_total=0.0)))

    stored = table.rows["sv1"]
    assert (stored["cnv_point_total"], stored["cnv_class"]) == (1.0, "cnv_class_5")
    assert review.cnv_acmg is not None and review.cnv_acmg.classification == "Pathogenic - class 5"
    # The save shares the family's row and is serialised on an advisory lock, both taken before
    # the current review is read.
    assert table.statements[:3] == ["SELECT SHARE", "SELECT LOCK", "SELECT"]


def test_a_second_save_updates_the_review_in_place() -> None:
    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(note="first look"))
    review = _save(table, StructuralVariantReviewUpdate(note="second look", classification="likely_pathogenic"))

    assert len(table.rows) == 1
    assert "UPDATE" in table.statements
    assert (review.note, review.classification) == ("second look", "likely_pathogenic")


def test_the_condition_a_class_is_for_is_stored_kept_and_goes_with_the_class() -> None:
    table = _ReviewTable()
    named = ClassifiedFor(condition=" Hypochondroplasia ", condition_id="OMIM:146000", inheritance="AD")
    review = _save(table, StructuralVariantReviewUpdate(classification="Likely pathogenic", classified_for=named))
    assert review.classified_for == ClassifiedFor(
        condition="Hypochondroplasia", condition_id="OMIM:146000", inheritance="AD"
    )
    # A save that leaves it out (a tag toggle) keeps it; one that sends null clears it.
    kept = _save(table, StructuralVariantReviewUpdate(classification="Likely pathogenic", note="seen"))
    assert kept.classified_for == review.classified_for
    cleared = _save(table, StructuralVariantReviewUpdate(classification="Likely pathogenic", classified_for=None))
    assert cleared.classified_for is None
    # A review without a class holds no condition, whatever the save sends.
    unclassified = _save(table, StructuralVariantReviewUpdate(note="seen", classified_for=named))
    assert unclassified.classified_for is None

    summaries = [event["summary"] for event in _audit_rows(table) if event["action"] == "classification"]
    assert summaries == [
        "Classification unclassified → Likely pathogenic; condition none → Hypochondroplasia (OMIM:146000), AD",
        "Condition Hypochondroplasia (OMIM:146000), AD → none",
        "Classification Likely pathogenic → unclassified",
    ]


def test_the_publications_of_a_criterion_are_stored_once_each() -> None:
    payload = CnvAcmgClassificationPayload(
        kind="loss",
        criteria=[CnvAcmgCriterion(code="4A", points=0.45, accepted=True, pmids=["23757202", "19843651", "23757202"])],
    )
    blob, _points, _class = svr._normalize_cnv_acmg_payload(payload)
    assert blob is not None and blob["criteria"][0]["pmids"] == ["23757202", "19843651"]


def test_the_note_names_who_wrote_it_and_keeps_them_through_another_reviewer_s_save() -> None:
    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(note="Breakpoints checked."))
    written_at = table.rows["sv1"]["note_updated_at"]
    other = USER.model_copy(update={"id": "u2", "username": "second-reviewer"})

    # Another reviewer classifies the SV: the review's last save is theirs, the note still its
    # writer's.
    review = _save(
        table,
        StructuralVariantReviewUpdate(note="Breakpoints checked.", classification="likely_pathogenic"),
        user=other,
    )
    assert (review.updated_by, review.note_updated_by, review.note_updated_at) == (
        "second-reviewer",
        "reviewer",
        written_at,
    )

    # A changed note is the saver's; a cleared one is no one's.
    review = _save(
        table,
        StructuralVariantReviewUpdate(note="Breakpoints confirmed.", classification="likely_pathogenic"),
        user=other,
    )
    assert (review.note_updated_by, review.note_updated_at) == ("second-reviewer", review.updated_at)
    review = _save(table, StructuralVariantReviewUpdate(classification="likely_pathogenic"))
    assert (review.note, review.note_updated_by, review.note_updated_at) == (None, None, None)


def test_a_class_keeps_who_gave_it_until_another_save_changes_it() -> None:
    table = _ReviewTable()
    other = USER.model_copy(update={"id": "u2", "username": "second-reviewer"})

    def _by(payload: StructuralVariantReviewUpdate, user: CurrentUser) -> tuple[str | None, bool]:
        """Who classified the SV after the save, and whether that save is when they did."""
        review = _save(table, payload, user=user)
        return review.classified_by, review.classified_at == review.updated_at

    scored = _payload("loss", ("2A", 1.0, True))
    assert _by(StructuralVariantReviewUpdate(note="Breakpoints checked."), USER) == (None, False)
    assert _by(StructuralVariantReviewUpdate(cnv_acmg=scored), USER) == ("reviewer", True)
    # A note leaves the classification as it is; a class and a condition are the saver's.
    assert _by(StructuralVariantReviewUpdate(note="Seen again."), other) == ("reviewer", False)
    classed = StructuralVariantReviewUpdate(classification="likely_pathogenic")
    assert _by(classed, other) == ("second-reviewer", True)
    named = StructuralVariantReviewUpdate(
        classification="likely_pathogenic", classified_for=ClassifiedFor(condition="Cystic fibrosis")
    )
    assert _by(named, USER) == ("reviewer", True)
    # Without a class and a scoring there is nothing anyone classified.
    assert _by(StructuralVariantReviewUpdate(note="Seen again.", cnv_acmg=None), other) == (None, False)


def test_an_empty_save_deletes_the_review() -> None:
    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(note="to be cleared"))
    review = _save(table, StructuralVariantReviewUpdate(note="  "))

    assert table.rows == {}
    assert (review.variant_id, review.tags, review.note) == ("sv1", [], None)


def test_an_empty_save_of_an_sv_without_a_review_writes_and_records_nothing() -> None:
    table = _ReviewTable()
    review = _save(table, StructuralVariantReviewUpdate(note="  "))

    assert (review.variant_id, review.tags, review.note) == ("sv1", [], None)
    assert table.rows == {} and table.audit == []
    assert table.statements == ["SELECT SHARE", "SELECT LOCK", "SELECT"]


# --- a save keeps the CNV scoring unless it sends one ---------------------------------------
# As a small-variant save keeps ``acmg``: left out, the stored scoring stays; sent, it
# replaces it; sent as null or with no criteria, it clears it.


def _scored(table: _ReviewTable) -> dict:
    _save(
        table,
        StructuralVariantReviewUpdate(
            classification="Pathogenic - class 5",
            note="scored",
            cnv_acmg=_payload("loss", ("2A", 1.0, True)),
        ),
    )
    return dict(table.rows["sv1"])


def _scoring(row: dict) -> tuple:
    return row["cnv_acmg"], row["cnv_point_total"], row["cnv_class"]


def test_a_save_without_cnv_acmg_keeps_the_stored_scoring() -> None:
    table = _ReviewTable()
    scored = _scored(table)
    # What the tag toggle and the review dialog send: no cnv_acmg.
    review = _save(table, StructuralVariantReviewUpdate(classification="Pathogenic - class 5", note="and noted"))

    assert _scoring(table.rows["sv1"]) == _scoring(scored)
    assert table.rows["sv1"]["cnv_class"] == "cnv_class_5"
    assert review.cnv_acmg is not None and review.cnv_acmg.classification == "Pathogenic - class 5"
    assert review.note == "and noted"


def test_emptying_the_review_fields_keeps_a_stored_scoring() -> None:
    table = _ReviewTable()
    scored = _scored(table)
    review = _save(table, StructuralVariantReviewUpdate())  # the review dialog, everything cleared

    assert "sv1" in table.rows  # not deleted: the scoring is still a classification
    assert _scoring(table.rows["sv1"]) == _scoring(scored)
    assert (table.rows["sv1"]["classification"], table.rows["sv1"]["note"]) == (None, None)
    assert review.cnv_acmg is not None


def test_an_explicit_null_clears_the_scoring() -> None:
    table = _ReviewTable()
    _scored(table)
    _save(table, StructuralVariantReviewUpdate(note="scored", cnv_acmg=None))

    assert _scoring(table.rows["sv1"]) == (None, None, None)
    assert table.rows["sv1"]["note"] == "scored"


def test_a_scoring_without_criteria_clears_it() -> None:
    table = _ReviewTable()
    _scored(table)
    _save(table, StructuralVariantReviewUpdate(note="scored", cnv_acmg=_payload("loss")))

    assert _scoring(table.rows["sv1"]) == (None, None, None)


def test_clearing_the_scoring_and_the_rest_deletes_the_review() -> None:
    table = _ReviewTable()
    _scored(table)
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=None))

    assert table.rows == {}


def test_a_sent_scoring_replaces_the_stored_one() -> None:
    table = _ReviewTable()
    _scored(table)
    _save(table, StructuralVariantReviewUpdate(note="scored", cnv_acmg=_payload("gain", ("2C", -1.0, True))))

    stored = table.rows["sv1"]
    assert (stored["cnv_point_total"], stored["cnv_class"]) == (-1.0, "cnv_class_1")
    assert stored["cnv_acmg"]["kind"] == "gain"


def test_an_unreadable_stored_scoring_survives_a_save_that_leaves_it_out() -> None:
    table = _ReviewTable()
    _scored(table)
    table.rows["sv1"]["cnv_acmg"] = "{not json"  # stored, but not readable
    review = _save(table, StructuralVariantReviewUpdate(classification="Pathogenic - class 5", note="noted"))

    assert table.rows["sv1"]["cnv_acmg"] == "{not json"
    assert review.acmg_unreadable is True


def test_a_scoring_with_a_repeated_criterion_is_refused_and_writes_nothing() -> None:
    table = _ReviewTable()
    scored = _scored(table)
    audited = len(table.audit)
    repeated = _payload("loss", ("4A", 0.9, True), ("4A", 0.9, True))
    with pytest.raises(HTTPException) as refused:
        _save(table, StructuralVariantReviewUpdate(classification="Pathogenic - class 5", note="scored", cnv_acmg=repeated))
    assert refused.value.status_code == 400
    assert table.rows["sv1"] == scored
    assert len(table.audit) == audited


def test_a_scoring_with_two_rows_of_which_one_applies_is_refused_and_writes_nothing() -> None:
    table = _ReviewTable()
    scored = _scored(table)
    audited = len(table.audit)
    # A 3B left ticked beside a 3C: 1.35 and Pathogenic, where the gene count gives 0.90.
    two_tiers = _payload("loss", ("3B", 0.45, True), ("3C", 0.90, True))
    with pytest.raises(HTTPException) as refused:
        _save(table, StructuralVariantReviewUpdate(classification="Pathogenic - class 5", note="scored", cnv_acmg=two_tiers))
    assert (refused.value.status_code, refused.value.detail) == (
        400,
        "CNV criteria 3B and 3C cannot both be applied",
    )
    assert table.rows["sv1"] == scored
    assert len(table.audit) == audited


def test_a_save_against_a_changed_review_is_refused_and_writes_nothing() -> None:
    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(note="another reviewer's note"))
    stale = StructuralVariantReviewUpdate(
        note="mine", expected_updated_at=datetime(2020, 1, 1, tzinfo=timezone.utc)
    )
    with pytest.raises(HTTPException) as refused:
        _save(table, stale)
    assert refused.value.status_code == 409
    assert table.rows["sv1"]["note"] == "another reviewer's note"
    # The refused save leaves no trace in the clinical audit trail either.
    assert [event["action"] for event in table.audit] == ["note"]


def test_an_unknown_tag_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    async def definitions(session, *, family_uuid, project_ids):
        return [types.SimpleNamespace(key="candidate")]

    monkeypatch.setattr(svr, "list_small_variant_tag_definitions", definitions)
    with pytest.raises(HTTPException) as refused:
        _save(_ReviewTable(), StructuralVariantReviewUpdate(tags=["candidate", "not-a-tag"]))
    assert refused.value.status_code == 400
    assert "not-a-tag" in refused.value.detail


def test_a_tag_the_review_holds_is_kept_after_its_definition_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    # A deleted tag stays on the reviews that hold it. The tag toggle and the review dialog
    # send it back with every save, so refusing it refused every later save of the review,
    # the one removing it included. Only a tag the save adds is checked.
    allowed = ["probe_x", "report"]
    reads: list[str] = []

    async def definitions(session, *, family_uuid, project_ids):
        reads.append(family_uuid)
        return [types.SimpleNamespace(key=key) for key in allowed]

    monkeypatch.setattr(svr, "list_small_variant_tag_definitions", definitions)
    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(tags=["probe_x"], note="tagged"))
    allowed = ["report"]  # probe_x is deleted
    reads.clear()

    review = _save(table, StructuralVariantReviewUpdate(tags=["probe_x"], note="noted again"))
    assert (review.tags, review.note) == (["probe_x"], "noted again")
    assert reads == []  # the save adds no tag: the family's tags are not even read

    review = _save(table, StructuralVariantReviewUpdate(tags=["probe_x", "report"], note="noted again"))
    assert review.tags == ["probe_x", "report"] and len(reads) == 1

    review = _save(table, StructuralVariantReviewUpdate(tags=["report"], note="noted again"))
    assert table.rows["sv1"]["tags"] == ["report"]
    # Once removed, the deleted tag cannot be added back.
    with pytest.raises(HTTPException) as refused:
        _save(table, StructuralVariantReviewUpdate(tags=["probe_x", "report"], note="noted again"))
    assert (refused.value.status_code, refused.value.detail) == (
        400,
        "Unknown structural-variant tag(s): probe_x",
    )


def test_a_save_adding_an_unknown_tag_is_refused_beside_a_held_deleted_one(monkeypatch: pytest.MonkeyPatch) -> None:
    allowed = ["probe_x"]

    async def definitions(session, *, family_uuid, project_ids):
        return [types.SimpleNamespace(key=key) for key in allowed]

    monkeypatch.setattr(svr, "list_small_variant_tag_definitions", definitions)
    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(tags=["probe_x"]))
    allowed = ["report"]  # probe_x is deleted

    with pytest.raises(HTTPException) as refused:
        _save(table, StructuralVariantReviewUpdate(tags=["probe_x", "probe_y"]))
    # Named alone: the held tag is not what the save got wrong.
    assert refused.value.detail == "Unknown structural-variant tag(s): probe_y"
    assert table.rows["sv1"]["tags"] == ["probe_x"]


def test_a_blank_variant_id_is_refused() -> None:
    with pytest.raises(HTTPException) as refused:
        _save(_ReviewTable(), StructuralVariantReviewUpdate(note="x"), variant_id="  ")
    assert refused.value.status_code == 400


# --- every change is recorded in the clinical audit trail -------------------------------------


def _audit_rows(table: _ReviewTable) -> list[dict]:
    """The recorded events as the chain verifier reads them back (JSON columns decoded)."""
    return [
        {
            **event,
            "before": json.loads(event["before"]) if event["before"] else None,
            "after": json.loads(event["after"]) if event["after"] else None,
            "metadata": json.loads(event["metadata"]),
        }
        for event in table.audit
    ]


def test_a_cnv_classification_is_recorded_in_the_audit_trail() -> None:
    table = _ReviewTable()
    _save(
        table,
        StructuralVariantReviewUpdate(
            classification="Pathogenic - class 5",
            cnv_acmg=_payload("loss", ("2A", 1.0, True), ("3A", 0.0, False)),
        ),
    )

    [event] = _audit_rows(table)
    assert (event["action"], event["variant_id"], event["family_identifier"]) == ("classification", "sv1", "FAM1")
    assert (event["actor"], event["actor_id"]) == ("reviewer", "u1")
    assert event["summary"] == (
        "Classification unclassified → Pathogenic - class 5; "
        "CNV classification unclassified → Pathogenic - class 5"
    )
    # The criteria the class rests on, with their points, and the whole stored record.
    assert event["after"] == {
        "classification": "Pathogenic - class 5",
        "cnv_class": "cnv_class_5",
        "cnv_kind": "loss",
        "cnv_point_total": 1.0,
        "cnv_criteria": [{"code": "2A", "points": 1.0}],
        "cnv_criteria_detail": [
            {"code": "2A", "points": 1.0, "accepted": True, "evidence": None, "pmids": [], "auto_suggested": False},
            {"code": "3A", "points": 0.0, "accepted": False, "evidence": None, "pmids": [], "auto_suggested": False},
        ],
        "classified_for": None,
    }
    assert event["before"]["cnv_class"] is None and event["before"]["cnv_criteria"] == []
    # Marked as a structural variant, so its id is never read as a small variant's.
    # Marked as an SV event, naming the analysis whose review it is (none: the family holds none).
    assert event["metadata"] == {"modality": "sv", "analysis": ""}


def test_tag_and_note_changes_are_recorded_as_separate_events() -> None:
    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(note="first look"))
    _save(table, StructuralVariantReviewUpdate(note="second look", tags=[]))
    table.audit.clear()

    async def definitions(session, *, family_uuid, project_ids):
        return [types.SimpleNamespace(key="report")]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(svr, "list_small_variant_tag_definitions", definitions)
        _save(table, StructuralVariantReviewUpdate(note="second look", tags=["report"]))

    [event] = _audit_rows(table)
    assert (event["action"], event["summary"]) == ("tags", "Tags added report")
    assert (event["before"], event["after"]) == ({"tags": []}, {"tags": ["report"]})


def test_an_unchanged_save_records_nothing() -> None:
    table = _ReviewTable()
    payload = StructuralVariantReviewUpdate(note="same", cnv_acmg=_payload("gain", ("2C", -1.0, True)))
    _save(table, payload)
    recorded = len(table.audit)
    _save(table, payload)
    assert len(table.audit) == recorded == 2  # classification + note, once


def test_cleared_cnv_scoring_is_recorded() -> None:
    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(note="scored", cnv_acmg=_payload("loss", ("2A", 1.0, True))))
    _save(table, StructuralVariantReviewUpdate(note="scored", cnv_acmg=_payload("loss")))

    event = _audit_rows(table)[-1]
    assert event["action"] == "classification"
    assert event["summary"] == "CNV classification Pathogenic - class 5 → unclassified"
    assert event["after"]["cnv_criteria"] == [] and event["after"]["cnv_point_total"] is None


def test_a_points_only_change_is_recorded_as_a_criteria_update() -> None:
    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=_payload("loss", ("2C-2", 0.15, True))))
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=_payload("loss", ("2C-2", 0.30, True))))

    event = _audit_rows(table)[-1]
    assert event["summary"] == "CNV criteria updated (VUS - class 3): 2C-2 0.15 → 0.3 points; total 0.15 → 0.3"
    assert (event["before"]["cnv_point_total"], event["after"]["cnv_point_total"]) == (0.15, 0.3)


def test_an_evidence_only_rescoring_is_recorded() -> None:
    def scoring(evidence: str) -> CnvAcmgClassificationPayload:
        return CnvAcmgClassificationPayload(
            kind="loss",
            criteria=[
                CnvAcmgCriterion(code="2A", points=1.0, accepted=True, evidence=evidence),
                CnvAcmgCriterion(code="4D", points=0.0, accepted=False, auto_suggested=True),
            ],
        )

    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=scoring("HI gene")))
    table.audit.clear()
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=scoring("HI gene, whole")))
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=scoring("HI gene, whole")))  # unchanged

    [event] = _audit_rows(table)
    assert event["summary"] == "CNV criteria updated (Pathogenic - class 5): 2A evidence edited"
    assert event["before"]["cnv_criteria_detail"][0]["evidence"] == "HI gene"
    assert event["after"]["cnv_criteria_detail"][0]["evidence"] == "HI gene, whole"


def test_deleting_a_review_records_what_was_removed() -> None:
    async def definitions(session, *, family_uuid, project_ids):
        return [types.SimpleNamespace(key="report")]

    table = _ReviewTable()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(svr, "list_small_variant_tag_definitions", definitions)
        _save(
            table,
            StructuralVariantReviewUpdate(
                classification="Likely pathogenic", tags=["report"], note="to report"
            ),
        )
    table.audit.clear()
    _save(table, StructuralVariantReviewUpdate())  # an empty save deletes the review

    assert table.rows == {}
    events = _audit_rows(table)
    assert [event["action"] for event in events] == ["classification", "tags", "note"]
    assert [event["summary"] for event in events] == [
        "Classification Likely pathogenic → unclassified",
        "Tags removed report",
        "Note removed",
    ]


def test_a_save_that_keeps_the_scoring_records_only_what_changed() -> None:
    table = _ReviewTable()
    _save(
        table,
        StructuralVariantReviewUpdate(
            classification="Pathogenic - class 5",
            note="scored",
            cnv_acmg=_payload("loss", ("2A", 1.0, True)),
        ),
    )
    table.audit.clear()
    # The review dialog: no cnv_acmg, so the scoring is kept and not recorded as cleared.
    _save(table, StructuralVariantReviewUpdate(classification="Pathogenic - class 5", note="scored, noted"))

    assert [(event["action"], event["summary"]) for event in _audit_rows(table)] == [
        ("note", "Note updated")
    ]


def test_the_recorded_events_form_a_verifiable_chain() -> None:
    table = _ReviewTable()
    _save(table, StructuralVariantReviewUpdate(note="n1", cnv_acmg=_payload("loss", ("2A", 1.0, True))))
    # 0.30 + 0.15 - 0.45 is a hair below zero: a total of 0, which is stored as 0.0, never -0.0.
    _save(
        table,
        StructuralVariantReviewUpdate(
            note="n2",
            cnv_acmg=_payload("loss", ("4C", 0.30, True), ("2H", 0.15, True), ("5B", -0.45, True)),
        ),
    )
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=None))  # clears the scoring: the review is deleted

    rows = _audit_rows(table)
    assert len(rows) == 6
    assert rows[0]["prev_hash"] is None
    assert all(later["prev_hash"] == earlier["row_hash"] for earlier, later in zip(rows, rows[1:]))
    assert verify_chain(rows, cas._clinical_chain_payload).verified
    # The audit records the total as it is stored and as Postgres reads it back: 0.0.
    assert rows[2]["after"]["cnv_criteria"][-1] == {"code": "5B", "points": -0.45}
    assert table.audit and math.copysign(1.0, rows[2]["after"]["cnv_point_total"]) == 1.0
