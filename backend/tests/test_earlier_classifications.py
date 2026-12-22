"""How CoGA's other reviews classify a variant: what is listed of them, when each was given its
class, and what the clinical audit trail keeps of a save whose class differs from theirs
(earlier_classifications.py, clinical_audit_service.py). The reads themselves run over Postgres
in ``integration/test_earlier_classifications_integration.py``."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.schemas import EarlierClassificationOut
from backend.app.services import clinical_audit_service, earlier_classifications as earlier
from backend.app.services.clickhouse_variant_ids import record_alleles
from backend.app.services.clinical_audit_service import ClassDifference
from backend.app.services.earlier_classifications import LISTED_REVIEWS, OtherReview

_DAY = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
P, LP, VUS, B = (
    "Pathogenic - class 5",
    "Likely pathogenic - class 4",
    "VUS - class 3",
    "Benign - class 1",
)


@pytest.mark.parametrize(
    ("variant_id", "alleles"),
    [
        ("1-100-A-G", "1-100-A-G"),
        # One insertion, written with and without the base after it.
        ("1-100-A-AT", "1-100-A-AT"),
        ("1-100-AC-ATC", "1-100-A-AT"),
        # Every ALT of a record, in one order.
        ("1-100-A-T,G", "1-100-A-G,1-100-A-T"),
        # An ALT that is no sequence of bases names no allele: the ID itself.
        ("1-100-A-*", "1-100-A-*"),
        ("1-100-A-G,*", "1-100-A-G,*"),
        ("sv-like", "sv-like"),
    ],
)
def test_a_variant_is_found_by_its_alleles_however_its_id_writes_them(variant_id: str, alleles: str) -> None:
    assert record_alleles(variant_id) == alleles


def _review(number: int, label: str, *, days: int) -> OtherReview:
    return OtherReview(
        review_id=f"review-{number}",
        family_uuid=f"family-{number}",
        variant_id="1-100-A-G",
        analysis="",
        out=EarlierClassificationOut(
            family_id=f"FAM{number}",
            project_id="project",
            classification=label,
            classified_at=_DAY + timedelta(days=days),
        ),
    )


def test_the_newest_reviews_are_listed_with_at_least_one_of_each_class() -> None:
    # The newest first: a dozen VUS, and an older pathogenic and benign one.
    reviews = [_review(number, VUS, days=100 - number) for number in range(12)]
    reviews += [_review(12, P, days=2), _review(13, B, days=1)]

    listed = earlier._listed(reviews)

    assert len(listed) == LISTED_REVIEWS
    assert [review.review_id for review in listed] == [
        *(f"review-{number}" for number in range(LISTED_REVIEWS - 2)),
        "review-12",
        "review-13",
    ]
    # Fewer than the list holds: all of them.
    assert earlier._listed(reviews[:3]) == reviews[:3]


def _row(**values: Any) -> dict[str, Any]:
    return {
        "review_id": "review-1",
        "family_uuid": "family-1",
        "family_id": "FAM1",
        "project_id": "project",
        "analysis": "",
        "variant_id": "1-100-A-G",
        "alleles": "1-100-A-G",
        "classification": None,
        "tags": [],
        "tag_metadata": {},
        "note": None,
        "acmg": None,
        "point_total": None,
        "captured_at": None,
        "updated_at": _DAY + timedelta(days=9),
        **values,
    }


@pytest.mark.parametrize(
    ("values", "classified_at"),
    [
        # A class tag set by hand: when it was, not the later save of a note.
        (
            {"tags": ["acmg_class_4"], "tag_metadata": {"acmg_class_4": {"updated_at": _DAY.isoformat()}}},
            _DAY,
        ),
        # An ACMG classification made again under the same class: when it was made.
        (
            {
                "tags": ["acmg_class_4"],
                "tag_metadata": {"acmg_class_4": {"updated_at": _DAY.isoformat()}},
                "captured_at": (_DAY + timedelta(days=3)).isoformat(),
            },
            _DAY + timedelta(days=3),
        ),
        # A classification text the API was sent, which holds no date of its own: the last save.
        ({"classification": "Likely pathogenic"}, _DAY + timedelta(days=9)),
    ],
)
def test_a_review_was_classified_when_it_was_given_its_class(values: dict[str, Any], classified_at: datetime) -> None:
    review = earlier._other_review(_row(**values))
    assert review is not None
    assert (review.out.classification, review.out.classified_at) == (LP, classified_at)


def test_a_review_with_no_class_says_nothing() -> None:
    assert earlier._other_review(_row(tags=["report"], note="seen")) is None


def _difference(monkeypatch: pytest.MonkeyPatch, others: list[OtherReview], **values: Any) -> ClassDifference | None:
    async def read(_session, *, context, variant_ids):
        return {variant_id: others for variant_id in variant_ids}

    monkeypatch.setattr(earlier, "other_small_variant_reviews", read)
    save = {"before": None, "shown": VUS, "reason": None, **values}
    return asyncio.run(
        earlier.small_variant_class_difference(
            None,  # type: ignore[arg-type]
            context=None,  # type: ignore[arg-type]
            variant_id="1-100-A-G",
            **save,
        )
    )


def test_a_save_is_compared_with_the_other_reviews_when_it_changes_the_class(monkeypatch) -> None:
    others = [_review(1, P, days=0), _review(2, VUS, days=0), _review(3, LP, days=0)]

    assert _difference(monkeypatch, others, reason="  New functional data.  ") == ClassDifference(
        ("review-1", "review-3"), "New functional data."
    )
    # Never refused for want of a reason.
    assert _difference(monkeypatch, others, reason=" ") == ClassDifference(("review-1", "review-3"), None)
    # The class of every other review, no class, and the class the review had already.
    assert _difference(monkeypatch, others[1:2]) is None
    assert _difference(monkeypatch, [], reason="x") is None
    assert _difference(monkeypatch, others, shown=None) is None
    assert _difference(monkeypatch, others, before=VUS) is None


def test_the_audit_trail_keeps_the_reason_with_the_change_of_class(monkeypatch) -> None:
    written: list[dict[str, Any]] = []

    async def record(_session, **event: Any) -> None:
        written.append(event)

    monkeypatch.setattr(clinical_audit_service, "record_clinical_event", record)

    def save(difference: ClassDifference | None) -> list[dict[str, Any]]:
        written.clear()
        asyncio.run(
            clinical_audit_service.record_review_changes(
                None,  # type: ignore[arg-type]
                family_uuid="family-uuid",
                family_identifier="FAM1",
                variant_id="1-100-A-G",
                user=SimpleNamespace(id=None, username="analyst", email=None),  # type: ignore[arg-type]
                existing=None,
                new_state={"acmg_class": "acmg_class_3", "note": "Seen again."},
                analysis="wgs",
                class_difference=difference,
            )
        )
        return list(written)

    classified, noted = save(ClassDifference(("review-1",), "New functional data."))
    assert classified["action"] == "classification"
    assert classified["summary"].endswith("; differs from an earlier class in CoGA, reason: New functional data.")
    # The other reviews by their row alone: the trail is read by who may not open their families.
    assert classified["metadata"] == {
        "analysis": "wgs",
        "class_difference": {"review_ids": ["review-1"], "reason": "New functional data."},
    }
    assert noted["metadata"] == {"analysis": "wgs"}

    classified, _noted = save(ClassDifference(("review-1",), None))
    assert classified["summary"].endswith("; differs from an earlier class in CoGA, no reason given")

    classified, _noted = save(None)
    assert "earlier class" not in classified["summary"]
    assert classified["metadata"] == {"analysis": "wgs"}
