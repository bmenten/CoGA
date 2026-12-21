"""Sequencing-QC threshold evaluation.

These are the rules that decide whether the interface reports a sequencing run as
inadequate, so the edge cases matter more than the happy path: an unmeasured metric, an
unconfigured metric, an inverted bound pair, and the direction of comparison.
"""

import pathlib

import pytest
from fastapi import HTTPException

from app.services.qc_threshold_service import (
    QC_METRICS,
    QC_METRICS_BY_KEY,
    create_qc_threshold_profile,
    evaluate_metric,
    evaluate_sequencing_qc,
    metric_value,
    worst_verdict,
)


# The QC block recorded for the reference PacBio HG002 run.
HG002_QC = {
    "report": "qc/nanoplot/HG002/HG002NanoPlot-report.html",
    "reads": {
        "read_length_n50": 14283.0,
        "median_read_quality": 32.1,
        "read_count": 5038912.0,
        "stdev_read_length": 5363.3,
    },
    "depth": {"mean_depth": 18.57, "mito_mean_depth": 1557.21},
}


def test_metric_catalogue_keys_match_their_paths() -> None:
    for metric in QC_METRICS:
        assert metric.path == tuple(metric.key.split("."))
        assert metric.label and metric.unit and metric.help_text


def test_metric_catalogue_has_no_duplicate_keys() -> None:
    assert len(QC_METRICS_BY_KEY) == len(QC_METRICS)


def test_metric_value_follows_the_dotted_path() -> None:
    assert metric_value(HG002_QC, QC_METRICS_BY_KEY["depth.mean_depth"]) == 18.57
    assert metric_value(HG002_QC, QC_METRICS_BY_KEY["reads.read_length_n50"]) == 14283.0
    # A metric the run did not report is absent, not zero.
    assert metric_value(HG002_QC, QC_METRICS_BY_KEY["reads.mean_percent_identity"]) is None
    assert metric_value(None, QC_METRICS_BY_KEY["depth.mean_depth"]) is None


def test_metric_value_rejects_non_numeric_and_boolean() -> None:
    # A bool is an int in Python; treating True as 1.0 would invent a measurement.
    assert metric_value({"depth": {"mean_depth": True}}, QC_METRICS_BY_KEY["depth.mean_depth"]) is None
    assert metric_value({"depth": {"mean_depth": "18.6"}}, QC_METRICS_BY_KEY["depth.mean_depth"]) is None


def test_unmeasured_or_unconfigured_metrics_are_skip_not_pass() -> None:
    # Not measured.
    assert evaluate_metric(None, direction="lower_is_worse", warn_value=20.0, error_value=10.0) == "skip"
    # Measured but no cut-off configured: it has not been checked, and reporting it as
    # a pass would claim a gate that does not exist.
    assert evaluate_metric(5.0, direction="lower_is_worse", warn_value=None, error_value=None) == "skip"


def test_lower_is_worse_boundaries() -> None:
    verdict = lambda value: evaluate_metric(
        value, direction="lower_is_worse", warn_value=20.0, error_value=10.0
    )
    assert verdict(25.0) == "pass"
    # Exactly on the bound passes — the bound is the accepted minimum.
    assert verdict(20.0) == "pass"
    assert verdict(19.9) == "warn"
    assert verdict(10.0) == "warn"
    assert verdict(9.9) == "fail"


def test_higher_is_worse_boundaries() -> None:
    verdict = lambda value: evaluate_metric(
        value, direction="higher_is_worse", warn_value=6000.0, error_value=8000.0
    )
    assert verdict(5000.0) == "pass"
    assert verdict(6000.0) == "pass"
    assert verdict(6001.0) == "warn"
    assert verdict(8000.0) == "warn"
    assert verdict(9000.0) == "fail"


def test_only_one_bound_configured_is_honoured() -> None:
    assert evaluate_metric(5.0, direction="lower_is_worse", warn_value=None, error_value=10.0) == "fail"
    assert evaluate_metric(15.0, direction="lower_is_worse", warn_value=20.0, error_value=None) == "warn"


def test_inverted_bounds_still_fail_rather_than_warn() -> None:
    # If a warn/error pair is somehow stored the wrong way round, a value below both must
    # not be softened to a warning. The error bound is tested first for exactly this.
    assert evaluate_metric(5.0, direction="lower_is_worse", warn_value=10.0, error_value=20.0) == "fail"


def test_worst_verdict_ranks_error_above_warn_above_pass() -> None:
    assert worst_verdict(["pass", "warn", "skip"]) == "warn"
    assert worst_verdict(["pass", "fail", "warn"]) == "fail"
    assert worst_verdict(["skip", "skip"]) == "skip"
    assert worst_verdict([]) == "skip"
    # A pass outranks skip: something was actually checked.
    assert worst_verdict(["skip", "pass"]) == "pass"


def test_evaluate_sequencing_qc_reports_overall_and_breached() -> None:
    thresholds = {
        # 18.57x is below the 20x warning but above the 10x error.
        "depth.mean_depth": {"warn_value": 20.0, "error_value": 10.0},
        "reads.read_length_n50": {"warn_value": 10000.0, "error_value": 6000.0},
    }

    result = evaluate_sequencing_qc(HG002_QC, thresholds)

    assert result is not None
    assert result["verdict"] == "warn"
    assert result["breached"] == ["depth.mean_depth"]
    by_key = {entry["metric_key"]: entry for entry in result["metrics"]}
    assert by_key["depth.mean_depth"]["verdict"] == "warn"
    assert by_key["reads.read_length_n50"]["verdict"] == "pass"
    # Reported but ungated metrics are present and marked skip, so the UI can show
    # the number without implying it was checked.
    assert by_key["depth.mito_mean_depth"]["verdict"] == "skip"


def test_evaluate_sequencing_qc_escalates_to_error() -> None:
    result = evaluate_sequencing_qc(
        HG002_QC, {"depth.mean_depth": {"warn_value": 30.0, "error_value": 25.0}}
    )

    assert result is not None
    assert result["verdict"] == "fail"
    assert result["breached"] == ["depth.mean_depth"]


def test_evaluate_sequencing_qc_only_includes_measured_metrics() -> None:
    result = evaluate_sequencing_qc(HG002_QC, {})

    assert result is not None
    measured = {entry["metric_key"] for entry in result["metrics"]}
    assert measured == {
        "depth.mean_depth",
        "depth.mito_mean_depth",
        "reads.read_length_n50",
        "reads.median_read_quality",
        "reads.read_count",
        "reads.stdev_read_length",
    }
    # No thresholds at all: nothing is judged, so the run is not claimed to pass.
    assert result["verdict"] == "skip"


def test_evaluate_sequencing_qc_returns_none_without_recorded_qc() -> None:
    assert evaluate_sequencing_qc(None, {}) is None
    assert evaluate_sequencing_qc({}, {}) is None
    # Nested-only content with no scalar the catalogue knows: nothing to evaluate.
    assert evaluate_sequencing_qc({"reads": {"quality_cutoffs": {"q20": {"reads": 1}}}}, {}) is None


def test_only_spread_duplicates_allele_errors_and_contamination_fail_on_the_high_side() -> None:
    # Everything else fails when it is too LOW. Pin the exceptions so a catalogue edit
    # cannot silently invert a comparison. The conventional NIPT's segment |z-score| and its
    # highest concordant implied fetal fraction are bounds of its result rule, read the same way:
    # a higher value is the finding. So is the gain bound of the segment calls.
    higher_is_worse = [metric.key for metric in QC_METRICS if metric.direction == "higher_is_worse"]
    assert higher_is_worse == [
        "reads.stdev_read_length",
        "alignment.duplicated_reads_percent",
        "pgt.allele_dropout_rate",
        "pgt.allele_dropin_rate",
        "mtdna.contamination",
        "cnipt.call_zscore",
        "cnipt.implied_ff_ratio_max",
        "segment_calls.gain_log2",
    ]


def test_the_conventional_nipt_bounds_are_its_rules_and_never_a_sequencing_qc_verdict() -> None:
    # The cNIPT result rule reads its bounds from its own profile and compares them itself
    # (cnipt_result); the sequencing-QC evaluator never judges them.
    cnipt = {metric.key for metric in QC_METRICS if metric.source == "cnipt"}
    assert cnipt == {
        "cnipt.fetal_fraction",
        "cnipt.call_zscore",
        "cnipt.implied_ff_ratio_min",
        "cnipt.implied_ff_ratio_max",
        "cnipt.sca_confidence",
        "cnipt.min_cnv_size",
    }
    result = evaluate_sequencing_qc(
        {"cnipt": {"fetal_fraction": 0.01}, "depth": {"mean_depth": 30.0}},
        {"cnipt.fetal_fraction": {"warn_value": None, "error_value": 0.04}},
    )
    assert result is not None
    assert [metric["metric_key"] for metric in result["metrics"]] == ["depth.mean_depth"]


def test_the_monogenic_nipt_gate_is_its_own_and_never_a_sequencing_qc_verdict() -> None:
    # The mNIPT QC gate reads its bound from its own profile and compares it itself
    # (nipt_qc_gate); the sequencing-QC evaluator never judges it.
    mnipt = [metric for metric in QC_METRICS if metric.source == "mnipt"]
    assert [(metric.key, metric.direction) for metric in mnipt] == [
        ("mnipt.expected_fetal_reads", "lower_is_worse")
    ]
    result = evaluate_sequencing_qc(
        {"mnipt": {"expected_fetal_reads": 10.0}, "depth": {"mean_depth": 30.0}},
        {"mnipt.expected_fetal_reads": {"warn_value": None, "error_value": 40.0}},
    )
    assert result is not None
    assert [metric["metric_key"] for metric in result["metrics"]] == ["depth.mean_depth"]


def test_mtdna_metrics_are_configured_here_but_evaluated_elsewhere() -> None:
    # Their cut-offs belong in the one admin place, but their values come from the
    # mitochondrial analysis' own coverage/contamination inputs, not from
    # samples.metadata["sequencing_qc"] — so the sequencing-QC evaluator must skip them
    # rather than reporting them as unmeasured.
    mtdna = {metric.key for metric in QC_METRICS if metric.source == "mtdna"}
    assert mtdna == {"mtdna.mean_depth", "mtdna.contamination"}

    result = evaluate_sequencing_qc(
        HG002_QC, {"mtdna.mean_depth": {"warn_value": 50.0, "error_value": 10.0}}
    )

    assert result is not None
    assert not any(entry["metric_key"].startswith("mtdna.") for entry in result["metrics"])


# --- mitochondrial QC reads the same configured cut-offs ------------------------------


def test_mito_sample_qc_uses_configured_limits_not_constants() -> None:
    from app.schemas import MitoDNACoverageOut
    from app.services.mitochondrial_analysis import _sample_qc

    coverage = MitoDNACoverageOut(mean_depth=30.0)

    # Depth 30x against a 50x warning limit.
    warned = _sample_qc({}, coverage, {"mtdna.mean_depth": {"warn_value": 50.0, "error_value": 10.0}})
    assert warned.status == "warn"
    assert any("50.0" in note for note in warned.notes)

    # The same depth against a stricter limit fails instead. Nothing about this verdict
    # is hard-coded in the analysis module.
    failed = _sample_qc({}, coverage, {"mtdna.mean_depth": {"warn_value": 60.0, "error_value": 40.0}})
    assert failed.status == "fail"


def test_mito_sample_qc_without_limits_is_not_assessed() -> None:
    """`skip` — not assessed — never `pass`, and never `unknown`."""
    from app.schemas import MitoDNACoverageOut
    from app.services.mitochondrial_analysis import _sample_qc

    # A measured sample with no configured cut-off must not be reported as passing a gate
    # that does not exist, nor judged by a hard-coded depth.
    verdict = _sample_qc({}, MitoDNACoverageOut(mean_depth=5.0), {})

    assert verdict.status == "skip"
    assert verdict.notes == []


def test_mito_contamination_fails_on_the_high_side() -> None:
    from app.schemas import MitoDNACoverageOut
    from app.services.mitochondrial_analysis import _sample_qc

    thresholds = {"mtdna.contamination": {"warn_value": 0.01, "error_value": 0.03}}
    coverage = MitoDNACoverageOut()

    def contaminated(level: float) -> dict:
        return {"package_sample_metadata": {"mtdna": {"contamination": level}}}

    assert _sample_qc(contaminated(0.005), coverage, thresholds).status == "pass"
    assert _sample_qc(contaminated(0.02), coverage, thresholds).status == "warn"
    assert _sample_qc(contaminated(0.05), coverage, thresholds).status == "fail"


# ---------------------------------------------------------------------------
# Adding a profile
# ---------------------------------------------------------------------------


class _FakeProfileSession:
    """Just enough session to exercise key derivation and the duplicate guard."""

    def __init__(self, existing_label: str | None = None) -> None:
        self.existing_label = existing_label
        self.committed = False

    async def execute(self, statement, params=None):
        existing = self.existing_label
        bound = params or {}

        class _Result:
            def scalar_one_or_none(self):
                return existing

            def mappings(self):
                class _M:
                    def one(self_inner):
                        return {
                            "id": "00000000-0000-0000-0000-000000000001",
                            "key": bound.get("key"),
                            "label": bound.get("label"),
                            "description": bound.get("description") or None,
                            "is_default": False,
                            "sort_order": 70,
                        }

                return _M()

        _ = str(statement)
        return _Result()

    async def commit(self):
        self.committed = True


@pytest.mark.asyncio
async def test_a_profile_key_is_derived_from_its_label() -> None:
    session = _FakeProfileSession()
    created = await create_qc_threshold_profile(session, label="Monogenic NIPT")

    # The key lands in a family's `qc_profile` metadata and in URLs, so it cannot
    # carry spaces or case.
    assert created["key"] == "monogenic_nipt"
    assert created["label"] == "Monogenic NIPT"
    assert session.committed


@pytest.mark.asyncio
async def test_a_duplicate_key_is_refused_rather_than_silently_reused() -> None:
    # Reusing an existing profile would apply someone else's cut-offs to a new assay.
    with pytest.raises(HTTPException) as excinfo:
        await create_qc_threshold_profile(_FakeProfileSession(existing_label="PGT"), label="PGT")
    assert excinfo.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "label",
    [
        # A profile needs a label.
        "",
        "   ",
        # One that yields no usable key: better a 400 than a profile nothing can reference.
        "!!!",
        "-",
        "x",
    ],
    ids=["empty", "blank", "punctuation", "dash", "one-character"],
)
async def test_a_profile_needs_a_label_that_yields_a_usable_key(label: str) -> None:
    session = _FakeProfileSession()
    with pytest.raises(HTTPException) as excinfo:
        await create_qc_threshold_profile(session, label=label)
    assert excinfo.value.status_code == 400
    assert session.committed is False


def test_the_seeded_profiles_ship_without_cut_offs() -> None:
    schema = (
        pathlib.Path(__file__).resolve().parents[1] / "db/schema/postgres/03_assay.sql"
    ).read_text(encoding="utf-8")

    # Every assay that is judged on a different footing needs its own profile —
    # a WGS depth bound would report every NIPT and PGT run as inadequate. The profile
    # of each analysis type is seeded: an unseeded one would be skipped without a word.
    from app.services.qc_threshold_service import ANALYSIS_QC_PROFILES

    for key in {"short_read_panel", *ANALYSIS_QC_PROFILES.values()}:
        assert f"'{key}'" in schema, key
    # And none of them ship a value: an invented cut-off would look authoritative
    # while never having been agreed by anyone.
    assert "INSERT INTO qc_thresholds" not in schema


# ---------------------------------------------------------------------------
# A cut-off change has to say why
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["", "   "])
async def test_a_cut_off_change_without_a_reason_is_refused(reason: str) -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    # The values either side are recorded automatically. What they cannot say is
    # whether a limit moved because a validation study supported it or because a run
    # was inconvenient — and that is the part a reviewer needs years later.
    with pytest.raises(HTTPException) as excinfo:
        await set_qc_threshold(
            _FakeProfileSession(),
            profile_key="default",
            metric_key="depth.mean_depth",
            warn_value=20,
            error_value=10,
            user_id=None,
            reason=reason,
        )
    assert excinfo.value.status_code == 400
    assert "reason" in excinfo.value.detail.lower()


# ---------------------------------------------------------------------------
# A cut-off change is recorded with the value it replaced
# ---------------------------------------------------------------------------


class _RecordingThresholdSession:
    """Answers the profile and previous-bounds lookups and records every statement.

    ``set_qc_threshold`` asks two questions before it writes: the profile's id
    (``scalar_one_or_none``) and the bounds currently in force (``mappings().first()``).
    ``previous`` is the answer to the second; None means the metric had no cut-off.
    ``profile_id`` is the answer to the first; None means no profile has that key.
    """

    def __init__(
        self,
        previous: dict | None = None,
        profile_id: str | None = "00000000-0000-0000-0000-000000000009",
    ) -> None:
        self.previous = previous
        self.profile_id = profile_id
        self.statements: list[tuple[str, dict]] = []
        self.commits = 0

    async def execute(self, statement, params=None):
        self.statements.append((" ".join(str(statement).split()), dict(params or {})))
        previous = self.previous
        profile_id = self.profile_id

        class _Result:
            def scalar_one_or_none(self_inner):
                return profile_id

            def mappings(self_inner):
                class _M:
                    def first(self_m):
                        return previous

                return _M()

        return _Result()

    async def commit(self) -> None:
        self.commits += 1

    def written(self, verb_and_table: str) -> list[dict]:
        return [params for sql, params in self.statements if sql.startswith(verb_and_table + " ")]


_ACTOR = {"user_id": "11111111-1111-1111-1111-111111111111", "user_email": "qa@example.org"}


@pytest.mark.asyncio
async def test_a_cut_off_edit_records_the_replaced_value_and_its_reason() -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    session = _RecordingThresholdSession(previous={"warn_value": 20.0, "error_value": 10.0})
    await set_qc_threshold(
        session,
        profile_key="default",
        metric_key="depth.mean_depth",
        warn_value=25,
        error_value=12,
        reason="  Raised per the WGS validation report  ",
        **_ACTOR,
    )

    # One history row carries both sides of the edit, who made it and why — the part
    # the request log cannot reconstruct, having no prior value.
    [change] = session.written("INSERT INTO qc_threshold_changes")
    assert change == {
        "profile_key": "default",
        "metric_key": "depth.mean_depth",
        "previous_warn_value": 20.0,
        "previous_error_value": 10.0,
        "warn_value": 25,
        "error_value": 12,
        "user_id": _ACTOR["user_id"],
        "user_email": _ACTOR["user_email"],
        "reason": "Raised per the WGS validation report",
    }
    # The new limit and its history row land in one transaction.
    [upsert] = session.written("INSERT INTO qc_thresholds")
    assert (upsert["warn_value"], upsert["error_value"]) == (25, 12)
    # The comparison direction comes from the metric catalogue, never from the request.
    assert upsert["direction"] == QC_METRICS_BY_KEY["depth.mean_depth"].direction
    assert session.commits == 1


@pytest.mark.asyncio
async def test_a_first_cut_off_records_that_there_was_none_before() -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    session = _RecordingThresholdSession(previous=None)
    await set_qc_threshold(
        session,
        profile_key="pgt",
        metric_key="depth.mean_depth",
        warn_value=30,
        error_value=None,
        reason="First limit, per the PGT validation report",
        **_ACTOR,
    )

    [change] = session.written("INSERT INTO qc_threshold_changes")
    assert (change["previous_warn_value"], change["previous_error_value"]) == (None, None)
    assert (change["warn_value"], change["error_value"]) == (30, None)


@pytest.mark.asyncio
async def test_clearing_a_cut_off_is_recorded_like_any_other_edit() -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    session = _RecordingThresholdSession(previous={"warn_value": 20.0, "error_value": 10.0})
    await set_qc_threshold(
        session,
        profile_key="default",
        metric_key="depth.mean_depth",
        warn_value=None,
        error_value=None,
        reason="Limit withdrawn pending revalidation",
        **_ACTOR,
    )

    # Removing a limit changes what the interface reports as a failed run just as
    # much as moving it, so it leaves the same trace.
    assert len(session.written("DELETE FROM qc_thresholds")) == 1
    [change] = session.written("INSERT INTO qc_threshold_changes")
    assert (change["previous_warn_value"], change["previous_error_value"]) == (20.0, 10.0)
    assert (change["warn_value"], change["error_value"]) == (None, None)
    assert change["reason"] == "Limit withdrawn pending revalidation"
    assert session.commits == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("warn_value", "error_value", "reason"),
    [
        (25, 12, "   "),  # no reason
        (10, 20, "Tightened"),  # a warning below the error bound for a lower-is-worse metric
    ],
)
async def test_a_refused_cut_off_change_writes_nothing(warn_value, error_value, reason) -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    session = _RecordingThresholdSession(previous={"warn_value": 20.0, "error_value": 10.0})
    with pytest.raises(HTTPException) as excinfo:
        await set_qc_threshold(
            session,
            profile_key="default",
            metric_key="depth.mean_depth",
            warn_value=warn_value,
            error_value=error_value,
            reason=reason,
            **_ACTOR,
        )

    assert excinfo.value.status_code == 400
    assert session.written("INSERT INTO qc_thresholds") == []
    assert session.written("INSERT INTO qc_threshold_changes") == []
    assert session.commits == 0


# ---------------------------------------------------------------------------
# The software fixes which metrics take a limit, and the failing side of each
# ---------------------------------------------------------------------------

# Keys that are no metric of the catalogue: a made-up one, the two the catalogue leaves out
# on purpose (a duplicate of an aligned yield and a per-bucket structure), a catalogue key
# in other capitals, and none at all.
_NOT_IN_THE_CATALOGUE = [
    "depth.median_depth",
    "depth.total_bases",
    "reads.quality_cutoffs",
    "Depth.Mean_Depth",
    "",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("metric_key", _NOT_IN_THE_CATALOGUE)
@pytest.mark.parametrize(("warn_value", "error_value"), [(20.0, 10.0), (None, None)])
async def test_a_limit_on_a_metric_outside_the_catalogue_is_refused_before_anything_is_read(
    metric_key: str, warn_value: float | None, error_value: float | None
) -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    # An operator cannot add a metric, so no limit can name one the parsers do not emit
    # or whose failing side the software does not know; nor can one be cleared.
    assert metric_key not in QC_METRICS_BY_KEY
    session = _RecordingThresholdSession(previous=None)
    with pytest.raises(HTTPException) as excinfo:
        await set_qc_threshold(
            session,
            profile_key="default",
            metric_key=metric_key,
            warn_value=warn_value,
            error_value=error_value,
            reason="Per the validation report",
            **_ACTOR,
        )

    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == f"Unknown QC metric: {metric_key}"
    assert session.statements == []
    assert session.commits == 0


@pytest.mark.asyncio
async def test_every_catalogue_metric_takes_a_limit_stored_with_its_own_failing_side() -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    for metric in QC_METRICS:
        # A pair the right way round for the metric's side, of the sign its cut-offs must have.
        warn_value, error_value = (20.0, 10.0) if metric.direction == "lower_is_worse" else (10.0, 20.0)
        if metric.sign == "negative":
            warn_value, error_value = -error_value, -warn_value
        session = _RecordingThresholdSession(previous=None)
        await set_qc_threshold(
            session,
            profile_key="default",
            metric_key=metric.key,
            warn_value=warn_value,
            error_value=error_value,
            reason="Per the validation report",
            **_ACTOR,
        )

        [upsert] = session.written("INSERT INTO qc_thresholds")
        assert upsert["metric_key"] == metric.key
        assert upsert["direction"] == metric.direction, metric.key
        assert (upsert["warn_value"], upsert["error_value"]) == (warn_value, error_value)
        assert session.commits == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("metric_key", "warn_value", "error_value", "detail"),
    [
        (
            "depth.mean_depth",
            10.0,
            20.0,
            "For 'Mean depth' a lower value is worse, so the warning bound must be greater than "
            "or equal to the error bound",
        ),
        (
            "alignment.duplicated_reads_percent",
            30.0,
            20.0,
            "For 'Duplicate reads' a higher value is worse, so the warning bound must be less than "
            "or equal to the error bound",
        ),
    ],
)
async def test_a_warning_limit_beyond_the_error_limit_is_refused_on_either_side(
    metric_key: str, warn_value: float, error_value: float, detail: str
) -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    # Such a pair could never warn: the error limit would be crossed first.
    session = _RecordingThresholdSession(previous={"warn_value": 25.0, "error_value": 25.0})
    with pytest.raises(HTTPException) as excinfo:
        await set_qc_threshold(
            session,
            profile_key="default",
            metric_key=metric_key,
            warn_value=warn_value,
            error_value=error_value,
            reason="Per the validation report",
            **_ACTOR,
        )

    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == detail
    assert session.written("INSERT INTO qc_thresholds") == []
    assert session.written("INSERT INTO qc_threshold_changes") == []
    assert session.commits == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("metric_key", ["depth.mean_depth", "alignment.duplicated_reads_percent"])
async def test_a_warning_limit_equal_to_the_error_limit_is_accepted(metric_key: str) -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    session = _RecordingThresholdSession(previous=None)
    await set_qc_threshold(
        session,
        profile_key="default",
        metric_key=metric_key,
        warn_value=15.0,
        error_value=15.0,
        reason="One limit: below it the run fails",
        **_ACTOR,
    )

    [upsert] = session.written("INSERT INTO qc_thresholds")
    assert (upsert["warn_value"], upsert["error_value"]) == (15.0, 15.0)
    assert session.commits == 1


@pytest.mark.asyncio
async def test_a_limit_in_a_profile_that_does_not_exist_is_refused() -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    session = _RecordingThresholdSession(previous=None, profile_id=None)
    with pytest.raises(HTTPException) as excinfo:
        await set_qc_threshold(
            session,
            profile_key="no_such_assay",
            metric_key="depth.mean_depth",
            warn_value=20.0,
            error_value=10.0,
            reason="Per the validation report",
            **_ACTOR,
        )

    assert excinfo.value.status_code == 404
    assert excinfo.value.detail == "Unknown QC threshold profile: no_such_assay"
    assert session.written("INSERT INTO qc_thresholds") == []
    assert session.written("INSERT INTO qc_threshold_changes") == []
    assert session.commits == 0


@pytest.mark.asyncio
async def test_the_limit_records_the_user_who_changed_it_last() -> None:
    from app.services.qc_threshold_service import set_qc_threshold

    session = _RecordingThresholdSession(previous={"warn_value": 20.0, "error_value": 10.0})
    await set_qc_threshold(
        session,
        profile_key="default",
        metric_key="depth.mean_depth",
        warn_value=22.0,
        error_value=11.0,
        reason="Per the validation report",
        **_ACTOR,
    )

    # The limit row names its last editor (`updated_by`), the history row the editor of
    # each change.
    [upsert] = session.written("INSERT INTO qc_thresholds")
    assert upsert["user_id"] == _ACTOR["user_id"]
    [change] = session.written("INSERT INTO qc_threshold_changes")
    assert (change["user_id"], change["user_email"]) == (_ACTOR["user_id"], _ACTOR["user_email"])


class _ProfileRowsSession:
    """Answers ``list_qc_threshold_profiles``'s one query with the rows given."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    async def execute(self, statement, params=None):
        rows = self.rows

        class _Result:
            def mappings(self_inner):
                return iter(rows)

        return _Result()


@pytest.mark.asyncio
async def test_the_profiles_list_each_profile_with_its_limits() -> None:
    from app.services.qc_threshold_service import list_qc_threshold_profiles

    def row(profile: str, metric_key: str | None, warn=None, error=None) -> dict:
        return {
            "id": f"id-{profile}",
            "key": profile,
            "label": profile.upper(),
            "description": None,
            "is_default": profile == "default",
            "sort_order": 10 if profile == "default" else 20,
            "metric_key": metric_key,
            "warn_value": warn,
            "error_value": error,
        }

    profiles = await list_qc_threshold_profiles(
        _ProfileRowsSession(
            [
                row("default", "alignment.duplicated_reads_percent", 20.0, 30.0),
                row("default", "depth.mean_depth", 20.0, 10.0),
                # A profile without limits: the LEFT JOIN's one row with no metric.
                row("pgt", None),
            ]
        )
    )

    assert [(profile["key"], profile["is_default"]) for profile in profiles] == [("default", True), ("pgt", False)]
    assert profiles[1]["thresholds"] == []
    duplicates, depth = profiles[0]["thresholds"]
    assert duplicates == {
        "metric_key": "alignment.duplicated_reads_percent",
        "label": "Duplicate reads",
        "unit": "%",
        "direction": "higher_is_worse",
        "warn_value": 20.0,
        "error_value": 30.0,
    }
    assert (depth["label"], depth["unit"], depth["direction"]) == ("Mean depth", "x", "lower_is_worse")


class _QueuedRowsSession:
    """Answers each statement with the next list of rows; records the statements."""

    def __init__(self, *answers: list[dict]) -> None:
        self.answers = list(answers)
        self.statements: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):
        self.statements.append((" ".join(str(statement).split()), dict(params or {})))
        rows = self.answers.pop(0)

        class _Result:
            def mappings(self_inner):
                class _Rows(list):
                    def first(self_rows):
                        return self_rows[0] if self_rows else None

                return _Rows(rows)

        return _Result()


@pytest.mark.asyncio
@pytest.mark.parametrize(("asked", "bound"), [(25, 25), ("7", 7), (0, 1), (-3, 1), (10_000, 500)])
async def test_the_history_of_cut_off_edits_is_read_newest_first_with_a_bounded_limit(asked, bound) -> None:
    from app.services.qc_threshold_service import list_qc_threshold_changes

    change = {"profile_key": "default", "metric_key": "depth.mean_depth", "reason": "Per the validation report"}
    session = _QueuedRowsSession([change])

    assert await list_qc_threshold_changes(session, limit=asked) == [change]
    [(sql, params)] = session.statements
    # The limit is an int-coerced parameter between 1 and 500, never interpolated.
    assert params == {"limit": bound}
    assert sql.endswith("ORDER BY changed_at DESC LIMIT :limit")




# --- The cut-offs of one analysis, bound by bound (the owner's decisions of 2026-11-19 and
# 2026-11-20) ------------------------------------------------------------------------------


class _ProfilesSession:
    """Answers resolve_analysis_qc_thresholds' reads: the family's named profile, the profiles
    by key, the default, and each profile's cut-offs. Records the statements."""

    def __init__(self, family_profile: str | None, cut_offs: dict[str, dict[str, tuple]]) -> None:
        self.family_profile = family_profile
        self.cut_offs = cut_offs
        self.profiles = {
            key: {"key": key, "label": key.replace("_", " ").title(), "id": f"id-{key}"} for key in cut_offs
        }
        self.statements: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):
        from types import SimpleNamespace

        sql, params = str(statement), params or {}
        self.statements.append((" ".join(sql.split()), dict(params)))
        if "metadata ->> 'qc_profile'" in sql:
            return SimpleNamespace(scalar_one_or_none=lambda: self.family_profile)
        if "WHERE key = :key" in sql:
            row = self.profiles.get(params["key"])
            return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: row))
        if "WHERE is_default" in sql:
            return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: self.profiles.get("default")))
        key = params["profile_id"].removeprefix("id-")
        rows = [
            {"metric_key": metric, "warn_value": warn, "error_value": error}
            for metric, (warn, error) in self.cut_offs[key].items()
            # The query reads only the metrics with a bound set.
            if warn is not None or error is not None
        ]
        return SimpleNamespace(mappings=lambda: rows)


def _bounds(warn, warn_profile, error, error_profile) -> dict:
    return {"warn_value": warn, "error_value": error, "warn_profile_key": warn_profile, "error_profile_key": error_profile}


@pytest.mark.asyncio
async def test_each_bound_takes_the_analysis_cut_off_else_the_familys_else_the_default() -> None:
    from app.services.qc_threshold_service import resolve_analysis_qc_thresholds

    session = _ProfilesSession(
        "lab_trio",
        {
            "short_read_wgs": {"depth.mean_depth": (30.0, 20.0)},
            "lab_trio": {"depth.mean_depth": (12.0, 8.0), "reads.read_length_n50": (10_000.0, None)},
            "default": {"depth.mean_depth": (15.0, 10.0), "reads.median_read_quality": (20.0, 15.0)},
        },
    )
    resolved = await resolve_analysis_qc_thresholds(session, family_uuid="u1", analysis="short_read_wgs")

    assert [profile["key"] for profile in resolved["profiles"]] == ["short_read_wgs", "lab_trio", "default"]
    assert resolved["thresholds"] == {
        # QA set short-read cut-offs for depth: both bounds judge the short-read analysis.
        "depth.mean_depth": _bounds(30.0, "short_read_wgs", 20.0, "short_read_wgs"),
        # None there for N50: the family's named profile's warning; no profile sets an error.
        "reads.read_length_n50": _bounds(10_000.0, "lab_trio", None, None),
        # Nor there for read quality: the default's.
        "reads.median_read_quality": _bounds(20.0, "default", 15.0, "default"),
    }


@pytest.mark.asyncio
async def test_a_warning_only_cut_off_of_the_analysis_keeps_the_defaults_error_bound() -> None:
    from app.services.qc_threshold_service import resolve_analysis_qc_thresholds

    # The long-read profile sets a warning for depth and no error; the default sets both. A
    # long-read sample at 4x fails on the default's error bound, never only warns.
    session = _ProfilesSession(
        None,
        {
            "long_read_wgs": {"depth.mean_depth": (20.0, None), "reads.read_length_n50": (None, 5_000.0)},
            "default": {"depth.mean_depth": (15.0, 10.0), "reads.read_length_n50": (12_000.0, 3_000.0)},
        },
    )
    resolved = await resolve_analysis_qc_thresholds(session, family_uuid="u1", analysis="long_read_wgs")

    assert resolved["thresholds"] == {
        "depth.mean_depth": _bounds(20.0, "long_read_wgs", 10.0, "default"),
        # An error-only cut-off of the analysis keeps the default's warning the same way.
        "reads.read_length_n50": _bounds(12_000.0, "default", 5_000.0, "long_read_wgs"),
    }
    low = {"depth": {"mean_depth": 4.0}, "reads": {"read_length_n50": 8_000.0}}
    by_key = {metric["metric_key"]: metric for metric in evaluate_sequencing_qc(low, resolved["thresholds"])["metrics"]}
    assert by_key["depth.mean_depth"]["verdict"] == "fail"
    assert (by_key["depth.mean_depth"]["warn_profile_key"], by_key["depth.mean_depth"]["error_profile_key"]) == (
        "long_read_wgs",
        "default",
    )
    assert by_key["reads.read_length_n50"]["verdict"] == "warn"


@pytest.mark.asyncio
async def test_an_adaptive_sampling_run_is_judged_on_its_targets_never_by_a_whole_genome_depth_cut_off() -> None:
    from app.services.qc_threshold_service import ANALYSIS_QC_PROFILES, resolve_analysis_qc_thresholds

    assert ANALYSIS_QC_PROFILES["long_read_adaptive_sampling"] == "long_read_adaptive_sampling"
    # QA set a whole-genome depth cut-off in the default profile and on-target and chrM cut-offs
    # in the adaptive-sampling profile (synthetic values).
    session = _ProfilesSession(
        None,
        {
            "long_read_adaptive_sampling": {
                "depth.target_mean_depth": (20.0, 15.0),
                "depth.mito_mean_depth": (200.0, 100.0),
            },
            "default": {"depth.mean_depth": (20.0, 10.0)},
        },
    )
    resolved = await resolve_analysis_qc_thresholds(
        session, family_uuid="u1", analysis="long_read_adaptive_sampling"
    )

    assert [profile["key"] for profile in resolved["profiles"]] == ["long_read_adaptive_sampling", "default"]
    # The sample's QC as a targeted run records it: its depth over the targets, no genome-wide
    # depth (family_package_qc.parse_mosdepth_summary_text).
    targeted = {"depth": {"target_mean_depth": 32.0, "mito_mean_depth": 150.0}}
    evaluation = evaluate_sequencing_qc(targeted, resolved["thresholds"])
    by_key = {metric["metric_key"]: metric for metric in evaluation["metrics"]}

    assert set(by_key) == {"depth.target_mean_depth", "depth.mito_mean_depth"}
    assert by_key["depth.target_mean_depth"]["verdict"] == "pass"
    assert by_key["depth.target_mean_depth"]["label"] == "On-target mean depth"
    assert (by_key["depth.mito_mean_depth"]["verdict"], by_key["depth.mito_mean_depth"]["warn_profile_key"]) == (
        "warn",
        "long_read_adaptive_sampling",
    )
    assert evaluation["verdict"] == "warn"


@pytest.mark.asyncio
async def test_bounds_mixed_from_two_profiles_in_the_wrong_order_still_fail() -> None:
    from app.services.qc_threshold_service import resolve_analysis_qc_thresholds

    # The analysis warns below 5x, the default fails below 10x: neither profile alone would hold
    # this pair, and 7x fails on the error bound, tested first.
    session = _ProfilesSession(None, {"pgt": {"depth.mean_depth": (5.0, None)}, "default": {"depth.mean_depth": (12.0, 10.0)}})
    resolved = await resolve_analysis_qc_thresholds(session, family_uuid="u1", analysis="pgt")

    assert resolved["thresholds"]["depth.mean_depth"] == _bounds(5.0, "pgt", 10.0, "default")
    assert evaluate_sequencing_qc({"depth": {"mean_depth": 7.0}}, resolved["thresholds"])["verdict"] == "fail"


@pytest.mark.asyncio
async def test_an_analysis_without_a_profile_of_its_own_reads_the_familys_and_the_default() -> None:
    from app.services.qc_threshold_service import ANALYSIS_QC_PROFILES, resolve_analysis_qc_thresholds

    assert ANALYSIS_QC_PROFILES["monogenic_nipt"] == "nipt_monogenic"
    session = _ProfilesSession(None, {"default": {"depth.mean_depth": (15.0, 10.0)}, "long_read_wgs": {}})
    for analysis in ("unspecified", "long_read_wgs"):
        resolved = await resolve_analysis_qc_thresholds(session, family_uuid="u1", analysis=analysis)
        # An empty profile of its own adds nothing: the default's cut-off stands.
        assert resolved["thresholds"] == {"depth.mean_depth": _bounds(15.0, "default", 10.0, "default")}
    assert await resolve_analysis_qc_thresholds(None, family_uuid="u1", analysis="pgt") == {
        "profiles": [],
        "thresholds": {},
    }


@pytest.mark.asyncio
async def test_without_an_analysis_each_bound_takes_the_familys_profile_else_the_default() -> None:
    from app.services.qc_threshold_service import resolve_analysis_qc_thresholds

    # The family names the PGT profile; it sets a warning for depth alone.
    session = _ProfilesSession(
        "pgt",
        {"pgt": {"depth.mean_depth": (20.0, None)}, "default": {"depth.mean_depth": (15.0, 10.0), "mtdna.mean_depth": (100.0, 50.0)}},
    )
    resolved = await resolve_analysis_qc_thresholds(session, family_uuid="family-uuid", analysis=None)

    assert [profile["key"] for profile in resolved["profiles"]] == ["pgt", "default"]
    assert resolved["thresholds"] == {
        "depth.mean_depth": _bounds(20.0, "pgt", 10.0, "default"),
        "mtdna.mean_depth": _bounds(100.0, "default", 50.0, "default"),
    }
    assert session.statements[0][1] == {"family_uuid": "family-uuid"}


@pytest.mark.asyncio
async def test_a_family_profile_that_does_not_exist_leaves_the_default() -> None:
    from app.services.qc_threshold_service import resolve_analysis_qc_thresholds

    # A key no profile has: a typo does not opt a family out of its QC gate (REQ-QC-004).
    session = _ProfilesSession("pgt_typo", {"default": {"depth.mean_depth": (20.0, 10.0)}})
    resolved = await resolve_analysis_qc_thresholds(session, family_uuid="family-uuid", analysis=None)

    assert [profile["key"] for profile in resolved["profiles"]] == ["default"]
    assert resolved["thresholds"] == {"depth.mean_depth": _bounds(20.0, "default", 10.0, "default")}


@pytest.mark.asyncio
async def test_without_any_profile_no_cut_off_applies() -> None:
    from app.services.qc_threshold_service import resolve_analysis_qc_thresholds

    session = _ProfilesSession(None, {})
    nothing = {"profiles": [], "thresholds": {}}

    assert await resolve_analysis_qc_thresholds(session, family_uuid="family-uuid", analysis=None) == nothing
    # Every metric then evaluates to skip: never a pass of a gate that was not consulted.
    assert evaluate_sequencing_qc(HG002_QC, nothing["thresholds"])["verdict"] == "skip"


def test_a_verdict_names_the_profile_each_bound_came_from() -> None:
    evaluation = evaluate_sequencing_qc(
        HG002_QC, {"depth.mean_depth": _bounds(20.0, "long_read_wgs", 10.0, "default")}
    )
    by_key = {metric["metric_key"]: metric for metric in evaluation["metrics"]}
    depth = by_key["depth.mean_depth"]
    assert (depth["verdict"], depth["warn_profile_key"], depth["error_profile_key"]) == ("warn", "long_read_wgs", "default")
    # A metric no profile sets a cut-off for names none.
    assert (by_key["reads.read_length_n50"]["warn_profile_key"], by_key["reads.read_length_n50"]["error_profile_key"]) == (
        None,
        None,
    )
