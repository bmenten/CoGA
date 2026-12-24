"""What an overwrite import changed in the variants a family has reviewed: how a difference is
worded, and what several imports since a review's last save come to (``reviewed_variant_changes``).
The SQL: integration/test_reviewed_variant_changes_integration.py; when an import reads them:
test_import_crash_leaves_family_marked.py."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from backend.app.schemas.reviews import SameSvCallOut
from backend.app.services import reviewed_variant_changes as changes
from backend.app.services.analysis_scope import WHOLE_FAMILY_SCOPE, analysis_scope
from backend.app.services.family_package_records import package_sources

_SAVED = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)
SR, LR = "short_read_wgs", "long_read_wgs"
# A family with an analysis of each technology, each with a small-variant callset of its own.
_TWO_ANALYSES = {
    "analyses": [LR, SR],
    "package_imports": {
        SR: {"datasets": {"snv": {}}, "sources": package_sources(["snv"], "haplotypecaller")},
        LR: {"datasets": {"snv": {}}, "sources": package_sources(["snv"], "clair3")},
    },
}


def _row(genotypes: dict[str, str], **values: Any) -> dict[str, Any]:
    return {"genotypes": genotypes, "copy_numbers": {}, "failed_filters": {sample: [] for sample in genotypes}, "genes": ["GENE1"], "impact": None, "length": None, **values}


_HET = {"clair3": _row({"PROBAND": "0/1", "MOTHER": "0/0"})}
_TRIO = {"PROBAND": "0/1", "MOTHER": "0/1", "FATHER1": "0/1"}


@pytest.mark.parametrize(
    ("before", "after", "words"),
    [
        (_HET, _HET, []),
        ({}, {}, []),
        (_HET, {"clair3": _row({"PROBAND": "1/1", "MOTHER": "0/0"})}, ["clair3: PROBAND 0/1 → 1/1"]),
        # A member the callset no longer holds, and one it holds now.
        (
            _HET,
            {"clair3": _row({"PROBAND": "0/1", "FATHER1": "0/1"})},
            ["clair3: FATHER1 no call → 0/1; MOTHER 0/0 → no call"],
        ),
        (_HET, {}, ["clair3: no longer called (was MOTHER 0/0, PROBAND 0/1)"]),
        ({}, _HET, ["clair3: now called (MOTHER 0/0, PROBAND 0/1)"]),
        # Each callset on a line of its own.
        (
            {**_HET, "deepvariant": _row({"PROBAND": "0/1"})},
            {**_HET, "deepvariant": _row({"PROBAND": "0/1"}, failed_filters={"PROBAND": ["LowQual", "RefCall"]})},
            ["deepvariant: PROBAND filter PASS → LowQual, RefCall"],
        ),
        # The members whose filter changed alike are named together, the others not.
        (
            {"mito": _row(_TRIO, failed_filters={"PROBAND": [], "MOTHER": ["LowQual"], "FATHER1": []})},
            {"mito": _row(_TRIO, failed_filters={"PROBAND": ["LowQual"], "MOTHER": ["LowQual"], "FATHER1": ["LowQual"]})},
            ["mito: FATHER1, PROBAND filter PASS → LowQual"],
        ),
        # A call that is new says the filter it failed, and none when it passed; one that is gone, nothing.
        (
            {"mito": _row({"PROBAND": "0/1", "SIB1": "0/1"}, failed_filters={"PROBAND": [], "SIB1": ["LowQual"]})},
            {"mito": _row(_TRIO, failed_filters={"PROBAND": [], "MOTHER": [], "FATHER1": ["LowQual"]})},
            [
                "mito: FATHER1 no call → 0/1; MOTHER no call → 0/1; SIB1 0/1 → no call; "
                "FATHER1 filter no call → LowQual"
            ],
        ),
        (
            {"sniffles": _row({"PROBAND": "0/1"}, genes=["GENE1", "GENE2"])},
            {"sniffles": _row({"PROBAND": "0/1"}, genes=["GENE2", *(f"NEW{index}" for index in range(7))])},
            ["sniffles: now in NEW0, NEW1, NEW2, NEW3, NEW4 and 2 more; no longer in GENE1"],
        ),
        (
            {"clair3": _row({"PROBAND": "0/1"}, impact="moderate")},
            {"clair3": _row({"PROBAND": "0/1"})},
            ["clair3: impact moderate → none"],
        ),
        # An insertion's ID holds no length: another event at the place reads as the same SV.
        (
            {"sniffles": _row({"PROBAND": "0/1"}, length=300)},
            {"sniffles": _row({"PROBAND": "0/1"}, length=5000)},
            ["sniffles: length 300 → 5000"],
        ),
        ({"sniffles": _row({"PROBAND": "0/1"}, length=300)}, {"sniffles": _row({"PROBAND": "0/1"}, length=240)}, []),
        (
            {"sniffles": _row({"PROBAND": "0/1"}, length=300)},
            {"sniffles": _row({"PROBAND": "0/1"}, length=239)},
            ["sniffles: length 300 → 239"],
        ),
        (
            {"sniffles": _row({"PROBAND": "0/1"})},
            {"sniffles": _row({"PROBAND": "0/1"}, length=300)},
            ["sniffles: length unknown → 300"],
        ),
    ],
)
def test_what_differs_is_said_per_callset(before: dict, after: dict, words: list[str]) -> None:
    assert changes.describe_changes(before, after) == words


_NUCLEAR, _CHRM = "1-1000-A-G", "MT-1000-A-G"


def test_a_phase_flip_and_a_pass_filter_are_no_difference() -> None:
    kept = changes._row_state(_NUCLEAR, "clair3", ["PROBAND"], ["0|1"], [], [], [["PASS"]], [], ["GENE1"], "high", None)
    again = changes._row_state(_NUCLEAR, "clair3", ["PROBAND"], ["1|0"], [], [], [[]], ["."], ["GENE1"], "high", None)
    assert kept == again == _row({"PROBAND": "0/1"}, impact="high")


@pytest.mark.parametrize(
    ("variant_id", "source", "genotype", "reads", "said"),
    [
        # Mutect2 writes 0/1 whatever the share of alt reads: a plasma's fetal, maternal and shared allele.
        (_NUCLEAR, "nipt", "0/1", (None, 1000, [], [900, 100], {"TLOD": 60.0}), "alt reads under 20 %"),
        (_NUCLEAR, "nipt_p1a2b3c4d", "0|1", (None, 1000, [], [500, 500], {"TLOD": 900.0}), "alt reads 20 to 80 %"),
        (_NUCLEAR, "nipt", "0/1", (30, 1000, [], [10, 990], {"TLOD": 990.0}), "alt reads 80 % or more"),
        (_NUCLEAR, "mutect2", "0/1", (None, 1000, [], [900, 100], {}), "alt reads under 20 %"),
        (_NUCLEAR, "nipt", "0/1", (None, 7, [], [3, 4], {}), "too few reads"),
        # Without reads the genotype is all there is; no call and a reference call carry no share.
        (_NUCLEAR, "nipt", "0/1", (None, None, [], [], {}), "0/1"),
        (_NUCLEAR, "nipt", "./.", (None, 12, [], [12, 0], {}), "./."),
        (_NUCLEAR, "nipt", "0/0", (None, 30, [], [30, 0], {}), "0/0"),
        # The father's caller, in a NIPT's callset, writes a genotype (a GQ).
        (_NUCLEAR, "nipt", "0/1", (99, 100, [], [90, 10], {}), "0/1"),
        # So does every other caller, also one that writes no GQ.
        (_NUCLEAR, "freebayes", "1/1", (None, 63, [], [3, 60], {}), "1/1"),
        (_NUCLEAR, "glimpse2", "0|1", (None, 6, [0.5], [3, 3], {}), "0/1"),
        # A chrM call's genotype says nothing of its level, whatever the callset and with a GQ or without.
        (_CHRM, "mito", "0/1", (30, 500, [0.15], [425, 75], {"QUAL": 30.0}), "alt reads 2 to 20 %"),
        (_CHRM, "clair3", "0/1", (30, 500, [0.5], [250, 250], {}), "alt reads 20 to 80 %"),
        (_CHRM, "mito", "0|0|1|0", (None, 1000, [0.3], [700, 300], {}), "alt reads 20 to 80 %"),
        (_CHRM, "mito", "0/0", (12, 500, [0.35], [325, 175], {}), "alt reads 20 to 80 %"),
        # A sample below the level a heteroplasmy is shown from does not carry the variant there.
        (_CHRM, "clair3", "0/0", (30, 1000, [0.0], [1000, 0], {}), "alt reads under 2 %"),
        (_CHRM, "mito", "0/1", (None, 5, [0.2], [4, 1], {}), "too few reads"),
        # The highest level of an unsplit record, as the mtDNA page shows it.
        (_CHRM, "mito", "0/2", (30, 500, [0.0, 0.9], [50, 0, 450], {}), "alt reads 80 % or more"),
        # A table states the level and the depth alone.
        (_CHRM, "mito", "0/1", (None, 2000, [0.05], [], {}), "alt reads 2 to 20 %"),
        (_CHRM, "mito", "1", (None, 2000, [0.99], [], {}), "alt reads 80 % or more"),
        (_CHRM, "mito", "0/1", (None, 2000, [None], [], {}), "0/1"),
        (_CHRM, "mito", "./.", (None, None, [], [], {}), "./."),
    ],
)
def test_a_call_whose_genotype_says_no_share_is_read_from_its_reads(
    variant_id: str, source: str, genotype: str, reads: tuple[Any, ...], said: str
) -> None:
    state = changes._row_state(variant_id, source, ["PROBAND"], [genotype], [reads], [], [[]], [], [], "", None)
    assert state["genotypes"] == {"PROBAND": said}


def test_a_call_without_a_filter_of_its_own_is_read_by_its_sites() -> None:
    state = changes._row_state(
        _CHRM, "mito", ["PROBAND", "MOTHER", "FATHER1"], ["0/1"] * 3, [], [],
        [["strand_bias", "LowQual"], ["."], []], ["LowQual;strand_bias", "PASS"], [], "", None,
    )
    # A site holds a record's FILTER whole, a call its values: the same filters read alike.
    assert state["failed_filters"] == {
        "PROBAND": ["LowQual", "strand_bias"], "MOTHER": [], "FATHER1": ["LowQual", "strand_bias"],
    }


def _event(day: int, before: dict | None, after: dict | None, **values: Any) -> dict[str, Any]:
    return {"created_at": _SAVED + timedelta(days=day), "before": before, "after": after, "now_as": [], "analysis": None, **values}


def _listed(events: list[dict[str, Any]], stored: dict[str, Any], analysis: str | None = None) -> Any:
    """What the family's list says of a variant with ``events``, its rows ``stored`` now."""
    review = {
        "variant_id": "1-1000-A-G", "updated_at": _SAVED, "classification": None, "tags": ["acmg_class_4"], "note": None,
    }
    scope = analysis_scope(_TWO_ANALYSES, analysis) if analysis else WHOLE_FAMILY_SCOPE
    since = changes._since_last_save(review, {("small_variant", "1-1000-A-G"): events}, changes._SMALL_VARIANTS, scope)
    return changes._review_change(review, since, stored, changes._SMALL_VARIANTS, scope) if since else None


_HOM = {"clair3": _row({"PROBAND": "1/1", "MOTHER": "0/0"})}
_MOVED = {"variant_id": "1-1001-A-G", "source": "clair3"}


def test_the_imports_since_the_last_save_are_taken_together() -> None:
    assert _listed([_event(-1, _HET, _HOM)], _HOM) is None  # the review was saved on what it brought
    assert _listed([_event(1, _HET, _HOM), _event(2, _HOM, _HET)], _HET) is None  # brought back
    listed = _listed([_event(-1, {}, _HET), _event(1, _HET, _HOM), _event(3, _HOM, {}, now_as=[_MOVED])], {})
    assert (listed.status, listed.recorded_at) == ("gone", _SAVED + timedelta(days=3))
    assert listed.changes == ["clair3: no longer called (was MOTHER 0/0, PROBAND 0/1)"]
    assert (listed.class_shown, listed.now_as) == ("Likely pathogenic - class 4", [SameSvCallOut(**_MOVED)])


def test_the_rows_the_family_has_now_tell_whatever_brought_them() -> None:
    # An upload, or an import that adds a caller, records nothing: the variant it brings back is not gone.
    gone = [_event(1, _HET, {})]
    assert _listed(gone, _HET) is None
    listed = _listed(gone, {"deepvariant": _HET["clair3"]})
    assert (listed.status, listed.changes) == (
        "changed",
        [
            "clair3: no longer called (was MOTHER 0/0, PROBAND 0/1)",
            "deepvariant: now called (MOTHER 0/0, PROBAND 0/1)",
        ],
    )
    # So do the rows an import left that could not be compared.
    assert _listed([_event(1, _HET, _HET), _event(2, None, None)], _HOM).changes == ["clair3: PROBAND 0/1 → 1/1"]


def test_an_upload_between_the_save_and_the_import_counts_as_the_data_before_it() -> None:
    # The upload recorded nothing: that the import put back what it had changed is not known.
    assert _listed([_event(1, _HOM, _HET)], _HET).changes == ["clair3: PROBAND 1/1 → 0/1"]


def test_a_review_whose_rows_were_never_read_is_not_compared_or_its_variant_is_gone() -> None:
    # An import that stopped: what it replaced is not known, nor whether a later one put it back.
    events = [_event(1, None, None), _event(2, _HET, _HOM)]
    for since in (events[:1], events):
        listed = _listed(since, _HOM)
        assert (listed.status, listed.changes) == ("not_compared", [changes._NOT_COMPARED])
    listed = _listed(events[:1], {})
    assert (listed.status, listed.changes, listed.now_as) == ("gone", [changes._NOT_KNOWN_BEFORE], [])


def test_where_a_caller_placed_an_sv_stays_known_after_an_import_that_stopped() -> None:
    listed = _listed([_event(1, _HET, {}, now_as=[_MOVED]), _event(2, None, None)], {})
    assert (listed.status, listed.changes) == ("gone", ["clair3: no longer called (was MOTHER 0/0, PROBAND 0/1)"])
    assert listed.now_as == [SameSvCallOut(**_MOVED)]


@pytest.mark.parametrize(
    ("gone", "now_as", "after"),
    [(False, [], ""), (True, [_MOVED], ". It is no longer in the data. The same SV is called as 1-1001-A-G (clair3)")],
)
def test_the_event_says_what_the_overwrite_did(gone: bool, now_as: list[dict[str, str]], after: str) -> None:
    assert changes._event_summary(["clair3: PROBAND 0/1 → 1/1"], gone=gone, now_as=now_as) == (
        f"An overwrite import replaced the data of this reviewed variant: clair3: PROBAND 0/1 → 1/1{after}"
    )


def test_an_analysis_is_told_of_its_own_callsets() -> None:
    now = {**_HET, "haplotypecaller": _HOM["clair3"]}
    events = [
        _event(
            1,
            {**_HET, "haplotypecaller": _HET["clair3"]},
            now,
            now_as=[_MOVED, {"variant_id": "1-1002-A-G", "source": "haplotypecaller"}],
        )
    ]
    assert _listed(events, now, LR) is None
    listed = _listed(events, now, SR)
    assert (listed.analysis, listed.changes) == (SR, ["haplotypecaller: PROBAND 0/1 → 1/1"])
    assert [call.variant_id for call in listed.now_as] == ["1-1002-A-G"]


def test_a_variant_only_another_analysis_holds_after_a_stopped_import_is_gone_from_this_one() -> None:
    events = [_event(1, None, None, analysis=LR)]
    held = {"haplotypecaller": _HET["clair3"]}
    listed = _listed(events, held, LR)
    assert (listed.status, listed.changes) == ("gone", [changes._NOT_KNOWN_BEFORE])
    assert _listed(events, held, SR) is None


def test_an_import_of_one_analysis_that_could_not_be_compared_is_not_the_other_s() -> None:
    events = [_event(1, None, None, analysis=LR)]
    assert _listed(events, _HET, SR) is None
    # A family that holds no analysis is told of every import.
    for told in (_listed(events, _HET, LR), _listed(events, _HET)):
        assert told.status == "not_compared"
