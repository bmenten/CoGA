"""The review summary and the review filters of small variants and SVs, on one shared matcher
and one counting routine (``review_pg_utils.ReviewFilter``, ``summarize_reviews``).

Each list's rule is stated here on its own, apart from the shared code, and both are run over a
synthetic family: every classification text (bare class words, class labels, free text, blank),
every set of tags (class tags, collaboration tags, padded), every note, a pair review beside the
small variant's own, an ACMG record or a CNV scoring alone, reviews in two analyses and shared,
by two reviewers at different times. For each analysis scope and each combination of filters,
the summary and the kept variants are the rule's.

The two rules differ where the data does (an SV has no compound-het pair review) and in one
place where it does not: the SV summary does not count a review holding only a CNV scoring as
a reviewed variant, while the small-variant summary counts one holding only an ACMG record.
"""

from __future__ import annotations

import asyncio
import itertools
import random
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from backend.app.services import small_variant_review_pg, structural_variant_review_pg
from backend.app.services.analysis_reviews import effective_reviews_with_content
from backend.app.services.analysis_scope import NO_ANALYSIS, AnalysisScope
from backend.app.services.review_pg_utils import _normalize_tags, review_class_filter, review_shows_class
from backend.app.services.small_variant_review_repository import _review_document_has_any_content

_CLASSIFICATIONS = (
    None,
    "",
    "   ",
    "VUS",
    "likely pathogenic",
    " Pathogenic ",
    "Likely pathogenic - class 4",
    "Benign - class 1",
    "unclear, discuss",
)
_TAG_SETS = (
    [],
    ["report"],
    [" report ", "exclude"],
    ["acmg_class_4"],
    ["acmg_class_5", "acmg_class_3", "candidate"],
    ["acmg_class_1", "report"],
)
_NOTES = (None, "", "  ", "seen in mother")
_REVIEWERS = ("analyst-a", "analyst-b")
_ANALYSES = ("SR", "LR", NO_ANALYSIS)
_SCOPES = (
    AnalysisScope(),
    AnalysisScope(analysis="SR", held=frozenset({"SR", "LR"})),
    AnalysisScope(analysis="LR", held=frozenset({"SR", "LR"})),
)
_FILTER_CLASSES = (None, [], ["VUS"], ["Likely pathogenic - class 4"], ["pathogenic", "benign"], [" "])
_FILTER_TAGS = (None, ["report"], ["exclude", "acmg_class_4"], [" "], ["candidate"])
_T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _readings_of(rng: random.Random, index: int) -> dict[str, Any]:
    # Every classification x tag set x note in turn for the review's own reading; the others drawn.
    own = list(itertools.product(_CLASSIFICATIONS, _TAG_SETS, _NOTES))
    classification, tags, note = own[index % len(own)]
    return {
        "classification": classification,
        "tags": list(tags),
        "note": note,
        "updated_by": rng.choice(_REVIEWERS),
        "updated_at": _T0 + timedelta(minutes=rng.randrange(1000)),
    }


def _small_rows() -> list[dict[str, Any]]:
    rng = random.Random(20261208)
    rows: list[dict[str, Any]] = []
    for index in range(2 * len(_CLASSIFICATIONS) * len(_TAG_SETS) * len(_NOTES)):
        variant_id = f"1-{1000 + index}-A-G"
        for analysis in rng.sample(_ANALYSES, rng.randint(1, 3)):
            paired = rng.random() < 0.4
            rows.append(
                {
                    **_readings_of(rng, index + rng.randrange(7)),
                    "variant_id": variant_id,
                    "analysis": analysis,
                    "acmg": {"criteria": [{"code": "PM2"}]} if rng.random() < 0.15 else None,
                    "compound_het_group_id": f"g{index}" if paired else None,
                    "compound_het_partner_variant_ids": [f"1-{9000 + index}-C-T"] if paired else [],
                    "compound_het_classification": rng.choice(_CLASSIFICATIONS) if paired else None,
                    "compound_het_tags": list(rng.choice(_TAG_SETS)) if paired else [],
                    "compound_het_note": rng.choice(_NOTES) if paired else None,
                }
            )
    return rows


def _sv_rows() -> list[dict[str, Any]]:
    rng = random.Random(20261209)
    rows: list[dict[str, Any]] = []
    for index in range(2 * len(_CLASSIFICATIONS) * len(_TAG_SETS) * len(_NOTES)):
        variant_id = f"DEL_{index}"
        for analysis in rng.sample(_ANALYSES, rng.randint(1, 3)):
            rows.append(
                {
                    **_readings_of(rng, index + rng.randrange(7)),
                    "variant_id": variant_id,
                    "analysis": analysis,
                    "cnv_acmg": {"criteria": [{"code": "1A"}]} if rng.random() < 0.2 else None,
                }
            )
    return rows


def _has_text(value: Any) -> bool:
    return bool(str(value or "").strip())


# --- each list's rule, stated on its own ---------------------------------------------------------


def _small_rule(rows: list[dict[str, Any]], scope: AnalysisScope) -> dict[str, dict[str, Any]]:
    return effective_reviews_with_content(rows, scope, _review_document_has_any_content)


def _sv_rule(rows: list[dict[str, Any]], scope: AnalysisScope) -> dict[str, dict[str, Any]]:
    return effective_reviews_with_content(rows, scope, structural_variant_review_pg._review_has_content)


def _summary(reviews: dict[str, dict[str, Any]], pair: bool, reviewed: Any) -> dict[str, Any]:
    prefixes = ("", "compound_het_") if pair else ("",)
    tag_counts: dict[str, int] = {}
    for document in reviews.values():
        for tag in {tag for prefix in prefixes for tag in _normalize_tags(document.get(f"{prefix}tags", []))}:
            tag_counts[tag] = tag_counts.get(tag, 0) + 1
    return {
        "reviewed_variant_count": sum(1 for document in reviews.values() if reviewed(document)),
        "note_count": sum(
            1 for document in reviews.values() if any(_has_text(document.get(f"{p}note")) for p in prefixes)
        ),
        "tag_counts": dict(sorted(tag_counts.items())),
    }


def _small_summary(rows: list[dict[str, Any]], scope: AnalysisScope) -> dict[str, Any]:
    # Every review that holds anything counts: an ACMG record or a pairing alone too.
    return _summary(_small_rule(rows, scope), pair=True, reviewed=lambda document: True)


def _sv_summary(rows: list[dict[str, Any]], scope: AnalysisScope) -> dict[str, Any]:
    # A classification, a tag or a note counts; a CNV scoring alone does not.
    return _summary(
        _sv_rule(rows, scope),
        pair=False,
        reviewed=lambda d: _has_text(d.get("classification")) or _has_text(d.get("note")) or _normalize_tags(d["tags"]),
    )


def _kept(
    reviews: dict[str, dict[str, Any]], pair: bool, classifications: Any, tags: Any, has_notes: bool
) -> set[str]:
    classes = set(review_class_filter(classifications))
    wanted = {value.strip() for value in tags or [] if value.strip()}
    if not classes and not wanted and not has_notes:
        return set()
    prefixes = ("", "compound_het_") if pair else ("",)
    kept: set[str] = set()
    for variant_id, document in reviews.items():
        readings = [
            (document.get(f"{p}classification"), document.get(f"{p}tags", []), document.get(f"{p}note"))
            for p in prefixes
        ]
        if classes and not any(review_shows_class(c, t, classes) for c, t, _ in readings):
            continue
        if wanted and not any(wanted & set(_normalize_tags(t)) for _, t, _ in readings):
            continue
        if has_notes and not any(_has_text(n) for _, _, n in readings):
            continue
        kept.add(variant_id)
    return kept


# --- the services over a session that serves the synthetic rows ----------------------------------


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _Result:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class _Session:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.reads = 0

    async def execute(self, statement: Any, params: Any = None) -> _Result:
        self.reads += 1
        return _Result([dict(row) for row in self.rows])


_FILTERS = list(itertools.product(_FILTER_CLASSES, _FILTER_TAGS, (False, True)))

_KINDS = {
    "small": (
        _small_rows,
        _small_rule,
        True,
        _small_summary,
        small_variant_review_pg.get_small_variant_review_summary,
        small_variant_review_pg.list_matching_small_variant_review_ids,
    ),
    "structural": (
        _sv_rows,
        _sv_rule,
        False,
        _sv_summary,
        structural_variant_review_pg.get_structural_variant_review_summary,
        structural_variant_review_pg.list_matching_structural_variant_review_ids,
    ),
}


@pytest.mark.parametrize("kind", sorted(_KINDS))
@pytest.mark.parametrize("scope", _SCOPES, ids=["whole family", "SR", "LR"])
def test_the_summary_counts_by_each_lists_rule(kind: str, scope: AnalysisScope) -> None:
    make_rows, _, _, rule_summary, summarize, _ = _KINDS[kind]
    rows = make_rows()

    summary = asyncio.run(summarize(_Session(rows), family_uuid="family-uuid", scope=scope))

    assert summary.model_dump() == rule_summary(rows, scope)
    assert summary.reviewed_variant_count > 0 and summary.note_count > 0 and summary.tag_counts


@pytest.mark.parametrize("kind", sorted(_KINDS))
@pytest.mark.parametrize("scope", _SCOPES, ids=["whole family", "SR", "LR"])
def test_the_filters_keep_by_each_lists_rule(kind: str, scope: AnalysisScope) -> None:
    make_rows, rule, pair, _, _, matching = _KINDS[kind]
    rows = make_rows()
    reviews = rule(rows, scope)
    kept_any = False
    for classifications, tags, has_notes in _FILTERS:
        session = _Session(rows)
        kept = asyncio.run(
            matching(
                session,
                family_uuid="family-uuid",
                scope=scope,
                classifications=classifications,
                tags=tags,
                has_notes=has_notes,
            )
        )
        assert kept == _kept(reviews, pair, classifications, tags, has_notes), (classifications, tags, has_notes)
        kept_any = kept_any or bool(kept)
        # No filter set keeps none, without reading the reviews.
        if not review_class_filter(classifications) and not any((t or "").strip() for t in tags or []) and not has_notes:
            assert session.reads == 0
    assert kept_any


def test_the_lists_differ_only_where_named() -> None:
    # The pair review is read for small variants only; a CNV scoring alone is a review in the SV
    # lists but no reviewed variant in their summary, where an ACMG record alone is one.
    scope = AnalysisScope()
    base = {"analysis": NO_ANALYSIS, "classification": None, "tags": [], "note": None, "updated_by": "a"}
    small = [
        {**base, "variant_id": "1-1-A-G", "acmg": {"criteria": [{"code": "PM2"}]}},
        {**base, "variant_id": "1-2-A-G", "compound_het_partner_variant_ids": ["1-3-A-G"], "compound_het_note": "x"},
    ]
    sv = [{**base, "variant_id": "DEL_1", "cnv_acmg": {"criteria": [{"code": "1A"}]}}]

    small_summary = asyncio.run(
        small_variant_review_pg.get_small_variant_review_summary(_Session(small), family_uuid="f", scope=scope)
    )
    sv_summary = asyncio.run(
        structural_variant_review_pg.get_structural_variant_review_summary(_Session(sv), family_uuid="f", scope=scope)
    )
    noted = asyncio.run(
        small_variant_review_pg.list_matching_small_variant_review_ids(
            _Session(small), family_uuid="f", scope=scope, has_notes=True
        )
    )

    assert (small_summary.reviewed_variant_count, small_summary.note_count) == (2, 1)
    assert noted == {"1-2-A-G"}
    assert sv_summary.reviewed_variant_count == 0
    assert set(_sv_rule(sv, scope)) == {"DEL_1"}
