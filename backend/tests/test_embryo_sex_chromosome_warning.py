"""An embryo's sex check warns of a large gain or loss called on its chrX or chrY (REQ-QC-001).

The check reads the sex from the chrX genotypes, or from the reads' chrY/chrX ratio: neither tells X0
from XX, or XXY from XY. The calls are those that stand beside the embryo's results
(``pgt_copy_number``), read here as stubbed; ``e2e/test_e2e_signed_pgt_analysis.py`` runs the real ones
through to the signed record.
"""

from __future__ import annotations

import pytest

from backend.app.schemas.pgt import PgtCopyNumberOut
from backend.app.schemas.signed_record_base import Unavailable
from backend.app.services import pgt_copy_number, sample_integrity_service
from backend.app.services.report_signout_service import _canonical_sample_qc
from backend.app.services.sample_integrity_qc import SampleIntegrityReport, SexCheck
from backend.app.services.signout_gate_messages import _failed_qc_checks, _unverifiable_swap_checks, _warning_qc_checks
from backend.tests.test_sample_integrity_service import (
    _NGSBITS,
    NONE_CALLED,
    _copgtm_context,
    _copgtm_qc,
    _ngsbits_metadata,
    _nothing_kept,  # noqa: F401 - the fixture that keeps no report between two tests
)

MB = 1_000_000
UNREAD = Unavailable(unavailable=pgt_copy_number.UNAVAILABLE)
FINDING = "Its copy-number calls hold a loss of 152.0 Mb on chrX; judge its sex chromosomes on its tracks."


def _called(chrom: str, change: str = "loss") -> PgtCopyNumberOut:
    call = {"source": "qdnaseq", "start": 3 * MB, "end": 155 * MB, "log2_ratio": -1.0, "expected_log2": 0.0, "iscn": None}
    changes = [{"chr": chrom, "change": change, "calls": [call]}]
    return PgtCopyNumberOut.model_validate(
        {
            "longer_than": 10 * MB,
            "embryos": [{"sample": "EMB1", "callers": [], "changes": changes, "shorter_calls": 0}],
        }
    )


def _embryo(report: SampleIntegrityReport) -> SexCheck:
    return next(check for check in report.sex_checks if check.sample_id == "EMB1")


@pytest.mark.parametrize("recorded", ["und", "female"])
def test_a_pass_becomes_a_warning_that_says_why(monkeypatch: pytest.MonkeyPatch, recorded: str) -> None:
    # The reads of an X0 embryo read female: it passed, whether or not its sex was recorded.
    context = _copgtm_context(_NGSBITS, {"EMB1": recorded})
    passed = _copgtm_qc(monkeypatch, context)
    warned = _copgtm_qc(monkeypatch, context, _called("X"))
    assert (_embryo(passed).status, _embryo(warned).status) == ("pass", "warn")
    assert _embryo(warned).message == f"{_embryo(passed).message} {FINDING}"
    # The sex read stands, and so does every other check.
    assert _embryo(warned).inferred_sex == "female"
    assert [c for c in warned.sex_checks if c.sample_id != "EMB1"] == [c for c in passed.sex_checks if c.sample_id != "EMB1"]
    assert (passed.overall_status, warned.overall_status, warned.notes) == ("pass", "warn", [])
    # Sign-out lists the warning, and does not wait for a reason: it is no failure and no missing check.
    qc = _canonical_sample_qc(warned)
    [listed] = _warning_qc_checks(qc, [])
    assert listed.startswith("Sample EMB1: ") and listed.endswith(FINDING)
    assert _failed_qc_checks(qc) == [] and _unverifiable_swap_checks(qc) == []


def test_a_change_on_an_autosome_leaves_the_sex_check_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _copgtm_context(_NGSBITS)
    assert _copgtm_qc(monkeypatch, context, _called("21", "gain")) == _copgtm_qc(monkeypatch, context, NONE_CALLED)


def test_a_mismatch_stays_a_failure_and_names_the_change_too(monkeypatch: pytest.MonkeyPatch) -> None:
    metadata = {**_NGSBITS, "EMB1": _ngsbits_metadata("male", 10500, 100000, "0.1050")}
    check = _embryo(_copgtm_qc(monkeypatch, _copgtm_context(metadata, {"EMB1": "female"}), _called("X")))
    assert check.status == "fail"
    assert "possible sample swap" in check.message and check.message.endswith(FINDING)


def test_an_embryo_whose_sex_was_not_read_is_still_named_as_unchecked(monkeypatch: pytest.MonkeyPatch) -> None:
    # The calls say nothing of its sex: the note that it was not checked stays beside the warning.
    context = _copgtm_context({sample: stored for sample, stored in _NGSBITS.items() if sample != "EMB1"})
    unread, called = _copgtm_qc(monkeypatch, context), _copgtm_qc(monkeypatch, context, _called("X"))
    assert (_embryo(unread).status, _embryo(called).status) == ("skip", "warn")
    assert called.notes == unread.notes and "EMB1" in called.notes[0]


def test_calls_that_could_not_be_read_are_said_and_no_pass_hides_it(monkeypatch: pytest.MonkeyPatch) -> None:
    report = _copgtm_qc(monkeypatch, _copgtm_context(_NGSBITS), UNREAD)
    assert report.notes == [sample_integrity_service.SEX_CHROMOSOME_CALLS_UNREAD_NOTE]
    assert (_embryo(report).status, report.overall_status) == ("pass", "warn")
    # A sign-out check built meanwhile is not kept (``signout_check``).
    assert sample_integrity_service.READ_FAILURE_NOTES.issuperset(report.notes)
