"""Signing a family's analysis out (``services/report_signout_service.py``): its gates, the signed
record and its chain, and the check of the report against the latest record.

The sections, in order: the signer's role (TF-06 H15); the assembly-scope gate (TF-06 H12); a
family whose data is being
written (TF-06 H16); a family made again under its ID; an analysis signed out again, with the reason
(REQ-TRACE-028); the evidence-drift gate and
the content hash; the Sample-QC gate, its could-not-run checks and the reasons it names; the sequencing QC cut-offs and what a record could not capture; the
incomplete-import gate and imports that stopped part-way; reading a signed version; the gate of
abnormal repeat and Paraphase calls without a review (REQ-TRACE-016); the HPO release; the
reported SVs' evidence (REQ-TRACE-014); the signed analysis record's sections, its NIPT and PGT
parts and the repeat calls' warnings; the report code; and what is frozen as reported.
Every acknowledgement is given as the sign-out dialogs give it (``_signout_dialogs.py``). The
gates' fingerprints over what each dialog showed are in test_signout_acknowledges_what_was_shown.py.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import itertools
import json
import types
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend.app.schemas import ReportSignoutDetail, ReportSignoutRequest
from backend.app.schemas.signed_record import (
    ReportSnapshotBody,
    SnapshotImportIncomplete,
    SnapshotPackageSourceChange,
    SnapshotReportedStructuralVariant,
    SnapshotReportedVariant,
    SnapshotUnfinishedImport,
)
from backend.app.schemas.signed_record_findings import SnapshotUnreviewedFinding
from backend.app.schemas.signed_record_qc import SnapshotSampleQc
from backend.app.schemas.traceability import ReportOutcome
from backend.app.services import annotation_manifest_service as ams
from backend.app.services import family_package_jobs
from backend.app.services import family_package_flags, family_package_marks
from backend.app.services import (
    report_signout_service as rss,
    signout_gate_messages as sgm,
    signout_import_state,
    signout_queries as sq,
)
from backend.app.services import signout_check as check
from backend.app.services.access_control import SIGN_OUT_ROLE_DETAIL
from backend.app.services.access_control import RecordNotVisible
from backend.app.services.family_package_flags import ImportMarkShapeError
from backend.app.services.nipt_quality_checks import PLASMA_PROFILE_VERDICTS
from backend.app.services.report_code import parse_report_code, report_code
from backend.app.services.signed_record_findings import FINDING_KINDS
from backend.app.services.signed_record_sections import PGT_RELATIVES_UNREAD, RECORD_SECTIONS, RecordSections
from backend.app.services.signout_indications import RelativesUnread
from backend.app.services.family_package_records import package_sources
from backend.app.services.analysis_reviews import read_scoped_reviews
from backend.app.services.analysis_scope import AnalysisScope, review_belongs
from backend.app.services.signout_reviews import SignoutReviews
from backend.app.services.signout_scope import WHOLE_FAMILY, SignoutScope
from backend.app.services.sample_integrity_qc import (
    MendelianCheck,
    NiptCategoryQc,
    PaternityCheck,
    PedigreeSpec,
    RelatednessCheck,
    SampleIntegrityReport,
    SexCheck,
    evaluate_fetal_sex,
    evaluate_nipt_category_qc,
    evaluate_paternity,
    evaluate_sample_integrity,
    profile_for,
)
from backend.tests._query_results import MappingRows
from backend.tests._signed_record_fixture import (
    PREGNANCY,
    a_patients_family,
    the_labs_request,
    SIGNOUT_FIELDS,
    SNAPSHOT_BODY,
    built,
    category_qc_check,
    cnipt_section,
    fetal_sex_check,
    complete_body,
    complete_snapshot,
    drift_entry,
    structural_drift_entry,
    json_of,
    mendelian_check,
    module,
    nipt_section,
    no_snapshot_drift,
    no_snapshot_structural_drift,
    package_source_change,
    paternity_check,
    quiet_body,
    relatedness_check,
    sample_qc,
    sex_check,
    unfinished_import,
    unreviewed_finding,
    record_sections,
    reported_structural_variant,
    reported_variant,
    sequencing_qc,
    structural_evidence_snapshot,
)
from backend.tests._signout_dialogs import (
    INCONCLUSIVE,
    SIGNED_AGAIN,
    amending,
    stub_no_finding_reviews,
    FirstSignoutSession,
    NoEarlierSignout,
    sign_out_report_through_the_dialogs,
    sign_out_report_with_an_outcome,
)


# What the analysis looked at (signed_record_sections): the variant descriptions, the gene
# panels applied, the reference-data releases, the repeat expansions, the Paraphase results
# and the coverage tracks. They read ClickHouse and the audit trail, which the stub sessions
# here do not serve, so every test gets these; the tests of the sections themselves are in
# test_signed_record_sections.py (the variant descriptions' in test_signed_record_variants.py, the
# repeat expansions' and the Paraphase results' in test_signed_record_findings.py, the coverage
# tracks' in test_signed_record_coverage_tracks.py), and the tests below that need others patch
# their own.
_RECORD_SECTIONS = record_sections()


# The real readers, kept before the fixture below stands a stub in for them.
_REPORT_CODE_TAKEN = rss._report_code_taken
_REAL_PACKAGE_SOURCE_STATE = signout_import_state.package_source_changes_state


@pytest.fixture(autouse=True)
def _record_sections(monkeypatch):
    async def _sections(
        session,
        *,
        context,
        qc_report,
        reported_ids,
        structural_ids,
        pathogenic_small,
        pathogenic_structural,
        small_reviews,
        structural_reviews,
        carrier_screen,
        shared_nipt=None,
        scope=None,
        finding_kinds=None,
    ):
        return built(RecordSections, copy.deepcopy(_RECORD_SECTIONS))

    async def _code_free(session, code):
        return False  # no other record has the new record's report code

    monkeypatch.setattr(rss, "build_record_sections", _sections)
    monkeypatch.setattr(rss, "_report_code_taken", _code_free)
    monkeypatch.setattr(rss, "_family_metadata", _holds_no_analysis)
    # The package folder the family's data came from is as it was imported (a test of the gate
    # stubs its own change; the reader itself is tested against a database in e2e).
    monkeypatch.setattr(signout_import_state, "package_source_changes_state", _source_as_imported)


async def _holds_no_analysis(_session, _family_uuid):
    # The family's metadata names no analysis (its record covers it whole); a test of several
    # stubs its own.
    return None


async def _source_as_imported(session, family_uuid):
    return []


def test_canonical_hash_is_stable_and_order_independent() -> None:
    a = rss.canonical_hash({"x": 1, "y": [1, 2], "z": "t"})
    b = rss.canonical_hash({"z": "t", "y": [1, 2], "x": 1})
    assert a == b
    assert len(a) == 64  # sha256 hex
    assert a != rss.canonical_hash({"x": 2, "y": [1, 2], "z": "t"})


def _user():
    return types.SimpleNamespace(username="lab-signer", email="b@x.org", id=None, role="supervisor")


def _concern(entry: dict) -> dict:
    """A drift entry as the gate's refusal lists it: without who saved its review last and when."""
    return {key: value for key, value in entry.items() if key not in ("classified_by", "classified_at")}


def _through_the_dialogs(session, **kwargs):
    """``rss.sign_out_report`` as the sign-out dialogs call it: each acknowledgement in
    ``kwargs`` given once its gate refuses, with the fingerprint of the concerns the refusal
    listed (``backend/tests/_signout_dialogs.py``)."""
    return sign_out_report_through_the_dialogs(rss.sign_out_report, session, **kwargs)


def _sign_out(session, **kwargs):
    """``rss.sign_out_report``, answering the outcome it asks for alone."""
    return sign_out_report_with_an_outcome(rss.sign_out_report, session, **kwargs)


# What evaluate_classification_drift reports for a family with no SV/CNV classification.
_NO_STRUCTURAL_DRIFT = {"checked": 0, "drifted_count": 0, "drifted": []}


# A family's first sign-out: no prior sign-out (next version 1), the chain's genesis.
_Result = NoEarlierSignout
_Session = FirstSignoutSession



@pytest.fixture(autouse=True)
def _checks_build_their_record_each_time(monkeypatch):
    """The sign-out check of these tests builds its record at every check, on the session it was
    given, with the family's context as these tests stand it in: input versions that move at every
    read keep nothing. Keeping it is tested in ``test_signout_check_kept.py``."""
    sessions: list[Any] = []
    compare = check.compare_report_with_latest_signout
    tokens = itertools.count()

    async def _given_session_compare(session, **kwargs):
        sessions.append(session)
        return await compare(session, **kwargs)

    @contextlib.asynccontextmanager
    async def _given_session():
        yield sessions[-1]

    async def _versions(context, nipt):
        return f"read-{next(tokens)}"

    async def _not_nipt(session, context):
        return False

    async def _context(*args, **kwargs):
        return await rss.build_family_metadata_context(*args, **kwargs)

    monkeypatch.setattr(check, "compare_report_with_latest_signout", _given_session_compare)
    monkeypatch.setattr(check, "get_postgres_sessionmaker", lambda: _given_session)
    monkeypatch.setattr(check, "_input_versions", _versions)
    monkeypatch.setattr(check, "is_nipt_family", _not_nipt)
    monkeypatch.setattr(check, "build_family_metadata_context", _context)


def _patch_common(
    monkeypatch,
    *,
    drifted_count: int,
    qc_status: str = "pass",
    import_incomplete=None,
    import_unfinished=None,
):
    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return types.SimpleNamespace(
            family_uuid="u1", family_id="FAM1", assembly_id=None, assembly_name="GRCh38", sample_rows=[], project_ids=[]
        )

    async def _manifest(session, context, *, analysis):
        return {"assembly": "GRCh38", "modules": [module()]}

    async def _drift(session, context, *, small_reviews, structural_reviews):
        return {
            "checked": drifted_count,
            "drifted_count": drifted_count,
            "drifted": [drift_entry() for _ in range(drifted_count)],
            "structural": _NO_STRUCTURAL_DRIFT,
        }

    def _reviews(_reviews):
        return built(list[SnapshotReportedVariant], [reported_variant()])

    async def _audit(*args, **kwargs):
        return None

    async def _qc(
        session, *, family_id, user, project_id=None, shared_nipt=None, analysis_types=None, signout_scope=None,
        analysis=None,
    ):
        # Sample QC is computed inside build_report_snapshot; stub it with a
        # parameterizable overall_status (default "pass" -> the QC gate stays open).
        return SampleIntegrityReport(overall_status=qc_status)

    async def _import_state(session, family_uuid, scope):
        # The family's import_incomplete flag (default: a complete import).
        assert family_uuid == "u1"
        return import_incomplete

    async def _unfinished_state(session, family_uuid, scope):
        # The imports that stopped part-way (default: none).
        assert family_uuid == "u1"
        return {key: unfinished_import(**entry) for key, entry in (import_unfinished or {}).items()}

    monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(sq, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(rss, "family_purpose", a_patients_family)
    monkeypatch.setattr(rss, "analysis_request", the_labs_request)
    monkeypatch.setattr(sq, "family_submissions", _nothing_submitted)
    monkeypatch.setattr(rss, "analysis_annotation_manifest", _manifest)
    monkeypatch.setattr(rss, "classification_drift", _drift)
    monkeypatch.setattr(rss, "reported_variants", _reviews)
    monkeypatch.setattr(rss, "reported_structural_variants", _no_structural_reviews)
    monkeypatch.setattr(rss, "record_clinical_event", _audit)
    monkeypatch.setattr(rss, "get_family_sample_integrity_qc", _qc)
    monkeypatch.setattr(rss, "import_incomplete_state", _import_state)
    monkeypatch.setattr(rss, "import_unfinished_state", _unfinished_state)
    # No import of the family is queued or running, and no writer holds its variants.
    monkeypatch.setattr(signout_import_state, "active_import_job", _no_import_job)
    monkeypatch.setattr(signout_import_state, "try_share_family_variant_writes", _variant_writes_shared)


async def _nothing_submitted(session, family_uuid):
    return []


def _no_structural_reviews(_reviews):
    return []


async def _no_import_job(session, family_identifier):
    return None


async def _variant_writes_shared(session, family_uuid):
    return True


# ---------------------------------------------------------------------------
# The signer's role (TF-06 H15)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["viewer", "analyst"])
def test_sign_out_is_refused_below_supervisor_before_any_gate(monkeypatch, role: str) -> None:
    # The family's checkpoint let the user through (a viewer's change is refused there, with its
    # own reason; here it is stubbed). Signing out is a supervisor's: refused before any gate,
    # so the analyst is not sent through acknowledgements they cannot use, and nothing written.
    _patch_common(monkeypatch, drifted_count=0)
    checked: list[str] = []

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        checked.append(family_identifier)
        return types.SimpleNamespace(family_uuid="u1", family_id="FAM1", assembly_id=None, assembly_name="T2T-CHM13v2.0", sample_rows=[])

    async def _must_not_build(*args, **kwargs):
        raise AssertionError("a sign-out below supervisor must be refused before its snapshot is built")

    monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(sq, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(rss, "build_report_snapshot", _must_not_build)
    session = _Session()
    user = types.SimpleNamespace(username="lab-analyst", email="a@x.org", id=None, role=role)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=user))

    assert (excinfo.value.status_code, excinfo.value.detail) == (403, SIGN_OUT_ROLE_DETAIL)
    # After the family's checkpoint: a family the user may not see still answers 404 there.
    assert checked == ["FAM1"]
    assert session.executed == [], "nothing may be written for a refused sign-out"


@pytest.mark.parametrize("role", ["supervisor", "superuser", "admin"])
def test_a_supervisor_and_above_sign_out(monkeypatch, role: str) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    user = types.SimpleNamespace(username="lab-signer", email="b@x.org", id=None, role=role)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=user))
    assert out["version"] == 1


# ---------------------------------------------------------------------------
# Off-scope assembly gate (TF-06 H12)
# ---------------------------------------------------------------------------


def _patch_off_scope(monkeypatch, assembly_name):
    _patch_common(monkeypatch, drifted_count=0)

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return types.SimpleNamespace(family_uuid="u1", family_id="FAM1", assembly_id=None, assembly_name=assembly_name, sample_rows=[])

    async def _must_not_build(*args, **kwargs):
        raise AssertionError("an off-scope family must be refused before its snapshot is built")

    monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(sq, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(rss, "build_report_snapshot", _must_not_build)


def _sign_out_with_every_override(session):
    # Every other gate acknowledged: the scope gate must not be one more thing to waive.
    return rss.sign_out_report(
        session,
        family_id="FAM1",
        user=_user(),
        acknowledge_drift=True,
        drift_acknowledgement_reason="reviewed",
        acknowledge_qc=True,
        qc_acknowledgement_reason="reviewed",
    )


def test_sign_out_refuses_a_family_on_an_unvalidated_assembly(monkeypatch) -> None:
    _patch_off_scope(monkeypatch, "T2T-CHM13v2.0")
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(_sign_out_with_every_override(session))

    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    # Structured, so the report page shows a refusal rather than the drift override.
    assert detail["gate"] == "assembly_scope"
    assert detail["assembly"] == "T2T-CHM13v2.0"
    assert detail["validated_assemblies"] == ["GRCh38"]
    assert "not validated for clinical use" in detail["message"]
    assert session.executed == [], "nothing may be written for a refused sign-out"


def test_sign_out_refuses_a_family_without_a_resolved_assembly(monkeypatch) -> None:
    _patch_off_scope(monkeypatch, None)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(_sign_out_with_every_override(_Session()))
    assert excinfo.value.detail["gate"] == "assembly_scope"
    assert "no reference assembly linked" in excinfo.value.detail["message"]


def test_a_validated_assembly_is_configured_not_hard_coded(monkeypatch) -> None:
    # Extending the scope is a change-controlled configuration step (TF-18), once the
    # assembly has been validated; the gate follows the configuration.
    from backend.app.core.config import settings

    monkeypatch.setattr(settings, "validated_assemblies", ["GRCh38", "T2T-CHM13v2.0"])
    _patch_common(monkeypatch, drifted_count=0)

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return types.SimpleNamespace(family_uuid="u1", family_id="FAM1", assembly_id=None, assembly_name="T2T-CHM13v2.0", sample_rows=[])

    monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(sq, "build_family_metadata_context", _ctx)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
    assert out["version"] == 1


# ---------------------------------------------------------------------------
# A family whose data is being written (TF-06 H16)
# ---------------------------------------------------------------------------
#
# A package import writes a family over minutes and commits as it goes; the
# import-incomplete flag is only set once it has failed. A sign-out while it ran froze a
# half-imported family as a complete signed record.


def _wrote_a_signout(session) -> bool:
    return any("INSERT INTO report_signouts" in str(args[0]) for args, _ in session.executed)


def _with_every_override():
    return {
        "acknowledge_drift": True,
        "drift_acknowledgement_reason": "reviewed",
        "acknowledge_qc": True,
        "qc_acknowledgement_reason": "reviewed",
        "acknowledge_import_incomplete": True,
        "import_incomplete_acknowledgement_reason": "reviewed",
    }


@pytest.mark.parametrize(("status", "said"), [("running", "in progress"), ("validating", "in progress"), ("queued", "queued")])
def test_sign_out_is_refused_while_an_import_of_the_family_is_queued_or_running(
    monkeypatch, status, said
) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    looked_up: list[str] = []

    async def _job(session, family_identifier):
        looked_up.append(family_identifier)
        return {"id": "job-7", "status": status}

    async def _must_not_build(*args, **kwargs):
        raise AssertionError("the snapshot of a family being imported must not be read")

    monkeypatch.setattr(signout_import_state, "active_import_job", _job)
    monkeypatch.setattr(rss, "build_report_snapshot", _must_not_build)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        # No acknowledgement opens this gate: the data is not yet what it will be.
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user(), **_with_every_override()))

    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    assert detail["gate"] == "import_in_progress"
    assert detail["import_job"] == {"id": "job-7", "status": status}
    assert f"is {said} (import job job-7)" in detail["message"]
    assert looked_up == ["FAM1"], "looked up by the family's identifier, as the job records it"
    assert not _wrote_a_signout(session)


def test_sign_out_is_refused_while_a_writer_holds_the_familys_variants(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    shared: list[str] = []

    async def _held_by_a_writer(session, family_uuid):
        shared.append(family_uuid)
        return False

    async def _must_not_build(*args, **kwargs):
        raise AssertionError("the snapshot of a family being written must not be read")

    monkeypatch.setattr(signout_import_state, "try_share_family_variant_writes", _held_by_a_writer)
    monkeypatch.setattr(rss, "build_report_snapshot", _must_not_build)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user(), **_with_every_override()))

    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["gate"] == "variant_writes_in_progress"
    assert "being written" in excinfo.value.detail["message"]
    assert shared == ["u1"], "the family's variant-write locks, by its uuid"
    assert not _wrote_a_signout(session)


def test_sign_out_is_refused_when_an_import_starts_while_the_snapshot_is_read(monkeypatch) -> None:
    # The import's job is claimed after the first check and writes the pedigree and samples
    # before it takes the variant-write locks: the snapshot may hold part of its writes.
    _patch_common(monkeypatch, drifted_count=0)
    jobs = iter([None, {"id": "job-8", "status": "running"}])

    async def _job(session, family_identifier):
        return next(jobs)

    audited: list = []

    async def _audit(*args, **kwargs):
        audited.append(kwargs)

    monkeypatch.setattr(signout_import_state, "active_import_job", _job)
    monkeypatch.setattr(rss, "record_clinical_event", _audit)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user()))

    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["gate"] == "import_in_progress"
    assert excinfo.value.detail["import_job"] == {"id": "job-8", "status": "running"}
    assert not _wrote_a_signout(session)
    assert audited == []


def test_sign_out_keeps_writers_out_from_before_its_snapshot_until_it_commits(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    order: list[str] = []

    async def _job(session, family_identifier):
        order.append("import jobs checked")
        return None

    async def _share(session, family_uuid):
        order.append("variant writes shared")
        return True

    real_build = rss.build_report_snapshot

    async def _build(*args, **kwargs):
        order.append("snapshot read")
        return await real_build(*args, **kwargs)

    class _OrderedSession(_Session):
        async def execute(self, *args, **kwargs):
            sql = str(args[0])
            params = args[1] if len(args) > 1 else {}
            if "pg_advisory_xact_lock" in sql and params.get("k") == "report-code":
                order.append("report codes locked")
            elif "pg_advisory_xact_lock_shared" in sql and params.get("k") == "clinvar-current-release":
                order.append("ClinVar release held")
            elif "pg_advisory_xact_lock_shared" in sql and str(params.get("k", "")).startswith("fsv:"):
                order.append("pedigree chain held")
            elif "pg_advisory_xact_lock" in sql:
                order.append("sign-out chain locked")
            elif "INSERT INTO report_signouts" in sql:
                order.append("signed")
            return await super().execute(*args, **kwargs)

        async def commit(self) -> None:
            order.append("commit")

    monkeypatch.setattr(signout_import_state, "active_import_job", _job)
    monkeypatch.setattr(signout_import_state, "try_share_family_variant_writes", _share)
    monkeypatch.setattr(rss, "build_report_snapshot", _build)
    with pytest.raises(HTTPException) as asked:  # what the analysis concludes, asked before it signs
        asyncio.run(rss.sign_out_report(_OrderedSession(), family_id="FAM1", user=_user()))
    outcome = ReportOutcome.model_validate(
        {**INCONCLUSIVE, "concerns_fingerprint": asked.value.detail["concerns_fingerprint"]}  # type: ignore[index]
    )
    order.clear()
    out = asyncio.run(rss.sign_out_report(_OrderedSession(), family_id="FAM1", user=_user(), outcome=outcome))

    assert out["version"] == 1
    # The variant-write locks before the sign-out and pedigree locks, all taken before the
    # snapshot read; the second import check after the snapshot and before anything is written.
    assert order == [
        "import jobs checked",
        "variant writes shared",
        "sign-out chain locked",
        "pedigree chain held",
        "snapshot read",
        # Every read of the current ClinVar release in the record is of one release.
        "ClinVar release held",
        "import jobs checked",
        # Held to the commit, so no other sign-out takes the same report code meanwhile.
        "report codes locked",
        "signed",
        "commit",
    ]


def test_the_active_import_job_query_matches_what_an_import_writes() -> None:
    # A running import names its family in family_id once its validation read the package;
    # a queued one only by the family its request named. A dry run writes nothing; a
    # finished job no longer writes.
    sql = " ".join(str(family_package_jobs.ACTIVE_IMPORT_JOB).split())
    assert "status IN ('queued', 'validating', 'running')" in sql
    assert "NOT dry_run" in sql
    assert "family_id = :family_identifier" in sql
    assert "metadata ->> 'requested_family_id' = :family_identifier" in sql


def test_the_active_import_job_is_read_as_a_mapping() -> None:
    class _JobSession:
        def __init__(self, rows):
            self.rows = rows
            self.params: list = []

        async def execute(self, statement, params):
            self.params.append(params)
            return MappingRows(self.rows)

    running = _JobSession([{"id": "job-9", "status": "running"}])
    assert asyncio.run(family_package_jobs.active_import_job(running, "FAM1")) == {"id": "job-9", "status": "running"}
    assert running.params == [{"family_identifier": "FAM1"}]
    assert asyncio.run(family_package_jobs.active_import_job(_JobSession([]), "FAM1")) is None


# ---------------------------------------------------------------------------
# A family made again under its ID
# ---------------------------------------------------------------------------


class _Value:
    """A result that holds one value."""

    def __init__(self, value) -> None:
        self._value = value

    def scalar_one(self):
        return self._value

    def scalar_one_or_none(self):
        return self._value


class _SignoutTable(_Session):
    """``report_signouts`` in memory. It answers what a sign-out reads and writes of the
    table (the version, the chain head, the new row) and the chain verifier's walk, from its
    rows; every other statement gets what ``_Session`` gives.

    A version read is answered over the rows its WHERE clause names: those of the family ID
    (``family_identifier = :family_identifier``) and those of the family row
    (``family_id = CAST(:family_uuid AS uuid)``), either one."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict] = []

    async def execute(self, *args, **kwargs):
        self.executed.append((args, kwargs))
        sql = " ".join(str(args[0]).split())
        params = args[1] if len(args) > 1 else {}
        if sql.startswith("INSERT INTO report_signouts"):
            self.rows.append({**params, "snapshot": json.loads(params["snapshot"])})
        elif "MAX(version)" in sql and "FROM report_signouts" in sql:
            named = [
                row["version"]
                for row in self.rows
                if (
                    "family_identifier = :family_identifier" in sql
                    and row["family_identifier"] == params.get("family_identifier")
                )
                or ("family_id = CAST(:family_uuid AS uuid)" in sql and row["family_id"] == params.get("family_uuid"))
            ]
            return _Value(max(named, default=0))
        elif sql.startswith("SELECT row_hash FROM report_signouts"):
            # The chain head: the family ID's highest version.
            chain = [row for row in self.rows if row["family_identifier"] == params["fident"]]
            return _Value(max(chain, key=lambda row: row["version"])["row_hash"] if chain else None)
        elif "snapshot ->> 'analysis_type' IS NOT DISTINCT FROM" in sql and "ORDER BY version DESC" in sql:
            # The latest record of one of the family's analyses.
            signed = [
                row
                for row in self.rows
                if row["family_id"] == params["family_uuid"] and row["snapshot"]["analysis_type"] == params["analysis"]
            ]
            latest = max(signed, key=lambda row: row["version"], default=None)
            return types.SimpleNamespace(mappings=lambda: types.SimpleNamespace(first=lambda: latest))
        elif "FROM report_signouts" in sql and "ORDER BY version ASC" in sql:
            # The verifier's walk: the family ID's rows in version order (a tie keeps the
            # order the rows were written in).
            chain = sorted(
                (
                    {**row, "id": str(row["version"])}
                    for row in self.rows
                    if row["family_identifier"] == params["fident"]
                ),
                key=lambda row: row["version"],
            )
            return types.SimpleNamespace(mappings=lambda: types.SimpleNamespace(all=lambda: chain))
        return _Result()

    def delete_family(self, family_uuid: str) -> None:
        """What the family's deletion does to its sign-outs: ON DELETE SET NULL."""
        for row in self.rows:
            if row["family_id"] == family_uuid:
                row["family_id"] = None


def _sign_out_again(table: _SignoutTable, **kwargs: Any) -> dict[str, Any]:
    """FAM1 signed out as the dialogs do, amending its latest version when it has one."""
    return asyncio.run(
        sign_out_report_through_the_dialogs(
            rss.sign_out_report, table, **{"family_id": "FAM1", "user": _user(), "amendment": SIGNED_AGAIN, **kwargs}
        )
    )


def _sign_out_two_families(monkeypatch) -> _SignoutTable:
    """Family FAM1 signed out twice, deleted, made again under its ID (another family row)
    and signed out twice more: the case of a family made again under its ID."""
    _patch_common(monkeypatch, drifted_count=0)
    family = {"uuid": "u1"}

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return types.SimpleNamespace(family_uuid=family["uuid"], family_id="FAM1", assembly_id=None, assembly_name="GRCh38", sample_rows=[])

    async def _complete_import(session, family_uuid, scope):
        return None

    async def _no_unfinished_import(session, family_uuid, scope):
        return {}

    monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(sq, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(rss, "import_incomplete_state", _complete_import)
    monkeypatch.setattr(rss, "import_unfinished_state", _no_unfinished_import)
    table = _SignoutTable()
    for family_uuid in ("u1", "u2"):
        family["uuid"] = family_uuid
        for _ in range(2):
            _sign_out_again(table)
        if family_uuid == "u1":
            table.delete_family("u1")
    return table


def test_a_family_made_again_under_its_id_numbers_its_sign_outs_on_and_both_verify(monkeypatch) -> None:
    table = _sign_out_two_families(monkeypatch)

    # Numbered per family ID: the new family's first sign-out is version 3, not 1 again.
    assert [(row["family_id"], row["version"]) for row in table.rows] == [
        (None, 1),
        (None, 2),
        ("u2", 3),
        ("u2", 4),
    ]
    # One chain, in the order it was written: the new family's first record links to the
    # deleted family's last one.
    assert table.rows[0]["prev_hash"] is None
    assert [row["prev_hash"] for row in table.rows[1:]] == [row["row_hash"] for row in table.rows[:-1]]
    chain = asyncio.run(rss.verify_report_signout_chain(table, "FAM1"))
    assert (chain.verified, chain.rows_checked) == (True, 4), chain
    # The version is the family ID's, and so the report code names one record of either family.
    codes = [report_code("FAM1", row["version"], row["content_hash"]) for row in table.rows]
    assert len(set(codes)) == 4 and None not in codes
    assert [parse_report_code(code).version for code in codes if code] == [1, 2, 3, 4]


def test_a_record_of_either_family_changed_afterwards_still_breaks_the_chain(monkeypatch) -> None:
    table = _sign_out_two_families(monkeypatch)
    rows = copy.deepcopy(table.rows)

    # The deleted family's last record, signed by someone else.
    table.rows[1]["signed_out_by"] = "impostor"
    edited = asyncio.run(rss.verify_report_signout_chain(table, "FAM1"))
    assert (edited.verified, edited.first_bad_row, edited.reason) == (
        False,
        "2",
        "row_hash mismatch (row content tampered)",
    )

    # The new family's first record, its snapshot changed.
    table.rows = copy.deepcopy(rows)
    table.rows[2]["snapshot"]["note"] = "ALTERED"
    altered = asyncio.run(rss.verify_report_signout_chain(table, "FAM1"))
    assert (altered.verified, altered.first_bad_row) == (False, "3"), altered
    assert "content_hash" in (altered.reason or "")

    # The deleted family's last record removed: the new family's first no longer links.
    table.rows = [row for index, row in enumerate(copy.deepcopy(rows)) if index != 1]
    removed = asyncio.run(rss.verify_report_signout_chain(table, "FAM1"))
    assert (removed.verified, removed.first_bad_row) == (False, "3"), removed
    assert "prev_hash" in (removed.reason or "")


def test_a_family_made_again_under_its_id_amends_its_own_versions_only(monkeypatch) -> None:
    table = _sign_out_two_families(monkeypatch)

    # Version 3 is the new family's first record: it amends none of the deleted family's.
    amends = [row["snapshot"]["amendment"] and row["snapshot"]["amendment"]["version"] for row in table.rows]
    assert amends == [None, 1, None, 3]


# ---------------------------------------------------------------------------
# An analysis signed out again (REQ-TRACE-028)
# ---------------------------------------------------------------------------


def _signed_once(monkeypatch) -> tuple[_SignoutTable, list[dict[str, Any]]]:
    """FAM1 signed out once, and the clinical audit events its sign-outs record from then on."""
    _patch_common(monkeypatch, drifted_count=0)
    events: list[dict[str, Any]] = []

    async def _capture(session, **kwargs):
        events.append(kwargs)

    monkeypatch.setattr(rss, "record_clinical_event", _capture)
    table = _SignoutTable()
    asyncio.run(_sign_out(table, family_id="FAM1", user=_user()))
    return table, events


def test_an_analysis_with_a_signed_version_is_signed_again_only_with_a_reason(monkeypatch) -> None:
    table, _ = _signed_once(monkeypatch)
    first = table.rows[0]

    with pytest.raises(HTTPException) as refused:
        asyncio.run(_sign_out(table, family_id="FAM1", user=_user()))

    assert refused.value.status_code == 409
    detail: Any = refused.value.detail
    assert (detail["gate"], detail["changed"]) == ("amendment", False)
    # The version it amends, by the code the EPD report quotes.
    assert detail["amends"] == {
        "version": 1,
        "report_code": report_code("FAM1", 1, first["content_hash"]),
        "signed_out_by": first["signed_out_by"],
        "signed_out_at": first["signed_out_at"].isoformat(),
    }
    assert len(table.rows) == 1


def test_an_amendment_is_frozen_with_its_reason_and_recorded_on_the_trail(monkeypatch) -> None:
    table, events = _signed_once(monkeypatch)

    signed = asyncio.run(
        _sign_out(
            table, family_id="FAM1", user=_user(), amendment=amending(1, reason="  The note named the wrong gene. ")
        )
    )

    frozen = {
        "version": 1,
        "report_code": report_code("FAM1", 1, table.rows[0]["content_hash"]),
        "category": "correction",
        "reason": "The note named the wrong gene.",
    }
    assert table.rows[1]["snapshot"]["amendment"] == signed["amendment"] == frozen
    first, second = events
    assert first["after"]["amendment"] is None and "amending" not in first["summary"]
    assert second["after"]["amendment"] == frozen
    assert ", amending v1 (correction) — " in second["summary"]


def test_an_amendment_of_a_version_signed_again_meanwhile_is_refused(monkeypatch) -> None:
    # The dialog named version 1; another signer signed version 2 before it was sent.
    table, _ = _signed_once(monkeypatch)
    _sign_out_again(table)

    with pytest.raises(HTTPException) as refused:
        asyncio.run(_sign_out(table, family_id="FAM1", user=_user(), amendment=amending(1)))

    detail: Any = refused.value.detail
    assert (refused.value.status_code, detail["gate"], detail["changed"]) == (409, "amendment", True)
    assert detail["amends"]["version"] == 2
    assert len(table.rows) == 2


def test_an_amendment_of_an_analysis_never_signed_is_refused(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    table = _SignoutTable()

    with pytest.raises(HTTPException) as refused:
        asyncio.run(_sign_out(table, family_id="FAM1", user=_user(), amendment=amending(1)))

    assert (refused.value.status_code, table.rows) == (422, [])
    assert "no signed version to amend" in str(refused.value.detail)


def test_another_analysis_of_the_family_is_not_amended(monkeypatch) -> None:
    # Version 1 is of another analysis: version 2 is the first record of the one signed now.
    table, _ = _signed_once(monkeypatch)
    table.rows[0]["snapshot"]["analysis_type"] = "conventional_nipt"

    asyncio.run(_sign_out(table, family_id="FAM1", user=_user()))

    assert [(row["version"], row["snapshot"]["amendment"]) for row in table.rows] == [(1, None), (2, None)]


@pytest.mark.parametrize("asked", [{"reason": "   "}, {"category": "because"}, {"version": 0}, {"reason": "x" * 2001}])
def test_an_amendment_needs_a_category_and_a_reason(asked: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ReportSignoutRequest.model_validate({"amendment": {"version": 1, **SIGNED_AGAIN, **asked}})



def test_the_next_version_counts_every_family_made_under_the_id() -> None:
    table = _SignoutTable()
    table.rows = [
        {"family_id": None, "family_identifier": "FAM1", "version": 1},
        {"family_id": None, "family_identifier": "FAM1", "version": 2},
        {"family_id": None, "family_identifier": "FAM9", "version": 7},
    ]
    # A family made again under FAM1 signs version 3; another family ID counts for nothing.
    assert asyncio.run(rss._next_version(table, "FAM1", "u2")) == 3
    assert asyncio.run(rss._next_version(table, "FAM5", "u5")) == 1
    # A row of the family stored without its ID still counts.
    table.rows.append({"family_id": "u2", "family_identifier": None, "version": 4})
    assert asyncio.run(rss._next_version(table, "FAM1", "u2")) == 5
    # Read with bound parameters, never spliced into the statement.
    sql, params = table.executed[-1][0]
    assert ":family_identifier" in str(sql) and "FAM1" not in str(sql)
    assert params == {"family_identifier": "FAM1", "family_uuid": "u2"}


def test_a_deleted_familys_record_keeps_its_report_code_from_a_new_sign_out() -> None:
    # The uniqueness check reads every record with the code's version and hash prefix, a
    # deleted family's too (its family_id nulled), so no sign-out takes its code again.
    code = report_code("FAM1", 2, _CONTENT_HASH)
    assert code is not None
    assert asyncio.run(_REPORT_CODE_TAKEN(_CodeSession([_code_row(family_uuid=None)]), code)) is True
    assert "family_id" not in " ".join(str(sq._REPORT_CODE_CANDIDATES).split()).split("WHERE")[1]


def test_sign_out_blocks_unacknowledged_drift(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=2)
    audited = _capture_audit(monkeypatch)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            rss.sign_out_report(
                session, family_id="FAM1", user=_user(), acknowledge_drift=False
            )
        )
    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    assert detail["gate"] == "evidence_drift"
    assert detail["message"].startswith("2 classification(s) have evidence that changed")
    assert detail["drifted"] == [_concern(drift_entry()), _concern(drift_entry())]
    assert not _wrote_a_signout(session) and audited == {}


def test_sign_out_proceeds_when_clean(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    out = asyncio.run(
        _sign_out(_Session(), family_id="FAM1", user=_user(), acknowledge_drift=False)
    )
    assert out["version"] == 1
    assert len(out["content_hash"]) == 64
    assert out["snapshot"]["modules"] == [module()]
    assert out["snapshot"]["acknowledged_drift"] is False


def test_sign_out_proceeds_with_acknowledged_drift(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=1)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_drift=True,
            drift_acknowledgement_reason="  ClinVar update reviewed; class unchanged.  ",
        )
    )
    assert out["version"] == 1
    assert out["snapshot"]["acknowledged_drift"] is True
    # The reason is trimmed and frozen into the hashed snapshot and surfaced at top level.
    assert out["snapshot"]["drift_acknowledgement_reason"] == "ClinVar update reviewed; class unchanged."
    assert out["drift_acknowledged"] is True
    assert out["drift_acknowledgement_reason"] == "ClinVar update reviewed; class unchanged."
    assert out["snapshot"]["drift"]["drifted_count"] == 1


def test_reported_variant_without_snapshot_gates_sign_out(monkeypatch) -> None:
    # A reported variant with no frozen evidence snapshot (reported without an ACMG
    # classification) can't be drift-verified, so it must trip the drift gate rather than
    # sign out unchallenged.
    def _reviews_no_snapshot(_reviews):
        return built(list[SnapshotReportedVariant], [reported_variant("9-9-A-G", acmg_class=None, evidence_snapshot=None)])

    _patch_common(monkeypatch, drifted_count=0)
    monkeypatch.setattr(rss, "reported_variants", _reviews_no_snapshot)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["gate"] == "evidence_drift"
    assert "cannot be verified" in excinfo.value.detail["message"]
    assert excinfo.value.detail["drifted"] == [_concern(no_snapshot_drift("9-9-A-G"))]

    # Acknowledging the drift lets it proceed, and the no_snapshot entry is counted.
    _patch_common(monkeypatch, drifted_count=0)
    monkeypatch.setattr(rss, "reported_variants", _reviews_no_snapshot)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_drift=True,
            drift_acknowledgement_reason="Classification re-read.",
        )
    )
    assert out["snapshot"]["drift"]["drifted_count"] == 1
    assert out["snapshot"]["drift"]["drifted"][0]["status"] == "no_snapshot"
    assert out["snapshot"]["acknowledged_drift"] is True


def test_build_report_snapshot_freezes_software_identity(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    monkeypatch.setattr(rss.settings, "app_version", "1.2.3")
    monkeypatch.setattr(rss.settings, "git_sha", "abc1234def5")
    body = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    assert body["software"] == {"version": "1.2.3", "git_sha": "abc1234def5"}


def test_software_identity_is_bound_into_content_hash(monkeypatch) -> None:
    # Changing only the software identity changes the frozen content hash, proving the
    # signed report is cryptographically bound to the exact code that produced it.
    # Hashes the time-invariant snapshot BODY so the only varying input is the version.
    def _body_hash(version: str, sha: str) -> str:
        _patch_common(monkeypatch, drifted_count=0)
        monkeypatch.setattr(rss.settings, "app_version", version)
        monkeypatch.setattr(rss.settings, "git_sha", sha)
        body = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
        return rss.canonical_hash(body)

    assert _body_hash("1.0.0", "aaa") == _body_hash("1.0.0", "aaa")  # deterministic
    assert _body_hash("1.0.0", "aaa") != _body_hash("1.0.1", "aaa")  # bound to version
    assert _body_hash("1.0.0", "aaa") != _body_hash("1.0.0", "bbb")  # bound to git_sha


def test_software_falls_back_to_honest_unknown_sentinels(monkeypatch) -> None:
    # Unstamped build: the snapshot records the "unknown" sentinels (never blank/None),
    # so the hash stays deterministic and the report honestly states the code is unknown.
    _patch_common(monkeypatch, drifted_count=0)
    monkeypatch.setattr(rss.settings, "app_version", "0.0.0+unknown")
    monkeypatch.setattr(rss.settings, "git_sha", "unknown")
    out = asyncio.run(
        _sign_out(_Session(), family_id="FAM1", user=_user(), acknowledge_drift=False)
    )
    assert out["snapshot"]["software"] == {"version": "0.0.0+unknown", "git_sha": "unknown"}
    # The POST sign-out response surfaces the same frozen identity at top level as the
    # GET list/detail endpoints (which extract it from the JSONB snapshot).
    assert out["software_version"] == "0.0.0+unknown"
    assert out["git_sha"] == "unknown"


def test_serialize_signout_exposes_frozen_software_identity() -> None:
    # The list/footer path surfaces the JSONB-extracted frozen identity as top-level fields.
    row = {
        "version": 1,
        "signed_out_by": "x",
        "signed_out_at": None,
        "content_hash": "h",
        "software_version": "2.0.0",
        "git_sha": "deadbeef",
    }
    serialized = sq._serialize_signout(row)
    assert serialized["software_version"] == "2.0.0"
    assert serialized["git_sha"] == "deadbeef"


def test_build_report_snapshot_hash_is_drift_order_independent(monkeypatch) -> None:
    # Identical clinical content with drift rows arriving in different orders
    # (Postgres returns equal-updated_at rows arbitrarily) must hash identically. The
    # canonical hash sorts dict keys but not list element order, so the snapshot must
    # order the drift list by the unique variant_id.
    rows = [
        drift_entry("2-200-C-T", acmg_class="acmg_class_3"),
        drift_entry("1-100-A-G", acmg_class="acmg_class_4"),
    ]

    def _patch(drift_rows):
        async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
            return types.SimpleNamespace(
            family_uuid="u1", family_id="FAM1", assembly_id=None, assembly_name="GRCh38", sample_rows=[], project_ids=[]
        )

        async def _manifest(session, context, *, analysis):
            return {"assembly": "GRCh38", "modules": [module()]}

        async def _drift(session, context, *, small_reviews, structural_reviews):
            return {
                "checked": len(drift_rows),
                "drifted_count": len(drift_rows),
                "drifted": list(drift_rows),
                "structural": _NO_STRUCTURAL_DRIFT,
            }

        def _reviews(_reviews):
            return built(list[SnapshotReportedVariant], [reported_variant()])

        async def _qc(
            session, *, family_id, user, project_id=None, shared_nipt=None, analysis_types=None, signout_scope=None,
        analysis=None,
        ):
            return SampleIntegrityReport(overall_status="pass")

        monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
        monkeypatch.setattr(sq, "build_family_metadata_context", _ctx)
        monkeypatch.setattr(rss, "family_purpose", a_patients_family)
        monkeypatch.setattr(rss, "analysis_request", the_labs_request)
        monkeypatch.setattr(rss, "analysis_annotation_manifest", _manifest)
        monkeypatch.setattr(rss, "classification_drift", _drift)
        monkeypatch.setattr(rss, "reported_variants", _reviews)
        monkeypatch.setattr(rss, "reported_structural_variants", _no_structural_reviews)
        monkeypatch.setattr(rss, "get_family_sample_integrity_qc", _qc)

    _patch(rows)
    snap_a = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    _patch(list(reversed(rows)))
    snap_b = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))

    assert rss.canonical_hash(snap_a) == rss.canonical_hash(snap_b)
    # The hashed snapshot orders the drift list by variant_id, not by input order.
    assert [d["variant_id"] for d in snap_b["drift"]["drifted"]] == [
        "1-100-A-G",
        "2-200-C-T",
    ]


def test_failing_sample_qc_blocks_sign_out(monkeypatch) -> None:
    # A "fail" Sample QC (possible sample/pedigree swap, TF-06 H4 / S5) blocks
    # sign-out with a structured 409 carrying the gate discriminator + a failure summary.
    _patch_common(monkeypatch, drifted_count=0, qc_status="fail")
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    assert detail["gate"] == "sample_qc"
    assert detail["qc_summary"]["overall_status"] == "fail"


def test_failing_sample_qc_acknowledged_without_reason_is_422(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0, qc_status="fail")
    audited = _capture_audit(monkeypatch)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            rss.sign_out_report(
                session,
                family_id="FAM1",
                user=_user(),
                acknowledge_qc=True,
                qc_acknowledgement_reason="   ",  # whitespace-only == empty
            )
        )
    assert (excinfo.value.status_code, excinfo.value.detail) == (
        422,
        "A reason is required to acknowledge a sample-integrity QC concern.",
    )
    assert not _wrote_a_signout(session) and audited == {}


def test_failing_sample_qc_acknowledged_with_reason_proceeds(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0, qc_status="fail")
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_qc=True,
            qc_acknowledgement_reason="  Repeat genotyping confirms the samples.  ",
        )
    )
    assert out["version"] == 1
    assert out["snapshot"]["acknowledged_qc"] is True
    # The reason is stripped and frozen into the (content-hashed) record.
    assert out["snapshot"]["qc_acknowledgement_reason"] == "Repeat genotyping confirms the samples."
    assert out["snapshot"]["sample_qc"]["overall_status"] == "fail"


def test_non_failing_qc_signs_out_without_acknowledgement(monkeypatch) -> None:
    # Per policy only "fail" blocks; pass/warn/skip are frozen + surfaced but do not gate.
    for status in ("pass", "warn", "skip"):
        _patch_common(monkeypatch, drifted_count=0, qc_status=status)
        out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
        assert out["snapshot"]["acknowledged_qc"] is False
        assert out["snapshot"]["qc_acknowledgement_reason"] is None
        assert out["snapshot"]["sample_qc"]["overall_status"] == status


def test_drift_and_qc_gates_are_independent(monkeypatch) -> None:
    # Both failing: the drift gate fires first; acknowledging drift then exposes the QC
    # gate; acknowledging both (with a QC reason) proceeds.
    _patch_common(monkeypatch, drifted_count=2, qc_status="fail")
    with pytest.raises(HTTPException) as drift_exc:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert drift_exc.value.status_code == 409
    assert drift_exc.value.detail["gate"] == "evidence_drift"

    _patch_common(monkeypatch, drifted_count=2, qc_status="fail")
    with pytest.raises(HTTPException) as qc_exc:
        asyncio.run(
            _through_the_dialogs(
                _Session(),
                family_id="FAM1",
                user=_user(),
                acknowledge_drift=True,
                drift_acknowledgement_reason="drift reviewed",
            )
        )
    assert qc_exc.value.status_code == 409
    assert qc_exc.value.detail["gate"] == "sample_qc"

    _patch_common(monkeypatch, drifted_count=2, qc_status="fail")
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_drift=True,
            drift_acknowledgement_reason="drift reviewed",
            acknowledge_qc=True,
            qc_acknowledgement_reason="override reason",
        )
    )
    assert out["snapshot"]["acknowledged_drift"] is True
    assert out["snapshot"]["acknowledged_qc"] is True


def test_sample_qc_is_bound_into_content_hash(monkeypatch) -> None:
    # Changing only the QC verdict changes the frozen content hash, proving the signed
    # report is bound to what QC found. Hash the time-invariant snapshot BODY.
    def _body_hash(status: str) -> str:
        _patch_common(monkeypatch, drifted_count=0, qc_status=status)
        body = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
        assert body["sample_qc"]["overall_status"] == status
        return rss.canonical_hash(body)

    assert _body_hash("pass") == _body_hash("pass")  # deterministic
    assert _body_hash("pass") != _body_hash("fail")  # bound to the QC verdict


def _patch_qc_report(monkeypatch, report: SampleIntegrityReport) -> None:
    async def _qc(
        session, *, family_id, user, project_id=None, shared_nipt=None, analysis_types=None, signout_scope=None,
        analysis=None,
    ):
        return report

    monkeypatch.setattr(rss, "get_family_sample_integrity_qc", _qc)


def _asserted_parent_child(sites: int, status: str = "warn") -> RelatednessCheck:
    return RelatednessCheck(
        "CHILD", "FATHER", "parent-child",
        "indeterminate" if sites < 1000 else "parent-child",
        0.0 if sites < 1000 else 0.25, 0.0, sites, status,
        "Too few shared sites to assess relatedness." if sites < 1000 else "Confirmed parent-child.",
    )


def test_unverifiable_asserted_relatedness_blocks_sign_out(monkeypatch) -> None:
    # A swap that manifests as MISSING data leaves the parent-child relatedness
    # check unable to run (0 informative sites -> warn, not fail). It must still gate.
    _patch_common(monkeypatch, drifted_count=0, qc_status="warn")
    _patch_qc_report(
        monkeypatch,
        SampleIntegrityReport(overall_status="warn", relatedness_checks=[_asserted_parent_child(0)]),
    )
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["gate"] == "sample_qc"
    assert excinfo.value.detail["unverifiable_checks"]  # names the asserted edge


def test_unverifiable_asserted_relatedness_acknowledged_proceeds_and_audits(monkeypatch) -> None:
    captured: dict = {}

    async def _capture(*args, **kwargs):
        captured.update(kwargs)

    _patch_common(monkeypatch, drifted_count=0, qc_status="warn")
    monkeypatch.setattr(rss, "record_clinical_event", _capture)
    _patch_qc_report(
        monkeypatch,
        SampleIntegrityReport(overall_status="warn", relatedness_checks=[_asserted_parent_child(0)]),
    )
    out = asyncio.run(
        _through_the_dialogs(
            _Session(), family_id="FAM1", user=_user(),
            acknowledge_qc=True, qc_acknowledgement_reason="  Repeat genotyping confirms identity.  ",
        )
    )
    assert out["snapshot"]["acknowledged_qc"] is True
    assert out["snapshot"]["qc_acknowledgement_reason"] == "Repeat genotyping confirms identity."
    # The audit distinguishes an unverifiable-check override (qc_status "warn" +
    # qc_unverifiable) from an override of a detected mismatch (qc_status "fail").
    assert captured["after"]["qc_status"] == "warn"
    assert captured["after"]["qc_unverifiable"]


def test_unverifiable_asserted_relatedness_ack_without_reason_is_422(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0, qc_status="warn")
    _patch_qc_report(
        monkeypatch,
        SampleIntegrityReport(overall_status="warn", relatedness_checks=[_asserted_parent_child(0)]),
    )
    audited = _capture_audit(monkeypatch)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            rss.sign_out_report(
                session, family_id="FAM1", user=_user(),
                acknowledge_qc=True, qc_acknowledgement_reason="   ",
            )
        )
    assert (excinfo.value.status_code, excinfo.value.detail) == (
        422,
        "A reason is required to acknowledge a sample-integrity QC concern.",
    )
    assert not _wrote_a_signout(session) and audited == {}


def _refused_by_the_qc(monkeypatch, report: SampleIntegrityReport) -> dict:
    """The Sample-QC gate's refusal of ``report``, after checking nothing was written."""
    _patch_common(monkeypatch, drifted_count=0)
    _patch_qc_report(monkeypatch, report)
    audited = _capture_audit(monkeypatch)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user()))
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["gate"] == "sample_qc"
    assert not _wrote_a_signout(session) and audited == {}
    return excinfo.value.detail


def test_nipt_paternity_and_silent_maternal_pass_through_block(monkeypatch) -> None:
    # NIPT paternity that could not run gates.
    detail = _refused_by_the_qc(
        monkeypatch,
        SampleIntegrityReport(
            overall_status="warn",
            paternity_check=PaternityCheck("FATHER", 2, 1, 0, 0, "warn", "Too few paternal-informative sites."),
        ),
    )
    assert detail["unverifiable_checks"] == ["Sample FATHER (father): too few paternal-informative sites."]

    # The NIPT category QC reports "pass" when maternal transmission is skipped for too
    # few maternal-informative sites — an unverified mother that must gate despite
    # the overall "pass" verdict.
    detail = _refused_by_the_qc(
        monkeypatch,
        SampleIntegrityReport(
            overall_status="pass",
            category_qc_check=NiptCategoryQc(0, 0, 5, 2, 0.4, "pass", "Category distribution within expectation."),
        ),
    )
    assert detail["unverifiable_checks"] == [
        "NIPT maternal lineage could not be verified (too few maternal-informative sites) — possible wrong mother."
    ]


@pytest.mark.parametrize(
    ("report", "unverifiable"),
    [
        pytest.param(
            # Too few informative sites = could-not-run -> gate (its elevated-rate twin, which
            # ran, is below).
            SampleIntegrityReport(
                overall_status="warn",
                mendelian_checks=[
                    MendelianCheck("CHILD", ["FATHER", "MOTHER"], 10, 0, 0.0, "warn", "Too few informative sites.")
                ],
            ),
            "Sample CHILD (child of FATHER and MOTHER): too few informative sites.",
            id="mendelian-too-few-sites",
        ),
        pytest.param(
            # A single-sample / couple / added-relative member whose identity rests solely on
            # the sex check: an indeterminate sex with no anchoring relatedness edge must gate.
            SampleIntegrityReport(
                overall_status="warn",
                application="single",
                sex_checks=[SexCheck("PROBAND", "female", "indeterminate", None, 0, "skip", "No chrX genotypes available.")],
            ),
            "Sample PROBAND: no chrX genotypes available.",
            id="sex-only-identity",
        ),
        pytest.param(
            # NIPT family whose trio could not be resolved -> zero cfDNA checks -> would sign
            # out with no integrity evidence at all. Must gate despite overall_status "skip".
            SampleIntegrityReport(overall_status="skip", application="nipt"),
            "NIPT sample integrity could not be assessed — the trio could not be resolved or the cfDNA "
            "analysis did not run (no paternity or maternal-lineage check).",
            id="nipt-trio-unresolved",
        ),
    ],
)
def test_a_check_that_could_not_run_gates_the_sign_out(monkeypatch, report, unverifiable) -> None:
    # A swap that manifests as MISSING data leaves the check unable to run (it never
    # becomes "fail"), so it gates as a check that could not run, named with its sample.
    detail = _refused_by_the_qc(monkeypatch, report)
    assert detail["unverifiable_checks"] == [unverifiable]
    assert detail["message"] == f"{_COULD_NOT_RUN} {_RESOLVE_OR_ACKNOWLEDGE}"


@pytest.mark.parametrize(
    "report",
    [
        pytest.param(
            # A non-asserted ("unrelated") pair with no sites is NOT a swap-relevant assertion.
            SampleIntegrityReport(
                overall_status="warn",
                relatedness_checks=[
                    RelatednessCheck("A", "B", "unrelated", "indeterminate", 0.0, 0.0, 0, "warn", "x")
                ],
            ),
            id="unasserted-pair-without-sites",
        ),
        pytest.param(
            # A fully-verified asserted edge ran fine.
            SampleIntegrityReport(overall_status="pass", relatedness_checks=[_asserted_parent_child(5000, status="pass")]),
            id="verified-parent-child",
        ),
        pytest.param(
            # An elevated (but measured) Mendelian error rate over enough sites is a
            # ran-and-concerning "warn" and must NOT newly gate.
            SampleIntegrityReport(
                overall_status="warn",
                mendelian_checks=[
                    MendelianCheck("CHILD", ["FATHER", "MOTHER"], 5000, 150, 0.03, "warn", "Elevated Mendelian-error rate.")
                ],
            ),
            id="mendelian-elevated-rate",
        ),
        pytest.param(
            # The child's sex is indeterminate but a passing parent-child relatedness anchors its
            # identity, so sex is redundant and must NOT newly gate (no over-block on trios).
            SampleIntegrityReport(
                overall_status="warn",
                application="wgs",
                relatedness_checks=[_asserted_parent_child(5000, status="pass")],
                sex_checks=[SexCheck("CHILD", "male", "indeterminate", None, 0, "skip", "No chrX genotypes available.")],
            ),
            id="indeterminate-sex-anchored-by-relatedness",
        ),
        pytest.param(
            # A NIPT report whose paternity + category checks ran fine must NOT be gated by the
            # no-evidence branch (no false positive).
            SampleIntegrityReport(
                overall_status="pass",
                application="nipt",
                paternity_check=PaternityCheck("FATHER", 40, 2, 60, 55, "pass", "Paternity supported."),
                category_qc_check=NiptCategoryQc(1, 2, 60, 30, 0.5, "pass", "Within expectation."),
            ),
            id="nipt-checks-ran",
        ),
    ],
)
def test_a_check_that_ran_does_not_gate_the_sign_out(monkeypatch, report) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _patch_qc_report(monkeypatch, report)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
    assert out["snapshot"]["acknowledged_qc"] is False
    assert out["snapshot"]["qc_acknowledgement_reason"] is None
    assert captured["after"]["qc_unverifiable"] == []


def test_audit_records_qc_status_and_acknowledgement(monkeypatch) -> None:
    captured: dict = {}

    async def _capture(*args, **kwargs):
        captured.update(kwargs)

    _patch_common(monkeypatch, drifted_count=0, qc_status="fail")
    monkeypatch.setattr(rss, "record_clinical_event", _capture)
    asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_qc=True,
            qc_acknowledgement_reason="repeat genotyping confirms identity",
        )
    )
    after = captured["after"]
    assert after["qc_status"] == "fail"
    assert after["acknowledged_qc"] is True
    assert after["qc_acknowledgement_reason"] == "repeat genotyping confirms identity"
    assert ", QC override acknowledged" in captured["summary"]


# ---------------------------------------------------------------------------
# Each reason of a Sample-QC refusal names its sample, pair or child
# ---------------------------------------------------------------------------

_NO_CHRX = "No chrX genotypes available for sex inference."
_PARTNERS_NAMED = [
    "Sample PARTNER_A: no chrX genotypes available for sex inference.",
    "Sample PARTNER_B: no chrX genotypes available for sex inference.",
]

# The refusal's message: a sentence for each kind of concern the gate holds, then what to do
#. The concerns themselves are in the refusal's lists, one group each.
_QC_FAILED = "Sample-integrity QC status is 'fail' (possible sample or pedigree swap — TF-06 H4)."
_COULD_NOT_RUN = (
    "A sample-integrity check that confirms the pedigree or a sample's identity could not run. "
    "A sample swap can present as missing data rather than a mismatch."
)
_NIPT_CHECK_FAILED = "A NIPT quality check failed."
_RESOLVE_OR_ACKNOWLEDGE = (
    "Resolve each concern listed, or acknowledge them with a reason to sign out anyway."
)


def _couple_without_chrx() -> SampleIntegrityReport:
    """A carrier couple whose callset holds no chrX site: both sex checks could not run, with
    one message, and no relatedness check anchors either partner."""
    return SampleIntegrityReport(
        overall_status="warn",
        application="couple",
        sex_checks=[
            SexCheck("PARTNER_A", "female", "indeterminate", None, 0, "skip", _NO_CHRX),
            SexCheck("PARTNER_B", "male", "indeterminate", None, 0, "skip", _NO_CHRX),
        ],
    )


def _trio_with_ten_sites() -> SampleIntegrityReport:
    """A trio with ten autosomal sites and no chrX: its parent-child and Mendelian checks
    cannot run, as the QC runs them."""
    genotypes = [(0, 1)] * 10
    return evaluate_sample_integrity(
        {"CHILD": genotypes, "FATHER": genotypes, "MOTHER": genotypes},
        {},
        PedigreeSpec(
            recorded_sex={"CHILD": "male", "FATHER": "male", "MOTHER": "female"},
            parents_of={"CHILD": {"father": "FATHER", "mother": "MOTHER"}},
        ),
        profile=profile_for("wgs"),
    )


def _qc_refusal(monkeypatch, report: SampleIntegrityReport) -> dict:
    _patch_common(monkeypatch, drifted_count=0, qc_status=report.overall_status)
    _patch_qc_report(monkeypatch, report)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["gate"] == "sample_qc"
    return excinfo.value.detail


def test_the_qc_refusal_names_the_sample_of_each_reason(monkeypatch) -> None:
    # Neither partner's sex could be checked: the refusal gave "No chrX genotypes available
    # for sex inference." twice and named neither. Each reason names its sample, in the
    # list the report page shows under the message (the message names the kind of
    # concern, the lists hold the concerns).
    detail = _qc_refusal(monkeypatch, _couple_without_chrx())

    assert detail["unverifiable_checks"] == _PARTNERS_NAMED
    assert detail["failed_checks"] == []
    assert detail["warning_checks"] == []
    assert detail["message"] == f"{_COULD_NOT_RUN} {_RESOLVE_OR_ACKNOWLEDGE}"


def test_the_qc_refusal_names_the_pair_and_the_child_with_its_parents(monkeypatch) -> None:
    # The relatedness and Mendelian messages say "too few sites" without the pair or the
    # child they read.
    detail = _qc_refusal(monkeypatch, _trio_with_ten_sites())

    pairs = [
        f"Samples {a} and {b}: too few shared sites to assess relatedness (kinship 0.500, IBS0 "
        "0.00%, 10 sites)."
        for a, b in (("CHILD", "FATHER"), ("CHILD", "MOTHER"), ("FATHER", "MOTHER"))
    ]
    child = (
        "Sample CHILD (child of FATHER and MOTHER): too few informative sites for a reliable "
        "estimate (0/10 sites (0.00%))."
    )
    # The parents are an unrelated pair the pedigree does not assert: no reason of the gate.
    assert detail["unverifiable_checks"] == [pairs[0], pairs[1], child]
    # The acknowledgement prompt lists every concerning check, named the same way; the sex
    # checks that could not run are not among them (they are not warnings or fails).
    assert detail["qc_summary"]["messages"] == [*pairs, child]
    # In the groups the dialog shows, each concern is listed once: the parents' pair is a
    # warning, which does not gate on its own; the checks that could not run are not
    # listed again among the warnings.
    assert detail["warning_checks"] == [pairs[2]]
    assert detail["failed_checks"] == []


def test_the_qc_refusal_names_the_nipt_father(monkeypatch) -> None:
    report = SampleIntegrityReport(
        overall_status="warn",
        application="nipt",
        paternity_check=evaluate_paternity(
            "FATHER",
            hom_alt_transmitted=3,
            hom_alt_not_transmitted=0,
            het_transmitted=0,
            het_not_transmitted=0,
        ),
        fetal_sex_check=evaluate_fetal_sex("indeterminate", 0, 0, 0),
        category_qc_check=evaluate_nipt_category_qc({2: 3, 3: 1}),
    )

    detail = _qc_refusal(monkeypatch, report)

    paternity = (
        "Sample FATHER (father): too few paternal-informative sites (3 homozygous, 0 het) to "
        "assess paternity."
    )
    # The maternal lineage and the fetal sex are read from the cfDNA as a whole: their
    # checks hold no sample, and their sentences stay as they were.
    maternal_unverifiable = (
        "NIPT maternal lineage could not be verified (4/20 maternal-informative sites) — "
        "possible wrong mother."
    )
    assert detail["unverifiable_checks"] == [
        paternity,
        maternal_unverifiable,
    ]
    assert detail["qc_summary"]["messages"] == [
        paternity,
        "Fetal sex indeterminate — too few informative paternal-X sites (0 paternal-X "
        "transmitted, 0 absent of 0 sites).",
        maternal_unverifiable,
    ]
    # The paternity that could not run is listed once, among the checks that could not run.
    assert detail["warning_checks"] == [
        "Fetal sex indeterminate — too few informative paternal-X sites (0 paternal-X "
        "transmitted, 0 absent of 0 sites).",
    ]


def test_a_failed_qc_refusal_names_each_failing_check(monkeypatch) -> None:
    report = SampleIntegrityReport(
        overall_status="fail",
        application="wgs",
        sex_checks=[
            SexCheck(
                "CHILD", "female", "male", 0.01, 500, "fail",
                "Recorded female but genotypes indicate male (1.0% chrX het over 500 sites) — "
                "possible sample swap or mislabel.",
            ),
        ],
        relatedness_checks=[
            RelatednessCheck(
                "CHILD", "FATHER", "parent-child", "unrelated", 0.01, 0.04, 5000, "fail",
                "Recorded parent-child but genotypes look unrelated (kinship 0.010, IBS0 4.00%, "
                "5000 sites) — possible sample swap or wrong parent.",
            ),
        ],
        mendelian_checks=[
            MendelianCheck(
                "CHILD", ["FATHER"], 5000, 600, 0.12, "fail",
                "High Mendelian-error rate 600/5000 sites (12.00%) — likely swap or wrong parent.",
            ),
        ],
    )

    detail = _qc_refusal(monkeypatch, report)

    assert detail["qc_summary"]["messages"] == [
        "Sample CHILD: recorded female but genotypes indicate male (1.0% chrX het over 500 "
        "sites) — possible sample swap or mislabel.",
        "Samples CHILD and FATHER: recorded parent-child but genotypes look unrelated (kinship "
        "0.010, IBS0 4.00%, 5000 sites) — possible sample swap or wrong parent.",
        "Sample CHILD (child of FATHER): high Mendelian-error rate 600/5000 sites (12.00%) — "
        "likely swap or wrong parent.",
    ]
    # Each is a failure, in the group of the checks that failed.
    assert detail["failed_checks"] == detail["qc_summary"]["messages"]
    assert detail["unverifiable_checks"] == [] and detail["warning_checks"] == []
    assert detail["message"] == f"{_QC_FAILED} {_RESOLVE_OR_ACKNOWLEDGE}"


def test_an_acknowledged_refusal_audits_the_named_reasons_and_freezes_the_checks_as_they_are(
    monkeypatch,
) -> None:
    captured: dict = {}

    async def _capture(*args, **kwargs):
        captured.update(kwargs)

    _patch_common(monkeypatch, drifted_count=0, qc_status="warn")
    monkeypatch.setattr(rss, "record_clinical_event", _capture)
    _patch_qc_report(monkeypatch, _couple_without_chrx())
    out = asyncio.run(
        _through_the_dialogs(
            _Session(), family_id="FAM1", user=_user(),
            acknowledge_qc=True, qc_acknowledgement_reason="Both partners were sexed by karyotype.",
        )
    )

    # The audit event records what was acknowledged, each reason with its sample.
    assert captured["after"]["qc_unverifiable"] == _PARTNERS_NAMED
    # The signed record holds each check as the QC made it, beside its sample: the name is
    # not written into the check's message.
    assert [
        (check["sample_id"], check["message"]) for check in out["snapshot"]["sample_qc"]["sex_checks"]
    ] == [("PARTNER_A", _NO_CHRX), ("PARTNER_B", _NO_CHRX)]


@pytest.mark.parametrize(
    ("message", "reads"),
    [
        ("Too few shared sites.", "Sample X: too few shared sites."),
        ("Sex could not be checked: no calls.", "Sample X: sex could not be checked: no calls."),
        # An abbreviation, a name or a lower-case word keeps its first letter.
        ("NIPT paternity could not be verified.", "Sample X: NIPT paternity could not be verified."),
        ("Mendelian consistency could not be verified.", "Sample X: Mendelian consistency could not be verified."),
        ("X-linked sites are missing.", "Sample X: X-linked sites are missing."),
        ("chrX calls are missing.", "Sample X: chrX calls are missing."),
    ],
)
def test_a_reason_reads_on_from_the_name_it_starts_with(message, reads) -> None:
    assert sgm._named("Sample X", message) == reads
    # With nothing to name, the message as it is.
    assert sgm._named(None, message) == message


def _qc(**checks) -> SnapshotSampleQc:
    return built(SnapshotSampleQc, sample_qc(**checks))


def test_a_check_without_its_message_still_gives_its_reason() -> None:
    qc = _qc(
        relatedness_checks=[relatedness_check("CHILD", "FATHER", informative_sites=0)],
        mendelian_checks=[
            mendelian_check("CHILD", ["MOTHER"], informative_sites=0),
            mendelian_check("SIB", [], informative_sites=0, message="Too few informative sites for a reliable estimate."),
        ],
        paternity_check=paternity_check(
            "FATHER", hom_alt_transmitted=0, hom_alt_not_transmitted=0, het_transmitted=0, het_not_transmitted=0
        ),
        sex_checks=[sex_check("AUNT", inferred_sex="indeterminate")],
    )

    assert sgm._unverifiable_swap_checks(qc) == [
        "Samples CHILD and FATHER: relatedness (expected parent-child) could not be verified.",
        "Sample CHILD (child of MOTHER): Mendelian consistency could not be verified.",
        "Sample SIB: too few informative sites for a reliable estimate.",
        "Sample FATHER (father): NIPT paternity could not be verified (too few "
        "paternal-informative sites).",
        "Sample AUNT: sex/identity could not be verified, and no relatedness check anchors this "
        "sample.",
    ]
    # The prompt lists only checks with a message, each named.
    summary = sgm._qc_failure_summary(
        _qc(
            sex_checks=[sex_check("AUNT", status="warn")],
            paternity_check=paternity_check("FATHER", status="warn", message="Paternal transmission off its expectation."),
        ),
        [],
        [],
    )
    assert summary["messages"] == ["Sample FATHER (father): paternal transmission off its expectation."]


# ---------------------------------------------------------------------------
# A failure does not hide a check that could not run: each group of concerns is listed,
# and audited, on its own
# ---------------------------------------------------------------------------

_WRONG_FATHER = (
    "Samples CHILD and FATHER: recorded parent-child but genotypes look unrelated (kinship "
    "0.010, IBS0 4.00%, 5000 sites) — possible sample swap or wrong parent."
)
_RELATIVE_UNCHECKED = "Sample RELATIVE: no chrX genotypes available for sex inference."
_PARENTS_RELATED = (
    "Samples FATHER and MOTHER: parents look third-degree — possible consanguinity (kinship "
    "0.060, IBS0 1.00%, 5000 sites)."
)


def _failed_trio_beside_an_unchecked_relative() -> SampleIntegrityReport:
    """A trio whose child does not look like the recorded father's, and whose parents look
    related, beside a relative of the family whose callset holds no chrX: her sex, the only
    check of her identity (no relatedness check the pedigree asserts covers her), could not
    run."""
    return SampleIntegrityReport(
        overall_status="fail",
        application="wgs",
        sex_checks=[
            SexCheck(
                "CHILD", "male", "male", 0.01, 500, "pass",
                "Genotype-inferred sex matches the record (1.0% chrX het over 500 sites).",
            ),
            SexCheck("RELATIVE", "female", "indeterminate", None, 0, "skip", _NO_CHRX),
        ],
        relatedness_checks=[
            RelatednessCheck(
                "CHILD", "FATHER", "parent-child", "unrelated", 0.01, 0.04, 5000, "fail",
                "Recorded parent-child but genotypes look unrelated (kinship 0.010, IBS0 4.00%, "
                "5000 sites) — possible sample swap or wrong parent.",
            ),
            RelatednessCheck(
                "CHILD", "MOTHER", "parent-child", "parent-child", 0.25, 0.0, 5000, "pass",
                "Confirmed parent-child (kinship 0.250, IBS0 0.00% (parent-child below 0.80%), "
                "5000 sites).",
            ),
            RelatednessCheck(
                "FATHER", "MOTHER", "unrelated", "third-degree", 0.06, 0.01, 5000, "warn",
                "Parents look third-degree — possible consanguinity (kinship 0.060, IBS0 1.00%, "
                "5000 sites).",
            ),
        ],
    )


def test_a_failed_qc_refusal_lists_the_check_that_could_not_run_beside_the_failure(
    monkeypatch,
) -> None:
    # The relative whose sex could not be checked gates on its own: the message names both
    # kinds of concern, the failure and the check that could not run, and each concern is in
    # its own group, once, so the dialog lists it and the reason written there covers it.
    detail = _qc_refusal(monkeypatch, _failed_trio_beside_an_unchecked_relative())

    assert detail["message"] == f"{_QC_FAILED} {_COULD_NOT_RUN} {_RESOLVE_OR_ACKNOWLEDGE}"
    assert detail["failed_checks"] == [_WRONG_FATHER]
    assert detail["unverifiable_checks"] == [_RELATIVE_UNCHECKED]
    assert detail["nipt_failed_checks"] == []
    assert detail["warning_checks"] == [_PARENTS_RELATED]
    # The skipped sex check is no warning or failure of its own: the summary never held it.
    assert _RELATIVE_UNCHECKED not in detail["qc_summary"]["messages"]


def test_an_acknowledged_refusal_audits_each_group_its_dialog_listed(monkeypatch) -> None:
    # The audit event records every group the refusal listed, as the dialog showed them, so
    # the trail says what the acknowledgement covered: which checks failed and the warnings
    # beside them, not the QC status alone.
    detail = _qc_refusal(monkeypatch, _failed_trio_beside_an_unchecked_relative())
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _sign_out(
            _Session(), family_id="FAM1", user=_user(), acknowledge_qc=True,
            qc_acknowledgement_reason="Father re-sampled; the relative was sexed by karyotype.",
            qc_concerns_fingerprint=detail["concerns_fingerprint"],
        )
    )

    after = captured["after"]
    # The fingerprint of the groups the dialog showed, which the acknowledgement covered.
    assert after["qc_concerns_fingerprint"] == detail["concerns_fingerprint"]
    assert after["qc_failed"] == detail["failed_checks"] == [_WRONG_FATHER]
    assert after["qc_unverifiable"] == detail["unverifiable_checks"] == [_RELATIVE_UNCHECKED]
    assert after["nipt_failed_checks"] == detail["nipt_failed_checks"] == []
    assert after["qc_warnings"] == detail["warning_checks"] == [_PARENTS_RELATED]
    assert after["qc_status"] == "fail" and after["acknowledged_qc"] is True
    assert out["snapshot"]["qc_acknowledgement_reason"] == (
        "Father re-sampled; the relative was sexed by karyotype."
    )


def test_a_sign_out_the_qc_does_not_gate_audits_its_warnings_and_no_other_concern(
    monkeypatch,
) -> None:
    # Warnings alone do not gate: no dialog, no acknowledgement, and the event says which
    # warnings the signed QC held.
    report = SampleIntegrityReport(
        overall_status="warn",
        application="wgs",
        relatedness_checks=[_failed_trio_beside_an_unchecked_relative().relatedness_checks[2]],
    )
    _patch_common(monkeypatch, drifted_count=0, qc_status="warn")
    _patch_qc_report(monkeypatch, report)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))

    assert out["snapshot"]["acknowledged_qc"] is False
    after = captured["after"]
    assert (after["qc_failed"], after["qc_unverifiable"], after["nipt_failed_checks"]) == ([], [], [])
    assert after["qc_warnings"] == [_PARENTS_RELATED]


def test_a_failed_check_without_its_message_is_listed_by_what_it_is() -> None:
    # No failure is left out of the list the dialog shows: one without a message of its own
    # is named by what it is. A warning without one has nothing to say, as in the summary.
    qc = _qc(
        sex_checks=[sex_check("CHILD", status="fail")],
        relatedness_checks=[relatedness_check("CHILD", "FATHER", status="fail")],
        mendelian_checks=[mendelian_check("CHILD", ["FATHER", "MOTHER"], status="fail")],
        paternity_check=paternity_check("FATHER", status="fail"),
        fetal_sex_check=fetal_sex_check(status="warn"),
        category_qc_check=category_qc_check(status="fail"),
    )

    assert sgm._failed_qc_checks(qc) == [
        "Sample CHILD: sex check failed.",
        "Samples CHILD and FATHER: relatedness check failed.",
        "Sample CHILD (child of FATHER and MOTHER): Mendelian check failed.",
        "Sample FATHER (father): NIPT paternity check failed.",
        "NIPT category-distribution check failed.",
    ]
    assert sgm._warning_qc_checks(qc, []) == []


# ---------------------------------------------------------------------------
# Sequencing QC and the cut-offs it was judged against
# ---------------------------------------------------------------------------


def _qc_context() -> object:
    return types.SimpleNamespace(
        family_uuid="u1",
        family_id="FAM1",
        assembly_id=None,
        assembly_name="GRCh38",
        sample_rows=[
            {
                "sample_id": "HG002",
                # The context query aliases samples.metadata to `sample_metadata`;
                # reading the wrong key here yields an empty map and no error. Sequenced
                # long-read and then short-read: the QC of each analysis.
                "sample_metadata": {
                    "sequencing_qc": {
                        "long_read_wgs": {"depth": {"mean_depth": 18.57}},
                        "short_read_wgs": {"depth": {"mean_depth": 35.0}},
                    }
                },
            },
            {"sample_id": "NOQC", "sample_metadata": {}},
        ],
    )


async def _resolve_by_analysis(session, *, family_uuid, analysis):
    # The analysis's own profile first, then the default (resolve_analysis_qc_thresholds).
    own = {"long_read_wgs": "Long-read WGS", "short_read_wgs": "Short-read WGS"}[analysis]
    return {
        "profiles": [{"key": analysis, "label": own}, {"key": "default", "label": "Default"}],
        "thresholds": {
            "depth.mean_depth": {"warn_value": 20.0, "error_value": 10.0, "warn_profile_key": analysis, "error_profile_key": "default"}
        },
    }


def test_snapshot_freezes_the_cut_offs_the_qc_verdict_was_judged_against(monkeypatch) -> None:
    from backend.app.services import qc_threshold_service as qts

    monkeypatch.setattr(qts, "resolve_analysis_qc_thresholds", _resolve_by_analysis)

    frozen = json_of(asyncio.run(rss._canonical_sequencing_qc(_Session(), _qc_context(), WHOLE_FAMILY)))

    # The chip a reviewer saw said "warning" *relative to limits that can be changed
    # afterwards*. Without these, a signed report cannot say what its own QC display
    # meant at the time: each analysis's, with the profiles its cut-offs came from.
    assert sorted(frozen["analyses"]) == ["long_read_wgs", "short_read_wgs"]
    long_read = frozen["analyses"]["long_read_wgs"]
    assert [profile["key"] for profile in long_read["profiles"]] == ["long_read_wgs", "default"]
    assert long_read["thresholds"] == {
        "depth.mean_depth": {
            "warn_value": 20.0, "error_value": 10.0, "warn_profile_key": "long_read_wgs", "error_profile_key": "default"
        }
    }
    assert "HG002" in long_read["samples"], "the sample's QC verdict must be frozen too"
    assert long_read["samples"]["HG002"]["verdict"] == "warn"
    assert frozen["analyses"]["short_read_wgs"]["samples"]["HG002"]["verdict"] == "pass"
    # A sample with no recorded QC contributes nothing rather than a fabricated pass.
    assert "NOQC" not in long_read["samples"]
    # Only a failed lookup carries the marker: an ordinary snapshot holds none.
    assert frozen["unavailable"] is None


def test_a_sign_out_of_one_analysis_freezes_its_own_sequencing_qc(monkeypatch) -> None:
    from backend.app.services import qc_threshold_service as qts

    monkeypatch.setattr(qts, "resolve_analysis_qc_thresholds", _resolve_by_analysis)
    scope = SignoutScope(analysis="short_read_wgs", own={}, held=frozenset({"long_read_wgs", "short_read_wgs"}))

    frozen = json_of(asyncio.run(rss._canonical_sequencing_qc(_Session(), _qc_context(), scope)))

    assert list(frozen["analyses"]) == ["short_read_wgs"]


def test_snapshot_sequencing_qc_survives_an_unresolvable_profile(monkeypatch) -> None:
    async def _explode(session, *, family_uuid, analysis):
        raise RuntimeError("clickhouse is down")

    from backend.app.services import qc_threshold_service as qts

    monkeypatch.setattr(qts, "resolve_analysis_qc_thresholds", _explode)

    frozen = json_of(asyncio.run(rss._canonical_sequencing_qc(_Session(), _qc_context(), WHOLE_FAMILY)))

    # QC display is advisory; it has never been allowed to break sign-out. But the
    # frozen block must say the cut-offs could not be read: empty on its own is the
    # shape of a family imported without QC outputs.
    assert frozen == {"analyses": {}, "unavailable": "QC thresholds could not be resolved"}


_QC_GAP = {
    "section": "sequencing_qc",
    "item": "Sequencing-QC cut-offs",
    "reason": "QC thresholds could not be resolved",
}


@pytest.mark.parametrize("projects", [None, frozenset({"project-uuid", "another-project"})])
def test_the_snapshot_reads_no_review_of_the_readers_other_projects(monkeypatch, projects: frozenset[str] | None) -> None:
    """A superuser (None) and a user of several projects may open reviews that another reader of the same
    record may not: the record reads none of them."""
    _patch_common(monkeypatch, drifted_count=0)
    family, sections, read_for = rss.build_family_metadata_context, rss.build_record_sections, []

    async def _context(*args, **kwargs):
        context = await family(*args, **kwargs)
        context.user_project_ids = projects
        return context

    async def _sections(session, *, context, **read):
        read_for.append(context.user_project_ids)
        return await sections(session, context=context, **read)

    monkeypatch.setattr(rss, "build_family_metadata_context", _context)
    monkeypatch.setattr(rss, "build_record_sections", _sections)
    asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user()))
    assert read_for == [frozenset()]


def test_snapshot_gaps_list_what_the_record_could_not_capture() -> None:
    snapshot = built(
        ReportSnapshotBody,
        quiet_body(
            modules=[
                module(),
                module(key="monarch", label="Monarch", version="unavailable", detail="lookup failed"),
            ],
            sequencing_qc={"analyses": {}, "unavailable": "QC thresholds could not be resolved"},
        ),
    )
    assert rss.snapshot_gaps(snapshot) == [
        _QC_GAP,
        {"section": "modules", "item": "Monarch", "reason": "lookup failed"},
    ]
    complete = built(ReportSnapshotBody, quiet_body(modules=[module()], sequencing_qc=sequencing_qc()))
    assert rss.snapshot_gaps(complete) == []


def _capture_audit(monkeypatch) -> dict:
    captured: dict = {}

    async def _capture(*args, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(rss, "record_clinical_event", _capture)
    return captured


def _patch_qc_thresholds(monkeypatch, resolver) -> None:
    from backend.app.services import qc_threshold_service as qts

    monkeypatch.setattr(qts, "resolve_analysis_qc_thresholds", resolver)

    # A family whose samples recorded sequencing QC, whose cut-offs are then resolved.
    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return _qc_context()

    monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(sq, "build_family_metadata_context", _ctx)


def test_sign_out_audit_records_what_the_snapshot_could_not_capture(monkeypatch) -> None:
    async def _explode(session, *, family_uuid, analysis):
        raise RuntimeError("clickhouse is down")

    _patch_common(monkeypatch, drifted_count=0)
    _patch_qc_thresholds(monkeypatch, _explode)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))

    # The sign-out still happens, but the trail says the record is incomplete.
    assert out["snapshot"]["sequencing_qc"]["unavailable"] == "QC thresholds could not be resolved"
    assert captured["after"]["not_captured"] == [_QC_GAP]
    assert "1 part(s) not captured" in captured["summary"]
    # So does the response, as a read of the new version would.
    assert out["not_captured"] == [_QC_GAP]


def test_a_complete_sign_out_records_no_gaps(monkeypatch) -> None:
    async def _complete_qc(session, context, scope):
        return sequencing_qc()

    _patch_common(monkeypatch, drifted_count=0)
    monkeypatch.setattr(rss, "_canonical_sequencing_qc", _complete_qc)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))

    assert captured["after"]["not_captured"] == []
    assert "not captured" not in captured["summary"]
    assert out["not_captured"] == []


def test_acknowledging_drift_without_a_reason_is_422(monkeypatch) -> None:
    # Overriding the evidence-drift gate is attested like the QC override.
    _patch_common(monkeypatch, drifted_count=1)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            rss.sign_out_report(
                _Session(),
                family_id="FAM1",
                user=_user(),
                acknowledge_drift=True,
                drift_acknowledgement_reason="   ",  # whitespace-only == empty
            )
        )
    assert excinfo.value.status_code == 422
    assert "reason" in str(excinfo.value.detail)


def test_no_drift_needs_no_drift_reason(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    out = asyncio.run(
        _sign_out(_Session(), family_id="FAM1", user=_user(), acknowledge_drift=True)
    )
    assert out["snapshot"]["acknowledged_drift"] is False
    assert out["snapshot"]["drift_acknowledgement_reason"] is None


def test_reported_structural_variants_are_frozen_and_hashed(monkeypatch) -> None:
    # The report page renders structural variants tagged for reporting, so the signed
    # snapshot must hold them: a reported CNV is signed as it is printed.
    def _body(structural):
        def _sv_reviews(_reviews):
            return built(list[SnapshotReportedStructuralVariant], structural)

        _patch_common(monkeypatch, drifted_count=0)
        monkeypatch.setattr(rss, "reported_structural_variants", _sv_reviews)
        return json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))

    # With the class its review shows, by the family page's rule, as the reader freezes it
    # (test_the_class_frozen_is_the_one_rule_of_the_family_page_worked_out_at_sign_out).
    cnv = reported_structural_variant(
        "DEL-1-1000-2000",
        classification="pathogenic",
        cnv_class="Pathogenic",
        cnv_point_total=1.0,
        cnv_acmg={"kind": "loss", "criteria": [], "point_total": None, "classification": None},
        class_shown="Pathogenic - class 5",
    )
    with_cnv = _body([cnv])
    without = _body([])
    assert with_cnv["reported_structural_variants"] == [cnv]
    assert without["reported_structural_variants"] == []
    assert rss.canonical_hash(with_cnv) != rss.canonical_hash(without)


class _CheckResult:
    def __init__(self, row):
        self._row = row

    def mappings(self):
        return self

    def first(self):
        return self._row

    def all(self):
        return []


class _CheckSession:
    """Answers the latest-sign-out lookup with a fixed row (or none), and the review reads with
    no row (the reported reviews are stood in for)."""

    def __init__(self, row) -> None:
        self._row = row

    async def execute(self, *args, **kwargs):
        return _CheckResult(self._row)


def _signed_row(snapshot: dict) -> dict:
    import json as _json

    # Stored the way sign_out_report stores it: JSON-encoded, read back from JSONB.
    return {
        "version": 3,
        "content_hash": "h" * 64,
        "snapshot": _json.loads(_json.dumps({**SIGNOUT_FIELDS, **snapshot}, default=str)),
    }


def _patch_check(monkeypatch, *, reviews):
    _patch_common(monkeypatch, drifted_count=0)

    def _reviews(_reviews):
        return built(list[SnapshotReportedVariant], [reported_variant(**item) for item in reviews])

    async def _sequencing_qc(session, context, scope=None):
        return sequencing_qc()

    monkeypatch.setattr(rss, "reported_variants", _reviews)
    monkeypatch.setattr(rss, "_canonical_sequencing_qc", _sequencing_qc)
    stub_no_finding_reviews(monkeypatch)


def _gate_message(state: dict | None = None, unfinished: dict | None = None) -> str:
    """``_import_gate_message`` over the frozen state as the record holds it."""
    return sgm._import_gate_message(
        None if state is None else built(SnapshotImportIncomplete, state),
        None if unfinished is None else built(dict[str, SnapshotUnfinishedImport], unfinished),
    )


_REVIEW = reported_variant()


def test_signout_check_without_any_signout(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(None), family_id="FAM1", user=_user())
    )
    assert out["version"] is None and out["matches"] is None
    assert out["changed_sections"] == []
    assert out["not_captured"] == []


def test_signout_check_matches_unchanged_content(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    # Per-sign-out fields and a newer build identity are not report content.
    signed = {**signed, "version": 3, "signed_out_by": "someone", "generated_at": "2026-09-01T10:00:00+00:00"}
    signed["software"] = {"version": "0.0.9", "git_sha": "old"}
    out = asyncio.run(
        check.compare_report_with_latest_signout(
            _CheckSession(_signed_row(signed)), family_id="FAM1", user=_user()
        )
    )
    assert out["version"] == 3
    assert out["matches"] is True
    assert out["changed_sections"] == []
    assert out["not_captured"] == []
    # Every section is compared: nothing is left out as not compared.
    assert "not_compared" not in out


def test_signout_check_names_what_the_signed_record_could_not_capture(monkeypatch) -> None:
    # QC thresholds could not be read at sign-out, so the signed record froze an
    # explicit marker. The report page must say so beside the signed banner.
    _patch_check(monkeypatch, reviews=[_REVIEW])
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    signed["sequencing_qc"] = {**signed["sequencing_qc"], "unavailable": "QC thresholds could not be resolved"}
    out = asyncio.run(
        check.compare_report_with_latest_signout(
            _CheckSession(_signed_row(signed)), family_id="FAM1", user=_user()
        )
    )
    assert out["not_captured"] == [_QC_GAP]
    # The thresholds resolve now, so the live section differs from the signed one.
    assert out["changed_sections"] == ["sequencing_qc"]


def test_signout_check_flags_a_review_changed_after_signout(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    # After sign-out, the analyst reclassifies the reported variant.
    _patch_check(monkeypatch, reviews=[{**_REVIEW, "acmg_class": "acmg_class_5"}])
    out = asyncio.run(
        check.compare_report_with_latest_signout(
            _CheckSession(_signed_row(signed)), family_id="FAM1", user=_user()
        )
    )
    assert out["matches"] is False
    assert out["changed_sections"] == ["reported_variants"]



# ---------------------------------------------------------------------------
# Incomplete-import gate: a family whose package import partly failed
# ---------------------------------------------------------------------------

# The import_incomplete flag as sign-out reads and freezes it
# (import_incomplete_state): what family_package_registration._flag_family_import_incomplete
# records, without each failure's scope.
_IMPORT_JOB_ID = "3f6c1a2e-8b4d-4e5f-9a7b-1c2d3e4f5a6b"
_INCOMPLETE = {
    "at": "2026-09-12T10:14:00+00:00",
    "failed_datasets": ["snv", "sv"],
    "imported_datasets": ["coverage"],
    # The import job that holds each dataset's error.
    "job_id": _IMPORT_JOB_ID,
    "failed_jobs": {"snv": _IMPORT_JOB_ID, "sv": _IMPORT_JOB_ID},
    # The analysis each failure is of: the package named none.
    "failed_analysis_types": {"snv": ["unspecified"], "sv": ["unspecified"]},
}


def _failure(scope: dict, job_id: str | None, analysis_type: str | None = "unspecified") -> dict:
    """One failure of a flag as the import writes it (family_package_flags._flag_payload)."""
    return {
        "scope": scope,
        "job_id": job_id,
        "analysis_type": analysis_type,
        "at": _INCOMPLETE["at"],
        "imported_datasets": list(_INCOMPLETE["imported_datasets"]),
    }


# The flag as the import writes it: with each failure too, which is not frozen.
_INCOMPLETE_FLAG = {
    **_INCOMPLETE,
    "failed_scopes": {
        "snv": [_failure({"source": "clair3", "samples": None}, _IMPORT_JOB_ID)],
        "sv": [_failure({"source": None, "samples": None}, _IMPORT_JOB_ID)],
    },
}
# Every failure outside an import job and of no analysis (single-file uploads): the flag names
# no job.
_UPLOADS_INCOMPLETE = {
    **_INCOMPLETE,
    "job_id": None,
    "failed_jobs": {"snv": None, "sv": None},
    "failed_analysis_types": {"snv": [None], "sv": [None]},
}
_UPLOADS_INCOMPLETE_FLAG = {
    **_UPLOADS_INCOMPLETE,
    "failed_scopes": {
        "snv": [_failure({"source": "clair3", "samples": None}, None, None)],
        "sv": [_failure({"source": None, "samples": None}, None, None)],
    },
}
_IMPORT_ACK_REASON = "SV calls are not part of this referral; SNV re-import is booked."


def _inserts(session: _Session) -> list:
    return [args for args, _ in session.executed if args and "INSERT" in str(args[0])]


def test_incomplete_import_blocks_sign_out(monkeypatch) -> None:
    # A partly failed import leaves the family in place, flagged. Signing it out would
    # release a report that may silently lack datasets, so it is refused like a failing
    # Sample QC: a structured 409 naming what the import left incomplete.
    _patch_common(monkeypatch, drifted_count=0, import_incomplete=_INCOMPLETE)
    captured = _capture_audit(monkeypatch)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user()))

    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    assert detail["gate"] == "import_incomplete"
    assert detail["import_incomplete"] == _INCOMPLETE
    assert "snv" in detail["message"] and "sv" in detail["message"]
    assert "coverage" in detail["message"]
    # It points to the job whose record holds each dataset's error.
    assert f"import job {_IMPORT_JOB_ID}" in detail["message"]
    assert _inserts(session) == [], "nothing may be written for a refused sign-out"
    assert captured == {}, "nor audited"


def test_incomplete_import_acknowledged_without_reason_is_422(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0, import_incomplete=_INCOMPLETE)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            rss.sign_out_report(
                _Session(),
                family_id="FAM1",
                user=_user(),
                acknowledge_import_incomplete=True,
                import_incomplete_acknowledgement_reason="   ",  # whitespace-only == empty
            )
        )
    assert excinfo.value.status_code == 422
    assert "reason" in str(excinfo.value.detail)


def test_acknowledged_incomplete_import_is_frozen_and_audited(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0, import_incomplete=_INCOMPLETE)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_import_incomplete=True,
            import_incomplete_acknowledgement_reason=f"  {_IMPORT_ACK_REASON}  ",
        )
    )

    snapshot = out["snapshot"]
    # What the import left incomplete, and the attested reason, are inside the hashed
    # record — not added beside it.
    assert snapshot["import_incomplete"] == _INCOMPLETE
    assert snapshot["acknowledged_import_incomplete"] is True
    assert snapshot["import_incomplete_acknowledgement_reason"] == _IMPORT_ACK_REASON
    assert out["content_hash"] == rss.canonical_hash(snapshot)
    # Surfaced at top level, as the list/detail endpoints do.
    assert out["import_incomplete_acknowledged"] is True
    assert out["import_incomplete_acknowledgement_reason"] == _IMPORT_ACK_REASON
    assert out["import_incomplete_job_id"] == _IMPORT_JOB_ID
    # And in the clinical audit event, as the QC override is.
    after = captured["after"]
    assert after["import_incomplete"] == _INCOMPLETE
    assert after["acknowledged_import_incomplete"] is True
    assert after["import_incomplete_acknowledgement_reason"] == _IMPORT_ACK_REASON
    assert ", incomplete import acknowledged" in captured["summary"]


def test_a_complete_import_needs_no_acknowledgement(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0, import_incomplete=None)
    captured = _capture_audit(monkeypatch)
    # An acknowledgement with nothing to acknowledge records nothing.
    out = asyncio.run(
        _sign_out(
            _Session(), family_id="FAM1", user=_user(), acknowledge_import_incomplete=True
        )
    )
    assert out["snapshot"]["import_incomplete"] is None
    assert out["snapshot"]["acknowledged_import_incomplete"] is False
    assert out["snapshot"]["import_incomplete_acknowledgement_reason"] is None
    assert out["import_incomplete_acknowledged"] is False
    assert captured["after"]["import_incomplete"] is None
    assert captured["after"]["acknowledged_import_incomplete"] is False
    assert "incomplete import" not in captured["summary"]


def test_the_import_gate_is_acknowledged_independently_of_drift_and_qc(monkeypatch) -> None:
    # All three concerns at once. The gates fire in order — evidence drift, Sample QC,
    # then the incomplete import — and each needs its own acknowledgement with a reason:
    # acknowledging one never waives another.
    drift = {"acknowledge_drift": True, "drift_acknowledgement_reason": "drift reviewed"}
    qc = {"acknowledge_qc": True, "qc_acknowledgement_reason": "identity confirmed"}
    imp = {
        "acknowledge_import_incomplete": True,
        "import_incomplete_acknowledgement_reason": _IMPORT_ACK_REASON,
    }

    def attempt(**acknowledgements):
        # Each acknowledgement given in its dialog, once its gate refuses.
        _patch_common(
            monkeypatch, drifted_count=1, qc_status="fail", import_incomplete=_INCOMPLETE
        )
        return asyncio.run(
            _through_the_dialogs(_Session(), family_id="FAM1", user=_user(), **acknowledgements)
        )

    with pytest.raises(HTTPException) as only_import:
        attempt(**imp)
    assert only_import.value.detail["gate"] == "evidence_drift"
    with pytest.raises(HTTPException) as import_and_drift:
        attempt(**imp, **drift)
    assert import_and_drift.value.detail["gate"] == "sample_qc"
    with pytest.raises(HTTPException) as drift_and_qc:
        attempt(**drift, **qc)
    assert drift_and_qc.value.detail["gate"] == "import_incomplete"

    out = attempt(**drift, **qc, **imp)
    assert out["snapshot"]["acknowledged_drift"] is True
    assert out["snapshot"]["acknowledged_qc"] is True
    assert out["snapshot"]["acknowledged_import_incomplete"] is True


def test_the_import_state_is_bound_into_the_content_hash(monkeypatch) -> None:
    def _body_hash(flag) -> str:
        _patch_common(monkeypatch, drifted_count=0, import_incomplete=flag)
        body = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
        assert body["import_incomplete"] == flag
        return rss.canonical_hash(body)

    assert _body_hash(None) == _body_hash(None)  # deterministic
    assert _body_hash(None) != _body_hash(_INCOMPLETE)
    assert _body_hash(_INCOMPLETE) != _body_hash({**_INCOMPLETE, "failed_datasets": ["snv"]})


# ---------------------------------------------------------------------------
# The package folder the family came from, changed or gone after its import (owner, 2026-11-11)
# ---------------------------------------------------------------------------

_DELIVERY_ID = "00000000-0000-4000-8000-0000000000d1"
# The change as the watcher records it and the sign-out freezes it
# (package_changed_after_import.source_change_out).
_SOURCE_CHANGED = {
    "analysis_type": "short_read_wgs",
    "delivery_id": _DELIVERY_ID,
    "folder": "FAM1",
    "kind": "changed",
    "imported_fingerprint": "a" * 64,
    "fingerprint": "b" * 64,
    "listed": True,
    "added": ["qc/report.html"],
    "removed": [],
    "changed": ["alignments/PROBAND.cram"],
    "added_count": 1,
    "removed_count": 0,
    "changed_count": 1,
    "detected_at": "2026-11-11T10:00:00+00:00",
    "found_at_sign_out": False,
    "archived": None,
    "refused": None,
}
_SOURCE_GONE = {
    **_SOURCE_CHANGED,
    "kind": "gone",
    "fingerprint": None,
    "listed": False,
    "added": [],
    "changed": [],
    "added_count": None,
    "removed_count": None,
    "changed_count": None,
}
_SOURCE_ACK_REASON = "The CRAM was re-aligned with the same reads; the reported variants are unaffected."


def _patch_source_change(monkeypatch, change) -> None:
    """The family's package folder changes as the sign-out finds them: ``change`` (one, or a list:
    one per analysis), or none."""

    async def _change(session, family_uuid):
        assert family_uuid == "u1"
        changes = change if isinstance(change, list) else ([] if change is None else [change])
        return built(list[SnapshotPackageSourceChange], [package_source_change(**entry) for entry in changes])

    monkeypatch.setattr(signout_import_state, "package_source_changes_state", _change)


def _without_when(change):
    return {key: value for key, value in change.items() if key != "detected_at"}


def test_a_package_folder_changed_after_its_import_gates_the_sign_out(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _patch_source_change(monkeypatch, _SOURCE_CHANGED)
    captured = _capture_audit(monkeypatch)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user()))

    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    assert detail["gate"] == "package_source_change"
    assert detail["package_source_changes"] == [_SOURCE_CHANGED]
    assert (
        "The package folder this family's short-read WGS data was imported from (FAM1) has changed since its "
        "import: 1 file(s) added, 1 changed in size or time" in detail["message"]
    )
    assert "read files (IGV), signal tracks and QC report" in detail["message"]
    # The fingerprint covers the change without when the watcher found it.
    assert detail["concerns_fingerprint"] == rss.concerns_fingerprint(
        "package_source_change", {"package_source_changes": [_without_when(_SOURCE_CHANGED)]}
    )
    assert _inserts(session) == [] and captured == {}


def test_each_analysiss_changed_package_folder_gates_the_sign_out_and_is_named(monkeypatch) -> None:
    # A family holding the monogenic and the conventional NIPT of a pregnancy, each from a package
    # of its own: both folders changed, each is listed and named by its analysis.
    mnipt = {**_SOURCE_CHANGED, "analysis_type": "monogenic_nipt", "folder": "MNIPT_RUN"}
    cnipt = {**_SOURCE_GONE, "analysis_type": "conventional_nipt", "folder": "CNIPT_RUN"}
    _patch_common(monkeypatch, drifted_count=0)
    _patch_source_change(monkeypatch, [cnipt, mnipt])
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))

    detail = excinfo.value.detail
    assert detail["package_source_changes"] == [cnipt, mnipt]
    message = detail["message"]
    assert "this family's conventional NIPT data was imported from (CNIPT_RUN) is gone" in message
    assert "this family's monogenic NIPT data was imported from (MNIPT_RUN) has changed" in message


def test_a_package_folder_gone_after_its_import_says_the_source_files_are_not_available(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _patch_source_change(monkeypatch, _SOURCE_GONE)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))

    message = excinfo.value.detail["message"]
    assert "is gone, or cannot be read, since its import" in message
    assert "(the read files IGV shows, the signal tracks and the QC report) are no longer available" in message


def test_a_changed_package_folder_acknowledged_without_a_reason_is_422(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _patch_source_change(monkeypatch, _SOURCE_CHANGED)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            _through_the_dialogs(
                _Session(),
                family_id="FAM1",
                user=_user(),
                acknowledge_package_source_change=True,
                package_source_change_acknowledgement_reason="  ",
            )
        )
    assert excinfo.value.status_code == 422
    assert "reason" in str(excinfo.value.detail)


def test_an_acknowledged_package_folder_change_is_frozen_and_audited(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _patch_source_change(monkeypatch, _SOURCE_CHANGED)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_package_source_change=True,
            package_source_change_acknowledgement_reason=f"  {_SOURCE_ACK_REASON}  ",
        )
    )

    snapshot = out["snapshot"]
    assert snapshot["package_source_changes"] == [_SOURCE_CHANGED]
    assert snapshot["acknowledged_package_source_change"] is True
    assert snapshot["package_source_change_acknowledgement_reason"] == _SOURCE_ACK_REASON
    assert out["content_hash"] == rss.canonical_hash(snapshot)
    after = captured["after"]
    assert after["package_source_changes"] == [_SOURCE_CHANGED]
    assert after["acknowledged_package_source_change"] is True
    assert after["package_source_change_acknowledgement_reason"] == _SOURCE_ACK_REASON
    assert after["package_source_change_concerns_fingerprint"] == rss.concerns_fingerprint(
        "package_source_change", {"package_source_changes": [_without_when(_SOURCE_CHANGED)]}
    )
    assert ", changed package folder acknowledged" in captured["summary"]


def test_a_package_folder_as_imported_needs_no_acknowledgement(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _sign_out(_Session(), family_id="FAM1", user=_user(), acknowledge_package_source_change=True)
    )
    assert out["snapshot"]["package_source_changes"] == []
    assert out["snapshot"]["acknowledged_package_source_change"] is False
    assert out["snapshot"]["package_source_change_acknowledgement_reason"] is None
    assert captured["after"]["package_source_change_concerns_fingerprint"] is None
    assert "changed package folder" not in captured["summary"]


def test_the_package_folder_change_is_bound_into_the_content_hash_and_compared(monkeypatch) -> None:
    def _body(change):
        _patch_common(monkeypatch, drifted_count=0)
        _patch_source_change(monkeypatch, change)
        return json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))

    assert rss.canonical_hash(_body(None)) == rss.canonical_hash(_body(None))
    assert rss.canonical_hash(_body(None)) != rss.canonical_hash(_body(_SOURCE_CHANGED))
    assert rss.canonical_hash(_body(_SOURCE_CHANGED)) != rss.canonical_hash(_body(_SOURCE_GONE))
    # The sign-out check compares it as a section of its own.
    assert "package_source_changes" in check.REPORT_CONTENT_SECTIONS


_SOURCE_ARCHIVED = {
    **_SOURCE_GONE,
    "found_at_sign_out": False,
    "archived": {
        "archived_at": "2026-11-11T11:00:00+00:00",
        "archived_by": "superuser",
        "reason": "The run folder was archived to tape after the report.",
    },
}


def test_an_archived_package_folder_does_not_gate_and_is_frozen_without_an_acknowledgement(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _patch_source_change(monkeypatch, _SOURCE_ARCHIVED)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))

    snapshot = out["snapshot"]
    # The signed record says the source files were archived, who confirmed it, when and why.
    assert snapshot["package_source_changes"] == [_SOURCE_ARCHIVED]
    assert snapshot["acknowledged_package_source_change"] is False
    assert snapshot["package_source_change_acknowledgement_reason"] is None
    assert captured["after"]["package_source_changes"] == [_SOURCE_ARCHIVED]
    assert captured["after"]["package_source_change_concerns_fingerprint"] is None
    assert ", package source files archived" in captured["summary"]
    assert "changed package folder acknowledged" not in captured["summary"]


_SOURCE_REFUSED = {
    **_SOURCE_CHANGED,
    "detected_at": None,
    "found_at_sign_out": True,
    "refused": {
        "delivery_id": "00000000-0000-4000-8000-0000000000d2",
        "refused_at": "2026-12-24T10:00:00+00:00",
        "refused_by": "superuser",
        "reason": "The CRAM was copied again from the same run.",
    },
}


def test_a_refused_folder_state_does_not_gate_and_is_frozen_with_its_refusal(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _patch_source_change(monkeypatch, _SOURCE_REFUSED)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))

    snapshot = out["snapshot"]
    # The signed record says what changed, and who refused the delivery, when and why.
    assert snapshot["package_source_changes"] == [_SOURCE_REFUSED]
    assert snapshot["acknowledged_package_source_change"] is False
    assert snapshot["package_source_change_acknowledgement_reason"] is None
    assert captured["after"]["package_source_changes"] == [_SOURCE_REFUSED]
    assert captured["after"]["package_source_change_concerns_fingerprint"] is None
    assert ", changed package folder refused as a delivery" in captured["summary"]
    assert "archived" not in captured["summary"] and "changed package folder acknowledged" not in captured["summary"]


def test_a_refused_folder_state_lets_no_other_changed_folder_through(monkeypatch) -> None:
    other = {**_SOURCE_CHANGED, "analysis_type": "conventional_nipt", "folder": "FAM1-NIPT"}
    _patch_common(monkeypatch, drifted_count=0)
    _patch_source_change(monkeypatch, [_SOURCE_REFUSED, other])
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))

    detail = excinfo.value.detail
    assert detail["gate"] == "package_source_change"
    assert detail["package_source_changes"] == [other]


def test_a_change_only_the_sign_outs_own_check_found_gates_it_and_says_so(monkeypatch) -> None:
    found = {**_SOURCE_CHANGED, "detected_at": None, "found_at_sign_out": True, "archived": None}
    _patch_common(monkeypatch, drifted_count=0)
    _patch_source_change(monkeypatch, found)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))

    detail = excinfo.value.detail
    assert detail["gate"] == "package_source_change"
    assert "This sign-out's own check of the folder found it; the import watcher has not yet." in detail["message"]
    assert "Import the folder's new delivery with overwrite (an update skips" in detail["message"]


def test_a_newer_dosage_file_that_names_the_same_genes_is_no_change_of_a_conventional_nipt() -> None:
    def fingerprint(genes: dict[str, Any]) -> str | None:
        found = {"count": 2, "dosage_sensitive": ["GENE_A"], "dosage_unread": 0, **genes}
        return check.section_fingerprint("cnipt", {"samples": [{"findings": [{"genes": found}, {"genes": None}]}]})

    signed = fingerprint({"dosage_releases": [{"release": "2026-12-01", "checksum": "sha-1"}]})
    newer = [{"release": "2026-12-22", "checksum": "sha-2"}]
    assert fingerprint({"dosage_releases": newer}) == signed
    # What the finding is named by is compared whole.
    assert fingerprint({"dosage_releases": newer, "dosage_sensitive": []}) != signed
    assert fingerprint({"dosage_releases": newer, "dosage_unread": 1}) != signed


def test_a_newer_release_that_says_the_same_of_a_drifted_cnv_is_no_change() -> None:
    def fingerprint(release: str, established: int = 1) -> str | None:
        dosage = {
            "genes": [{"symbol": "GENE_A"}] * established,
            "knowledgebase": {"loaded_at": release},
            "dosage_releases": [{"release": release, "checksum": None}],
        }
        return check.section_fingerprint("structural_drift", {"drifted": [{"evidence_to": {"dosage": dosage}}]})

    signed = fingerprint("2026-12-01")
    assert fingerprint("2026-12-22") == signed
    assert fingerprint("2026-12-22", established=2) != signed


def test_a_change_of_the_familys_data_is_no_change_of_an_analysiss_marked_searches() -> None:
    def fingerprint(**changed: Any) -> str | None:
        mark = {"name": "De novo", "variants": 3, "variants_changed": False, "pedigree_changed": False, **changed}
        return check.section_fingerprint("marked_searches", {"searches": [mark]})

    # Another analysis's import moves the whole family's variants, and its members the pedigree.
    assert fingerprint(variants_changed=True, pedigree_changed=True) == fingerprint()
    assert fingerprint(variants=4) != fingerprint()
    assert check.section_fingerprint("marked_searches", {"searches": []}) != fingerprint()


def test_a_newer_clinvar_release_that_names_the_same_variants_is_no_change_of_the_check() -> None:
    """The reference-data section says that the release changed; the gene reference and the other
    families' variants are no part of the analysis either."""
    held = SNAPSHOT_BODY["known_pathogenic"]
    [variant, _reviewed] = held["variants"]

    def fingerprints(section: dict[str, Any], entry: dict[str, Any]) -> tuple[str | None, str | None]:
        finding = unreviewed_finding(kind="small_variant", key=entry["variant_id"], known_pathogenic=[entry])
        return (
            check.section_fingerprint("known_pathogenic", {**held, **section, "variants": [entry]}),
            check.section_fingerprint("unreviewed_findings", [finding]),
        )

    signed = fingerprints({}, variant)
    newer = {
        **variant,
        "clinvar": {"classification": "Likely_pathogenic", "stars": 3},
        "second_hit": None,
        "secondary_finding": None,
    }
    left_out = {"fewer_stars": 0, "outside_searches": 0, "recessive_carriers": 0}
    assert fingerprints(
        {"clinvar_release": "2026-12-21", "left_out": left_out, "secondary_finding_not_known": []}, newer
    ) == signed
    # Another variant, another call, a review since, or other genes read are.
    changed = ({"variant_id": "13-1-A-G"}, {"carriers": []}, {"reviewed": True})
    assert all(fingerprints({}, {**variant, **change})[0] != signed[0] for change in changed)
    assert fingerprints({"every_gene": None}, variant)[0] != signed[0]


def test_the_sign_out_check_compares_a_folder_change_by_what_changed_not_who_found_it() -> None:
    found_at_sign_out = {**_SOURCE_CHANGED, "detected_at": None, "found_at_sign_out": True}
    found_by_the_watcher = {**_SOURCE_CHANGED, "found_at_sign_out": False}
    other = {**found_by_the_watcher, "fingerprint": "c" * 64}

    def same(signed, current):
        return check.section_fingerprint("package_source_changes", signed) == check.section_fingerprint(
            "package_source_changes", current
        )

    assert same([found_at_sign_out], [found_by_the_watcher])
    assert not same([found_by_the_watcher], [other])
    assert not same([found_by_the_watcher], [])
    # A folder state refused after the sign-out: a record signed now would say so.
    assert not same([found_by_the_watcher], [_SOURCE_REFUSED])
    # Every other section is compared whole.
    assert check.section_fingerprint("import_incomplete", {"detected_at": "t"}) != check.section_fingerprint(
        "import_incomplete", {"detected_at": "u"}
    )


def test_the_sign_out_reads_the_watchers_finding_and_checks_the_folder_itself(monkeypatch) -> None:
    calls: list[str] = []
    watcher_found = {**_SOURCE_CHANGED, "found_at_sign_out": False, "archived": None}
    own_found = {**_SOURCE_CHANGED, "fingerprint": "c" * 64, "detected_at": None, "found_at_sign_out": True, "archived": None}

    def _state(watcher, own):
        async def _watcher(session, family_uuid):
            calls.append(f"watcher {family_uuid}")
            return watcher

        async def _own(session, family_uuid):
            calls.append(f"own {family_uuid}")
            return own

        monkeypatch.setattr(signout_import_state, "family_package_source_changes", _watcher)
        monkeypatch.setattr(signout_import_state, "check_family_package_folders", _own)
        return json_of(asyncio.run(_REAL_PACKAGE_SOURCE_STATE(None, "u1")))

    def one(watcher, own):
        found = _state([watcher] if watcher else [], [own] if own else [])
        assert len(found) <= 1
        return found[0] if found else None

    # As imported, and the watcher found nothing: nothing to warn of.
    assert one(None, None) is None
    assert calls == ["watcher u1", "own u1"]
    # The watcher's finding, which the folder still shows.
    assert one(watcher_found, {**watcher_found, "detected_at": None, "found_at_sign_out": True}) == watcher_found
    # A change the watcher has not seen yet, and a folder gone or unreadable now: each warns.
    assert one(None, own_found) == own_found
    assert one(watcher_found, own_found) == own_found
    gone_now = {**_SOURCE_GONE, "detected_at": None, "found_at_sign_out": True, "archived": None}
    assert one(None, gone_now) == gone_now
    # An archived folder the check finds still gone stays archived.
    assert one(_SOURCE_ARCHIVED, gone_now) == _SOURCE_ARCHIVED
    # Per analysis: each folder's own check is read with the watcher's finding of that folder.
    other_folder = {**own_found, "analysis_type": "conventional_nipt"}
    assert _state([watcher_found], [other_folder]) == [other_folder, watcher_found]


class _ScalarSession:
    """Answers the one-value lookup of the family's import_incomplete flag."""

    def __init__(self, value) -> None:
        self.value = value
        self.executed: list = []

    async def execute(self, statement, params=None):
        self.executed.append((str(statement), params))
        value = self.value
        return types.SimpleNamespace(scalar_one_or_none=lambda: value)


def test_the_import_flag_is_read_from_the_family_metadata() -> None:
    session = _ScalarSession(dict(_INCOMPLETE_FLAG))
    assert json_of(asyncio.run(signout_import_state.import_incomplete_state(session, "u1", WHOLE_FAMILY))) == _INCOMPLETE
    sql, params = session.executed[0]
    assert "import_incomplete" in sql and "families" in sql
    assert params == {"family_uuid": "u1"}  # bound, never interpolated


def test_the_import_flag_reader_is_deterministic_and_reads_only_the_written_shape() -> None:
    def read(value):
        return json_of(asyncio.run(signout_import_state.import_incomplete_state(_ScalarSession(value), "u1", WHOLE_FAMILY)))

    # No flag: a complete import.
    assert read(None) is None
    # Dataset lists are frozen sorted and de-duplicated, so the hash is stable.
    messy = {**_INCOMPLETE_FLAG, "failed_datasets": ["sv", "snv", "sv"]}
    assert read(messy)["failed_datasets"] == ["snv", "sv"]
    # Each failed dataset's job: the one the flag names for it (None: it failed outside one),
    # never the flag's own job, which may be another failure's.
    kept = {
        **_INCOMPLETE_FLAG,
        "failed_jobs": {"sv": "job-earlier", "snv": None},
        "failed_scopes": {
            "snv": [_failure({"source": "clair3", "samples": None}, None)],
            "sv": [_failure({"source": None, "samples": None}, "job-earlier")],
        },
    }
    assert read(kept)["failed_jobs"] == {"snv": None, "sv": "job-earlier"}
    # Set, but not in the shape the import writes: the read raises, so the sign-out fails and
    # its gate stays closed. Never read as a complete import, nor as one that names nothing.
    # jsonb is decoded by the driver's codec, so JSON text is no flag either.
    for value in (
        True,
        False,
        {},
        ["snv"],
        "not json",
        json.dumps(_INCOMPLETE_FLAG),
        _INCOMPLETE,  # without each failure's scope
        {**_INCOMPLETE_FLAG, "job_id": 7},
        {**_INCOMPLETE_FLAG, "failed_jobs": {"sv": "job-earlier", "snv": 7}},
        # Without the analyses its failures are of, naming others than its failures', or with a
        # failure that records no analysis, when or what its import did import.
        {key: value for key, value in _INCOMPLETE_FLAG.items() if key != "failed_analysis_types"},
        {**_INCOMPLETE_FLAG, "failed_analysis_types": {"snv": ["long_read_wgs"], "sv": ["unspecified"]}},
        *(
            {
                **_INCOMPLETE_FLAG,
                "failed_scopes": {
                    **_INCOMPLETE_FLAG["failed_scopes"],
                    "sv": [{key: value for key, value in _failure({"source": None, "samples": None}, None).items() if key != left_out}],
                },
            }
            for left_out in ("analysis_type", "at", "imported_datasets")
        ),
        {**_INCOMPLETE_FLAG, "failed_scopes": {**_INCOMPLETE_FLAG["failed_scopes"], "sv": [_failure({"source": None, "samples": None}, None, "")]}},
    ):
        with pytest.raises(ImportMarkShapeError):
            read(value)


def test_a_flag_of_failures_outside_any_import_job_still_gates(monkeypatch) -> None:
    # Single-file uploads that failed run in no import job: the flag reads and
    # gates the same, with no job to point to.
    state = json_of(asyncio.run(signout_import_state.import_incomplete_state(_ScalarSession(dict(_UPLOADS_INCOMPLETE_FLAG)), "u1", WHOLE_FAMILY)))
    assert state == _UPLOADS_INCOMPLETE
    assert "import job" not in _gate_message(state)

    _patch_common(monkeypatch, drifted_count=0, import_incomplete=state)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["gate"] == "import_incomplete"

    _patch_common(monkeypatch, drifted_count=0, import_incomplete=state)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_import_incomplete=True,
            import_incomplete_acknowledgement_reason=_IMPORT_ACK_REASON,
        )
    )
    assert out["snapshot"]["import_incomplete"]["job_id"] is None
    assert out["import_incomplete_job_id"] is None


# ---------------------------------------------------------------------------
# An import that stopped part-way: its process ended (a restart, a crash, out of memory),
# so none of its fail-clean ran and no import_incomplete flag was set. It left its entry in
# families.metadata.import_unfinished, which gates sign-out the same way.
# ---------------------------------------------------------------------------

# As sign-out reads and freezes it (import_unfinished_state): an import stopped inside
# haplotypes.
_STOPPED_JOB_ID = "7a1d2c3b-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
_UNFINISHED = {
    _STOPPED_JOB_ID: {
        "job_id": _STOPPED_JOB_ID,
        "at": "2026-10-02T09:12:00+00:00",
        # The import's package named no analysis.
        "analysis_type": "unspecified",
        "datasets": ["apcad", "haplotypes", "qdnaseq"],
        "finished_datasets": ["apcad", "qdnaseq"],
    }
}
# As the sign-out freezes each entry (frozen_unfinished_entries).
_UNFINISHED_FROZEN = {key: unfinished_import(**entry) for key, entry in _UNFINISHED.items()}
# As family_package_flags.ImportMark records it: with each dataset's scope too, which
# is not frozen.
_UNFINISHED_ENTRIES = {
    _STOPPED_JOB_ID: {
        **_UNFINISHED[_STOPPED_JOB_ID],
        "scopes": {
            "apcad": {"source": None, "samples": None},
            "haplotypes": {"source": None, "samples": None},
            "qdnaseq": {"source": None, "samples": ["EMB1"]},
        },
    }
}


def test_an_import_that_stopped_part_way_blocks_sign_out(monkeypatch) -> None:
    # Its unfinished entry gates the sign-out: the family does not sign out as complete.
    _patch_common(monkeypatch, drifted_count=0, import_unfinished=_UNFINISHED)
    captured = _capture_audit(monkeypatch)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user()))

    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    assert detail["gate"] == "import_incomplete"
    assert detail["import_incomplete"] is None
    assert detail["import_unfinished"] == _UNFINISHED_FROZEN
    message = detail["message"]
    assert "stopped before it finished" in message
    assert "haplotypes may be partly written or missing (apcad, qdnaseq had finished)" in message
    assert f"Import job {_STOPPED_JOB_ID} records how far it got" in message
    # An update would skip the half-written dataset: the way out is an overwrite.
    assert "with overwrite" in message
    assert _inserts(session) == [] and captured == {}


def test_an_acknowledged_stopped_import_is_frozen_and_audited(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0, import_unfinished=_UNFINISHED)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_import_incomplete=True,
            import_incomplete_acknowledgement_reason=_IMPORT_ACK_REASON,
        )
    )

    snapshot = out["snapshot"]
    assert snapshot["import_unfinished"] == _UNFINISHED_FROZEN
    assert snapshot["import_incomplete"] is None
    assert snapshot["acknowledged_import_incomplete"] is True
    assert snapshot["import_incomplete_acknowledgement_reason"] == _IMPORT_ACK_REASON
    assert out["content_hash"] == rss.canonical_hash(snapshot)
    assert out["import_incomplete_acknowledged"] is True
    assert captured["after"]["import_unfinished"] == _UNFINISHED_FROZEN
    assert captured["after"]["acknowledged_import_incomplete"] is True
    assert ", incomplete import acknowledged" in captured["summary"]


def test_a_complete_family_freezes_no_unfinished_import(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
    assert out["snapshot"]["import_unfinished"] == {}
    assert out["snapshot"]["acknowledged_import_incomplete"] is False
    assert captured["after"]["import_unfinished"] == {}


def test_a_failed_and_a_stopped_import_are_one_gate_with_one_acknowledgement(monkeypatch) -> None:
    _patch_common(
        monkeypatch, drifted_count=0, import_incomplete=_INCOMPLETE, import_unfinished=_UNFINISHED
    )
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
    detail: Any = excinfo.value.detail
    assert detail["gate"] == "import_incomplete"
    # The message names both: what failed, and what the stopped import had not finished.
    assert "failed for snv, sv" in detail["message"]
    assert "haplotypes may be partly written or missing" in detail["message"]
    assert f"import job {_IMPORT_JOB_ID}" in detail["message"]

    _patch_common(
        monkeypatch, drifted_count=0, import_incomplete=_INCOMPLETE, import_unfinished=_UNFINISHED
    )
    out = asyncio.run(
        _sign_out(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_import_incomplete=True,
            import_incomplete_acknowledgement_reason=_IMPORT_ACK_REASON,
            # One fingerprint over both: what failed and what did not finish.
            import_incomplete_concerns_fingerprint=detail["concerns_fingerprint"],
        )
    )
    assert out["snapshot"]["import_incomplete"] == _INCOMPLETE
    assert out["snapshot"]["import_unfinished"] == _UNFINISHED_FROZEN


def test_the_unfinished_imports_are_bound_into_the_content_hash(monkeypatch) -> None:
    def _body_hash(unfinished) -> str:
        _patch_common(monkeypatch, drifted_count=0, import_unfinished=unfinished)
        body = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
        assert body["import_unfinished"] == {key: unfinished_import(**entry) for key, entry in (unfinished or {}).items()}
        return rss.canonical_hash(body)

    assert _body_hash(None) == _body_hash({})
    assert _body_hash(None) != _body_hash(_UNFINISHED)
    finished_all = {
        _STOPPED_JOB_ID: {**_UNFINISHED[_STOPPED_JOB_ID], "finished_datasets": ["apcad", "haplotypes", "qdnaseq"]}
    }
    assert _body_hash(_UNFINISHED) != _body_hash(finished_all)


def test_the_unfinished_import_reader_is_deterministic_and_reads_only_the_written_shape() -> None:
    def read(value):
        return json_of(asyncio.run(signout_import_state.import_unfinished_state(_ScalarSession(value), "u1", WHOLE_FAMILY)))

    session = _ScalarSession(copy.deepcopy(_UNFINISHED_ENTRIES))
    assert json_of(asyncio.run(signout_import_state.import_unfinished_state(session, "u1", WHOLE_FAMILY))) == _UNFINISHED_FROZEN
    sql, params = session.executed[0]
    assert "import_unfinished" in sql and "families" in sql
    assert params == {"family_uuid": "u1"}  # bound, never interpolated

    # None recorded: nothing unfinished.
    assert read(None) == {}
    # Lists are frozen sorted and de-duplicated, so the hash is stable.
    entry = _UNFINISHED_ENTRIES[_STOPPED_JOB_ID]
    messy = {"k": {**entry, "datasets": ["qdnaseq", "apcad", "haplotypes", "apcad"]}}
    assert read(messy)["k"]["datasets"] == ["apcad", "haplotypes", "qdnaseq"]
    # Set, but not in the shape an import writes: the read raises, so the sign-out fails and
    # its gate stays closed. Never read as an entry that names nothing.
    for value in (
        False,
        "not json",
        json.dumps(_UNFINISHED_ENTRIES),
        ["a list"],
        {"k": "not an entry"},
        _UNFINISHED,  # without each dataset's scope
        {"k": {**entry, "job_id": 7}},
        {"k": {**entry, "datasets": "apcad"}},
        {"k": {**entry, "scopes": {"apcad": "garbage"}}},
        # Without the analysis it is of, or with one that is no key of a package record.
        {"k": {key: value for key, value in entry.items() if key != "analysis_type"}},
        {"k": {**entry, "analysis_type": ""}},
        {"k": {**entry, "analysis_type": 7}},
    ):
        with pytest.raises(ImportMarkShapeError):
            read(value)


def test_the_gate_message_names_each_failed_datasets_job() -> None:
    # A later failure keeps an earlier one's failed dataset: each error is in its own job.
    state = {**_INCOMPLETE, "failed_jobs": {"snv": _IMPORT_JOB_ID, "sv": "job-earlier"}}
    message = _gate_message(state)
    assert (
        f"Each dataset's error is recorded in its import job: snv in import job {_IMPORT_JOB_ID}; "
        "sv in import job job-earlier." in message
    )
    # One job for all: the sentence it always had.
    assert f"Each dataset's error is recorded in import job {_IMPORT_JOB_ID}." in _gate_message(
        _INCOMPLETE
    )


def test_a_failure_no_import_job_records_is_never_named_under_another_failures_job() -> None:
    # An upload of sv failed (no job), then an import failed for snv: the
    # flag's job is the import's, and its failed_jobs lists sv with none: sv is not named
    # under the import's job, whose record holds no error of it.
    flag = {
        **_INCOMPLETE_FLAG,
        "failed_jobs": {"snv": _IMPORT_JOB_ID, "sv": None},
        "failed_analysis_types": {"snv": ["unspecified"], "sv": [None]},
        "failed_scopes": {
            **_INCOMPLETE_FLAG["failed_scopes"],
            "sv": [_failure({"source": None, "samples": None}, None, None)],
        },
    }
    state = json_of(asyncio.run(signout_import_state.import_incomplete_state(_ScalarSession(flag), "u1", WHOLE_FAMILY)))
    assert state["failed_jobs"] == {"snv": _IMPORT_JOB_ID, "sv": None}
    message = _gate_message(state)
    assert (
        "No import job records the error of sv, which failed in a single-file upload or in an "
        f"import run outside a job. Each other dataset's error is recorded in import job {_IMPORT_JOB_ID}."
    ) in message
    assert "Each dataset's error" not in message
    # With two jobs besides it, each is named.
    state["failed_datasets"] = ["coverage", "snv", "sv"]
    state["failed_jobs"] = {"coverage": "job-earlier", "snv": _IMPORT_JOB_ID, "sv": None}
    assert (
        "Each other dataset's error is recorded in its import job: coverage in import job "
        f"job-earlier; snv in import job {_IMPORT_JOB_ID}."
    ) in _gate_message(state)
    # A flag that names no job for any dataset (each failed outside one) says nothing of jobs.
    uploads = json_of(asyncio.run(signout_import_state.import_incomplete_state(_ScalarSession(dict(_UPLOADS_INCOMPLETE_FLAG)), "u1", WHOLE_FAMILY)))
    assert "import job" not in _gate_message(uploads)


def test_a_restore_that_did_not_finish_is_frozen_and_named_as_one() -> None:
    # A failed overwrite whose restore did not finish leaves its entry listing the
    # whole family's datasets. It is frozen as a restore, so the 409, its dialog and the
    # signed record do not call it an import that "stopped before it finished".
    restore = {
        "job_id": "job-r",
        "at": "2026-10-13T09:00:00+00:00",
        "analysis_type": "long_read_wgs",
        "datasets": ["coverage", "snv"],
        "finished_datasets": [],
        "whole_family": [
            {"dataset": "coverage", "scope": {"source": None, "samples": ["S1"]}},
            {"dataset": "snv", "scope": {"source": "clair3", "samples": None}},
        ],
    }
    upload_mark = {
        "job_id": None,
        "at": "2026-10-14T09:00:00+00:00",
        "analysis_type": None,
        "datasets": ["sv_sniffles"],
        "finished_datasets": [],
        "whole_family": [{"dataset": "sv_sniffles", "scope": {"source": None, "samples": ["S1"]}}],
    }
    stored = {"job-r": restore, "upload-1": upload_mark, _STOPPED_JOB_ID: _UNFINISHED_ENTRIES[_STOPPED_JOB_ID]}
    state = json_of(asyncio.run(signout_import_state.import_unfinished_state(_ScalarSession(stored), "u1", WHOLE_FAMILY)))

    assert state["job-r"] == {
        "job_id": "job-r",
        "at": "2026-10-13T09:00:00+00:00",
        "analysis_type": "long_read_wgs",
        "datasets": ["coverage", "snv"],
        "finished_datasets": [],
        "whole_family": True,
    }
    # An upload's mark lists its items the same way, but is no restore; a stopped import's
    # entry is frozen unchanged.
    assert state["upload-1"]["whole_family"] is False
    assert state[_STOPPED_JOB_ID] == unfinished_import(**_UNFINISHED[_STOPPED_JOB_ID])

    message = _gate_message(None, {"job-r": state["job-r"]})
    assert message == (
        "This family's data is incomplete: an import of this family's long-read WGS data "
        "(2026-10-13T09:00:00+00:00) failed, and "
        "putting this family's data back did not finish, so coverage, snv may be partly written "
        "or missing, whichever import or upload wrote them. Import job job-r records its "
        "failure. Import this family again in full, with overwrite: every dataset named here, "
        "not only those that failed, and upload again with overwrite what a single-file upload "
        "brought (an update keeps the data already there), or acknowledge with a reason to sign "
        "out anyway."
    )
    assert "stopped before it finished" not in message


_AT = "2026-10-02T09:12:00+00:00"


def test_the_gate_message_of_a_stopped_import_that_recorded_nothing() -> None:
    stopped = unfinished_import(job_id=None, at=_AT, analysis_type=None, datasets=[], finished_datasets=[])
    message = _gate_message(None, {"run-1": stopped})
    assert message.startswith(f"This family's data is incomplete: an import ({_AT}) stopped before it finished.")
    assert "import job" not in message.lower()
    # Only a failed import: the message it always had.
    failed_only = _gate_message(_INCOMPLETE)
    assert failed_only == _gate_message(_INCOMPLETE, {})
    assert "overwrite" not in failed_only


def test_the_gate_message_of_what_recorded_no_dataset_still_says_the_data_may_be_incomplete() -> None:
    # A flag that names no failed dataset (_flag_payload with no failure: an import that
    # failed after marking the family and before its first dataset, having set out to import
    # none): it gates, and says that what it left out was not recorded.
    no_dataset = {
        "at": "2026-10-02T09:12:00+00:00",
        "failed_datasets": [],
        "imported_datasets": [],
        "job_id": None,
        "failed_jobs": {},
        "failed_analysis_types": {},
        "failed_scopes": {},
    }
    state = json_of(asyncio.run(signout_import_state.import_incomplete_state(_ScalarSession(no_dataset), "u1", WHOLE_FAMILY)))
    assert _gate_message(state) == (
        "This family's data is incomplete: a package import (2026-10-02T09:12:00+00:00) did not "
        "complete, and which datasets it left out was not recorded. The report may lack data from "
        "what failed. Re-run the import to complete it, or acknowledge with a reason to sign out "
        "anyway."
    )
    # A deletion of the family's data that did not finish and names no dataset, and a restore
    # that did not finish with every dataset done, are each named for what they were.
    deletion = unfinished_import(job_id=None, at=_AT, analysis_type=None, datasets=[], finished_datasets=[])
    assert _gate_message(None, {"deletion-1": deletion}).startswith(
        f"This family's data is incomplete: a deletion of this family's data ({_AT}) did not finish. Upload"
    )
    restore = unfinished_import(
        job_id=None, at=_AT, analysis_type=None, datasets=["snv"], finished_datasets=["snv"], whole_family=True
    )
    assert _gate_message(None, {"job-r": restore}).startswith(
        f"This family's data is incomplete: an import ({_AT}) failed, and putting this family's data back did "
        "not finish. Import this family again in full, with overwrite"
    )


def test_signout_check_flags_an_import_that_stopped_after_signout(monkeypatch) -> None:
    # Signed complete; an import of the family has since stopped part-way. The page no
    # longer shows the data that was signed.
    _patch_check(monkeypatch, reviews=[_REVIEW])
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    _patch_check(monkeypatch, reviews=[_REVIEW])
    monkeypatch.setattr(
        rss, "import_unfinished_state", lambda _session, _uuid, _scope: asyncio.sleep(0, result=dict(_UNFINISHED_FROZEN))
    )
    out = asyncio.run(
        check.compare_report_with_latest_signout(
            _CheckSession(_signed_row(signed)), family_id="FAM1", user=_user()
        )
    )
    assert out["matches"] is False
    assert out["changed_sections"] == ["import_unfinished"]


# A stored sign-out row, its content hash and row hash pinned: verification hashes the record
# as stored and never rebuilds it, whatever it holds. Synthetic, and shorter than a record a
# sign-out writes (it holds none of the analysis sections).
_SIGNED_AT = "2026-09-29T17:43:01.402810+00:00"
# A signed version as stored: the complete record (``_signed_record_fixture``), signed by this
# signer at that time, with nothing acknowledged and its import complete, as the extracted
# columns of its row say (``_signed_row``).
_SIGNED_SNAPSHOT = {
    **complete_snapshot(),
    "family_id": "FAM1",
    "generated_at": _SIGNED_AT,
    "signed_out_by": "lab-signer",
    "software": {"git_sha": "0123abc", "version": "1.4.0"},
    "version": 1,
    "import_incomplete": None,
    "acknowledged_drift": False,
    "drift_acknowledgement_reason": None,
    "acknowledged_qc": False,
    "qc_acknowledgement_reason": None,
    "acknowledged_import_incomplete": False,
    "import_incomplete_acknowledgement_reason": None,
    "acknowledged_package_source_change": False,
    "package_source_change_acknowledgement_reason": None,
    "acknowledged_unreviewed_findings": False,
    "unreviewed_findings_acknowledgement_reason": None,
    "indications_confirmed": False,
}
_SIGNED_CONTENT_HASH = rss.canonical_hash(_SIGNED_SNAPSHOT)
_SIGNED_ROW_HASH = rss.chain_row_hash(
    None,
    rss._signout_chain_payload(
        {
            "version": 1,
            "content_hash": _SIGNED_CONTENT_HASH,
            "signed_out_at": datetime.fromisoformat(_SIGNED_AT),
            "signed_out_by": "lab-signer",
            "family_identifier": "FAM1",
        }
    ),
)


class _RowsSession:
    """Answers the sign-out detail and chain reads with fixed rows."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    async def execute(self, *args, **kwargs):
        rows = self.rows
        return types.SimpleNamespace(
            mappings=lambda: types.SimpleNamespace(
                first=lambda: rows[0] if rows else None, all=lambda: list(rows)
            )
        )


def _stored_row() -> dict:
    return {
        "version": 1,
        "id": "1",
        "signed_out_by": "lab-signer",
        "signed_out_at": datetime.fromisoformat(_SIGNED_AT),
        "content_hash": _SIGNED_CONTENT_HASH,
        "family_identifier": "FAM1",
        # Read back from JSONB the way it was written.
        "snapshot": json.loads(json.dumps(_SIGNED_SNAPSHOT)),
        "row_hash": _SIGNED_ROW_HASH,
        "prev_hash": None,
        # What Postgres extracts from a snapshot that lacks the keys: NULL.
        "software_version": "1.4.0",
        "git_sha": "0123abc",
        "qc_status": "pass",
        "qc_acknowledged": False,
        "qc_acknowledgement_reason": None,
        "drift_acknowledged": False,
        "drift_acknowledgement_reason": None,
        "import_incomplete_failed_datasets": None,
        "import_incomplete_job_id": None,
        "import_incomplete_acknowledged": None,
        "import_incomplete_acknowledgement_reason": None,
    }


def _detail_of(monkeypatch, row: dict) -> dict:
    _patch_common(monkeypatch, drifted_count=0)
    return asyncio.run(
        rss.get_report_signout(_RowsSession([row]), family_id="FAM1", version=1, user=_user())
    )


def test_a_signed_version_names_what_its_record_could_not_capture(monkeypatch) -> None:
    snapshot = {
        **_SIGNED_SNAPSHOT,
        "modules": [
            module(),
            module(key="monarch", label="Monarch", version="unavailable", detail="lookup failed"),
        ],
        "sequencing_qc": {"analyses": {}, "unavailable": "QC thresholds could not be resolved"},
    }
    row = {**_stored_row(), "snapshot": snapshot, "content_hash": rss.canonical_hash(snapshot)}

    detail = _detail_of(monkeypatch, row)

    assert detail["verified"] is True
    gaps = [_QC_GAP, {"section": "modules", "item": "Monarch", "reason": "lookup failed"}]
    assert detail["not_captured"] == gaps
    # The endpoint's response model carries them.
    assert ReportSignoutDetail.model_validate(detail).model_dump()["not_captured"] == gaps


def test_a_complete_signed_version_names_nothing_missing(monkeypatch) -> None:
    assert _detail_of(monkeypatch, _stored_row())["not_captured"] == []


def test_a_signed_version_whose_record_was_changed_is_served_unverified(monkeypatch, caplog) -> None:
    # The stored snapshot no longer hashes to its content hash (edited out of band): the
    # record is still served, for an auditor to inspect, but flagged unverified and logged.
    row = {**_stored_row(), "snapshot": {**_SIGNED_SNAPSHOT, "reported_variants": []}}

    with caplog.at_level("ERROR", logger=rss.logger.name):
        detail = _detail_of(monkeypatch, row)

    assert detail["verified"] is False
    assert detail["snapshot"].reported_variants == []
    assert detail["content_hash"] == _SIGNED_CONTENT_HASH
    [record] = [r for r in caplog.records if "content hash mismatch" in r.getMessage()]
    assert record.signout_version == 1 and record.stored_content_hash == _SIGNED_CONTENT_HASH
    assert record.recomputed_content_hash == rss.canonical_hash(row["snapshot"])
    # The family by its UUID, never its ID.
    assert record.family_uuid == "u1" and not hasattr(record, "family_id")


def test_a_signed_version_altered_past_its_shape_is_refused(monkeypatch, caplog) -> None:
    # A key the record does not hold was written into the stored snapshot: the signed view
    # cannot render it, and the read says so with nothing of what the record holds.
    row = {**_stored_row(), "snapshot": {**_SIGNED_SNAPSHOT, "note": "ALTERED"}}

    with caplog.at_level("ERROR", logger=sq.logger.name), pytest.raises(HTTPException) as excinfo:
        _detail_of(monkeypatch, row)

    assert excinfo.value.status_code == 500
    assert excinfo.value.detail == sq._UNREADABLE_RECORD
    assert "ALTERED" not in excinfo.value.detail
    # The hash mismatch is logged, as for any altered record.
    assert any("content hash mismatch" in r.getMessage() for r in caplog.records)


def test_a_signed_version_the_family_does_not_have_is_404(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.get_report_signout(_RowsSession([]), family_id="FAM1", version=7, user=_user()))
    assert (excinfo.value.status_code, excinfo.value.detail) == (404, "Sign-out version not found")


def test_serialize_signout_exposes_the_frozen_import_acknowledgement() -> None:
    row = {
        "version": 2,
        "signed_out_by": "x",
        "signed_out_at": None,
        "content_hash": "h",
        "import_incomplete_failed_datasets": ["snv", "sv"],
        "import_incomplete_job_id": _IMPORT_JOB_ID,
        "import_incomplete_acknowledged": True,
        "import_incomplete_acknowledgement_reason": _IMPORT_ACK_REASON,
    }
    serialized = sq._serialize_signout(row)
    assert serialized["import_incomplete_failed_datasets"] == ["snv", "sv"]
    assert serialized["import_incomplete_job_id"] == _IMPORT_JOB_ID
    assert serialized["import_incomplete_acknowledged"] is True
    assert serialized["import_incomplete_acknowledgement_reason"] == _IMPORT_ACK_REASON


def _patch_import_state(monkeypatch, flag) -> None:
    async def _import_state(session, family_uuid, scope):
        return flag

    monkeypatch.setattr(rss, "import_incomplete_state", _import_state)


def test_signout_check_flags_an_import_completed_after_signout(monkeypatch) -> None:
    # Signed while the import was incomplete (acknowledged); the family has since been
    # re-imported in full. The page no longer shows the data that was signed.
    _patch_check(monkeypatch, reviews=[_REVIEW])
    _patch_import_state(monkeypatch, _INCOMPLETE)
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    _patch_import_state(monkeypatch, None)
    out = asyncio.run(
        check.compare_report_with_latest_signout(
            _CheckSession(_signed_row(signed)), family_id="FAM1", user=_user()
        )
    )
    assert out["matches"] is False
    assert out["changed_sections"] == ["import_incomplete"]


def test_the_sign_out_endpoint_passes_the_import_acknowledgement_on(monkeypatch) -> None:
    from backend.app.routers import families_reports
    from backend.app.schemas import ReportSignoutRequest

    captured: dict = {}

    async def _sign_out(session, **kwargs):
        captured.update(kwargs)
        return {
            "version": 1,
            "signed_out_by": "lab-signer",
            "signed_out_at": datetime.fromisoformat(_SIGNED_AT),
            "content_hash": "h" * 64,
        }

    monkeypatch.setattr(families_reports, "sign_out_report", _sign_out)
    payload = ReportSignoutRequest(
        acknowledge_import_incomplete=True,
        import_incomplete_acknowledgement_reason=_IMPORT_ACK_REASON,
    )
    asyncio.run(
        families_reports.sign_out_family_report_endpoint(
            "FAM1", payload=payload, project_id=None, session=object(), user=_user()
        )
    )
    assert captured["acknowledge_import_incomplete"] is True
    assert captured["import_incomplete_acknowledgement_reason"] == _IMPORT_ACK_REASON
    # A bare request acknowledges nothing.
    asyncio.run(
        families_reports.sign_out_family_report_endpoint(
            "FAM1", payload=None, project_id=None, session=object(), user=_user()
        )
    )
    assert captured["acknowledge_import_incomplete"] is False
    assert captured["import_incomplete_acknowledgement_reason"] is None


# ---------------------------------------------------------------------------
# Findings whose review is not finished (REQ-TRACE-016, TF-06 H1)
# ---------------------------------------------------------------------------
#
# Each gates the sign-out, acknowledged like the other gates with a reason and the fingerprint of
# what its dialog listed. Which findings are listed is unfinished_reviews' (test_unfinished_reviews.py);
# here the gate reads the record's list of them.

_UNREVIEWED = [
    {
        "kind": "repeat",
        "key": "FXS_FMR1",
        "gene": "FMR1",
        "reasons": ["no_review"],
        "status": "premutation",
        "samples": [{"sample": "MOTHER", "status": "premutation", "near_boundary": False}],
        "known_pathogenic": [],
        "conclusion": None,
    },
    {
        "kind": "paraphase",
        "key": "smn1",
        "gene": "SMN1",
        "reasons": ["no_review"],
        "status": None,
        "samples": [{"sample": "PROBAND", "status": "carrier", "near_boundary": False}],
        "known_pathogenic": [],
        "conclusion": None,
    },
    {
        "kind": "small_variant",
        "key": "1-100-A-G",
        "gene": None,
        "reasons": ["to_review"],
        "status": None,
        "samples": [],
        "known_pathogenic": [],
        "conclusion": None,
    },
]
_UNREVIEWED_REASON = "Both calls are outside the referral question; reviewed with the lab director."


def _patch_unreviewed(monkeypatch, findings: list[dict]) -> None:
    _patch_common(monkeypatch, drifted_count=0)

    listed = [unreviewed_finding(**finding) for finding in copy.deepcopy(findings)]
    monkeypatch.setattr(rss, "unfinished_reviews", lambda reviews, sections: built(list[SnapshotUnreviewedFinding], listed))


def _unreviewed_refusal(monkeypatch, findings: list[dict], **acknowledgement) -> tuple[int, Any]:
    _patch_unreviewed(monkeypatch, findings)
    audited = _capture_audit(monkeypatch)
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user(), **acknowledgement))
    assert not _wrote_a_signout(session) and audited == {}, "nothing may be written for a refused sign-out"
    return excinfo.value.status_code, excinfo.value.detail


def test_a_finding_whose_review_is_not_finished_blocks_sign_out(monkeypatch) -> None:
    status, detail = _unreviewed_refusal(monkeypatch, _UNREVIEWED)

    assert status == 409
    assert detail["gate"] == "unreviewed_findings"
    assert detail["message"] == (
        "The review of 3 finding(s) is not finished: 2 without a review, 1 still tagged Review. "
        "Finish them, or acknowledge with a reason to sign out anyway."
    )
    assert detail["unreviewed_findings"] == _UNREVIEWED
    assert detail["concerns_changed"] is False
    assert detail["concerns_fingerprint"] == rss.concerns_fingerprint(
        "unreviewed_findings", {"unreviewed_findings": _UNREVIEWED}
    )


def test_findings_without_a_review_are_acknowledged_only_with_a_reason_and_what_was_shown(monkeypatch) -> None:
    shown = rss.concerns_fingerprint("unreviewed_findings", {"unreviewed_findings": _UNREVIEWED})
    acknowledged = {"acknowledge_unreviewed_findings": True, "unreviewed_findings_concerns_fingerprint": shown}

    status, detail = _unreviewed_refusal(
        monkeypatch, _UNREVIEWED, **acknowledged, unreviewed_findings_acknowledgement_reason="  "
    )
    assert (status, detail) == (422, "A reason is required to acknowledge findings whose review is not finished.")

    # Without the fingerprint of what the dialog showed, it covers nothing.
    status, detail = _unreviewed_refusal(
        monkeypatch,
        _UNREVIEWED,
        acknowledge_unreviewed_findings=True,
        unreviewed_findings_acknowledgement_reason=_UNREVIEWED_REASON,
    )
    assert status == 422 and "unreviewed_findings_concerns_fingerprint" in detail

    # A finding that arose after the dialog listed them: refused with the findings as they are now.
    arose = [*_UNREVIEWED, {**_UNREVIEWED[0], "key": "HTT", "gene": "HTT", "status": "pathogenic"}]
    status, detail = _unreviewed_refusal(
        monkeypatch, arose, **acknowledged, unreviewed_findings_acknowledgement_reason=_UNREVIEWED_REASON
    )
    assert (status, detail["gate"], detail["concerns_changed"]) == (409, "unreviewed_findings", True)
    assert detail["unreviewed_findings"] == arose and detail["concerns_fingerprint"] != shown


def test_acknowledged_findings_without_a_review_are_frozen_and_audited(monkeypatch) -> None:
    _patch_unreviewed(monkeypatch, _UNREVIEWED)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_unreviewed_findings=True,
            unreviewed_findings_acknowledgement_reason=f"  {_UNREVIEWED_REASON}  ",
        )
    )

    snapshot = out["snapshot"]
    # The findings and the attested reason are inside the hashed record.
    assert snapshot["unreviewed_findings"] == _UNREVIEWED
    assert snapshot["acknowledged_unreviewed_findings"] is True
    assert snapshot["unreviewed_findings_acknowledgement_reason"] == _UNREVIEWED_REASON
    assert out["content_hash"] == rss.canonical_hash(snapshot)
    assert (out["unreviewed_findings_acknowledged"], out["unreviewed_findings_acknowledgement_reason"]) == (
        True,
        _UNREVIEWED_REASON,
    )
    after = captured["after"]
    assert after["unreviewed_findings"] == _UNREVIEWED
    assert after["acknowledged_unreviewed_findings"] is True
    assert after["unreviewed_findings_acknowledgement_reason"] == _UNREVIEWED_REASON
    assert after["unreviewed_findings_concerns_fingerprint"] == rss.concerns_fingerprint(
        "unreviewed_findings", {"unreviewed_findings": _UNREVIEWED}
    )
    assert ", unfinished reviews acknowledged" in captured["summary"]


def test_a_possible_uniparental_disomy_is_on_the_trail_by_its_kind_alone(monkeypatch) -> None:
    """A sensitive finding: the trail says that one was acknowledged, the record alone which
    chromosome of which child (TF-14)."""
    upd = {
        "kind": "uniparental_disomy",
        "key": "15:1-101991189",
        "gene": None,
        "reasons": ["to_confirm"],
        "status": None,
        "samples": [{"sample": "PROBAND", "status": None, "near_boundary": False}],
        "known_pathogenic": [],
        "conclusion": None,
    }
    _patch_unreviewed(monkeypatch, [*_UNREVIEWED, upd])
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_unreviewed_findings=True,
            unreviewed_findings_acknowledgement_reason=_UNREVIEWED_REASON,
        )
    )

    assert out["snapshot"]["unreviewed_findings"][-1] == upd
    assert captured["after"]["unreviewed_findings"] == [
        *_UNREVIEWED, {"kind": "uniparental_disomy", "reasons": ["to_confirm"]}
    ]
    assert "15:1-101991189" not in str(captured)


def test_without_findings_to_review_an_acknowledgement_records_nothing(monkeypatch) -> None:
    _patch_unreviewed(monkeypatch, [])
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _sign_out(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_unreviewed_findings=True,
            unreviewed_findings_acknowledgement_reason=_UNREVIEWED_REASON,
        )
    )
    assert (out["snapshot"]["acknowledged_unreviewed_findings"], out["unreviewed_findings_acknowledged"]) == (
        False,
        False,
    )
    assert out["snapshot"]["unreviewed_findings_acknowledgement_reason"] is None
    assert captured["after"]["unreviewed_findings_concerns_fingerprint"] is None
    assert "findings without a review" not in captured["summary"]


# ---------------------------------------------------------------------------
# The HPO release in the signed record
# ---------------------------------------------------------------------------

_CLINVAR = {"clinvar": "2026-05"}
_ASSEMBLY = {"assembly": {"version": "GRCh38", "detail": "p14"}}
_HPO = {"hpo": {"version": "hp/releases/2026-06-06", "detail": "2026-06-06"}}


def _patch_manifest(monkeypatch, platform: dict) -> None:
    """The live manifest: the family's pipeline versions over the given reference layer."""

    async def _manifest(session, context, *, analysis):
        return {"assembly": "GRCh38", "modules": ams._module_list(_CLINVAR, platform)}

    monkeypatch.setattr(rss, "analysis_annotation_manifest", _manifest)


def test_signout_check_flags_an_hpo_ontology_loaded_after_sign_out(monkeypatch) -> None:
    # Signed without an HPO module, none was loaded then: an ontology loaded since is a change.
    _patch_check(monkeypatch, reviews=[_REVIEW])
    _patch_manifest(monkeypatch, _ASSEMBLY)
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    _patch_manifest(monkeypatch, {**_ASSEMBLY, **_HPO})
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["matches"] is False
    assert out["changed_sections"] == ["modules"]
    assert out["not_captured"] == []


def test_signout_check_flags_a_new_hpo_release(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    _patch_manifest(monkeypatch, {**_ASSEMBLY, **_HPO})
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    assert {"key": "hpo", "version": "hp/releases/2026-06-06"}.items() <= next(
        m for m in signed["modules"] if m["key"] == "hpo"
    ).items()
    # Unchanged, it matches.
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["matches"] is True

    _patch_manifest(monkeypatch, {**_ASSEMBLY, "hpo": {"version": "hp/releases/2026-09-01", "detail": "2026-09-01"}})
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["matches"] is False
    assert out["changed_sections"] == ["modules"]


# ---------------------------------------------------------------------------
# The evidence of the reported structural variants and CNVs (TF-09a REQ-TRACE-014)
# ---------------------------------------------------------------------------

_SV_ID = "DEL-18-55000000-55400000"
_SV_CNV_ACMG = {
    "kind": "loss",
    "criteria": [{"code": "2A", "points": 1.0, "accepted": True}],
    "point_total": 1.0,
    "classification": "Pathogenic - class 5",
}
_SV_EVIDENCE = {
    "evidence": {
        "source": "needlr",
        "sv_type": "DEL",
        "chrom": "18",
        "start": 55000000,
        "end": 55400000,
        "sv_len": -400000,
        "remote_chrom": None,
        "remote_start": None,
        "gene_symbols": ["TCF4", "TXNL1"],
        "gene_count": 2,
        "gene_count_tier": "3A",
        "dosage": structural_drift_entry()["evidence_from"]["dosage"],
        "inheritance": "de_novo",
        "parents": [],
        "annotation_hash": "a" * 64,
    },
    "evidence_hash": "e" * 64,
    "versions": {"assembly": "GRCh38", "gencode": "45"},
    "captured_at": "2026-09-30T09:00:00+00:00",
}


def _reported_sv(evidence_snapshot=_SV_EVIDENCE, **overrides) -> dict:
    return {
        "variant_id": _SV_ID,
        "classification": "Pathogenic - class 5",
        "cnv_class": "cnv_class_5",
        "cnv_point_total": 1.0,
        "cnv_acmg": _SV_CNV_ACMG,
        "tags": ["report"],
        "note": None,
        "evidence_snapshot": evidence_snapshot,
        **overrides,
    }


def _sv_drift_entry(**overrides) -> dict:
    return {
        "variant_id": _SV_ID,
        "classification": "Pathogenic - class 5",
        "cnv_class": "cnv_class_5",
        "classified_by": "alice",
        "classified_at": "2026-09-30T09:00:00+00:00",
        "status": "drifted",
        "changed": ["gene_symbols"],
        "evidence_from": _SV_EVIDENCE["evidence"],
        "evidence_to": {**_SV_EVIDENCE["evidence"], "gene_symbols": ["TCF4"], "gene_count": 1},
        **overrides,
    }


def _patch_sv(monkeypatch, *, reported: list, structural_drifted: list, small_drifted: int = 0) -> None:
    """A family whose reported SVs and SV/CNV drift are given; nothing else drifted."""
    _patch_common(monkeypatch, drifted_count=small_drifted)

    async def _drift(session, context, *, small_reviews, structural_reviews):
        return {
            "checked": small_drifted,
            "drifted_count": small_drifted,
            "drifted": [drift_entry() for _ in range(small_drifted)],
            "structural": {
                "checked": len(reported),
                "drifted_count": len(structural_drifted),
                "drifted": list(structural_drifted),
            },
        }

    def _sv_reviews(_reviews):
        return built(list[SnapshotReportedStructuralVariant], [reported_structural_variant(**item) for item in reported])

    monkeypatch.setattr(rss, "classification_drift", _drift)
    monkeypatch.setattr(rss, "reported_structural_variants", _sv_reviews)


def test_a_reported_cnv_whose_evidence_changed_blocks_sign_out(monkeypatch) -> None:
    _patch_sv(monkeypatch, reported=[_reported_sv()], structural_drifted=[_sv_drift_entry()])
    session = _Session()
    with pytest.raises(HTTPException) as refused:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user()))
    assert refused.value.status_code == 409
    detail: Any = refused.value.detail
    assert detail["gate"] == "evidence_drift"
    assert "1 classification(s) (1 of them structural-variant or CNV classifications)" in detail["message"]
    # The refusal lists the classification it counts, as its dialog shows it.
    assert [entry["variant_id"] for entry in detail["structural_drifted"]] == [_SV_ID]
    assert _inserts(session) == [], "nothing may be written for a refused sign-out"

    # Acknowledged like any drift: with a reason.
    with pytest.raises(HTTPException) as no_reason:
        asyncio.run(
            rss.sign_out_report(
                _Session(), family_id="FAM1", user=_user(), acknowledge_drift=True, drift_acknowledgement_reason=" "
            )
        )
    assert (no_reason.value.status_code, no_reason.value.detail) == (
        422,
        "A reason is required to acknowledge evidence drift.",
    )


def test_an_acknowledged_sv_drift_is_frozen_and_audited(monkeypatch) -> None:
    _patch_sv(monkeypatch, reported=[_reported_sv()], structural_drifted=[_sv_drift_entry()])
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_drift=True,
            drift_acknowledgement_reason="TXNL1 dropped from the gene list; class 5 rests on TCF4.",
        )
    )
    snapshot = out["snapshot"]
    assert snapshot["structural_drift"] == {"checked": 1, "drifted_count": 1, "drifted": [_sv_drift_entry()]}
    assert snapshot["acknowledged_drift"] is True
    assert snapshot["drift_acknowledgement_reason"].startswith("TXNL1 dropped")
    # The small-variant drift section is unchanged in shape.
    assert snapshot["drift"] == {"checked": 0, "drifted_count": 0, "drifted": []}
    assert captured["after"]["drifted_count"] == 1
    assert captured["after"]["structural_drifted_count"] == 1
    assert "drift acknowledged" in captured["summary"]


def test_a_reported_sv_without_frozen_evidence_blocks_sign_out(monkeypatch) -> None:
    # A reported SV whose classification froze no evidence (no CNV scoring saved, or one
    # saved without it) cannot be shown unchanged, like an unsnapshotted small variant.
    _patch_sv(monkeypatch, reported=[_reported_sv(evidence_snapshot=None)], structural_drifted=[])
    with pytest.raises(HTTPException) as refused:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert refused.value.status_code == 409
    detail: Any = refused.value.detail
    assert detail["gate"] == "evidence_drift"
    assert "cannot be verified" in detail["message"]
    assert [entry["status"] for entry in detail["structural_drifted"]] == ["no_snapshot"]

    _patch_sv(monkeypatch, reported=[_reported_sv(evidence_snapshot=None)], structural_drifted=[])
    out = asyncio.run(
        _through_the_dialogs(
            _Session(), family_id="FAM1", user=_user(), acknowledge_drift=True, drift_acknowledgement_reason="Re-read."
        )
    )
    assert out["snapshot"]["structural_drift"]["drifted"] == [
        no_snapshot_structural_drift(
            _SV_ID,
            classification="Pathogenic - class 5",
            cnv_class="cnv_class_5",
            classified_by="analyst",
            classified_at="2026-11-20T10:00:00+00:00",
        )
    ]


def test_small_variant_and_sv_drift_are_one_gate_and_one_acknowledgement(monkeypatch) -> None:
    _patch_sv(monkeypatch, reported=[_reported_sv()], structural_drifted=[_sv_drift_entry()], small_drifted=2)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
    detail: Any = refused.value.detail
    assert "3 classification(s) (1 of them structural-variant or CNV classifications)" in detail["message"]
    # One fingerprint over the small variants' and the SVs' drift: one acknowledgement.
    _patch_sv(monkeypatch, reported=[_reported_sv()], structural_drifted=[_sv_drift_entry()], small_drifted=2)
    out = asyncio.run(
        _sign_out(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_drift=True,
            drift_acknowledgement_reason="Reviewed.",
            drift_concerns_fingerprint=detail["concerns_fingerprint"],
        )
    )
    assert out["drift_acknowledged"] is True
    assert (out["snapshot"]["drift"]["drifted_count"], out["snapshot"]["structural_drift"]["drifted_count"]) == (2, 1)


def test_unchanged_sv_evidence_needs_no_acknowledgement(monkeypatch) -> None:
    _patch_sv(monkeypatch, reported=[_reported_sv()], structural_drifted=[])
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
    assert out["snapshot"]["acknowledged_drift"] is False
    assert out["snapshot"]["structural_drift"] == {"checked": 1, "drifted_count": 0, "drifted": []}


def test_the_reported_sv_evidence_is_frozen_into_the_content_hash(monkeypatch) -> None:
    def _body(evidence):
        _patch_sv(monkeypatch, reported=[_reported_sv(evidence_snapshot=evidence)], structural_drifted=[])
        return json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))

    frozen = _body(_SV_EVIDENCE)
    assert frozen["reported_structural_variants"][0]["evidence_snapshot"] == _SV_EVIDENCE
    moved = _body({**_SV_EVIDENCE, "evidence_hash": "f" * 64})
    assert rss.canonical_hash(frozen) != rss.canonical_hash(moved)


def _as_now(monkeypatch, *, reported: list, structural_drifted: list) -> None:
    """The family as it would be signed now: one reported CNV, no small variant."""
    _patch_sv(monkeypatch, reported=reported, structural_drifted=structural_drifted)

    def _no_small_reviews(_reviews):
        return []

    async def _sequencing_qc(session, context, scope=None):
        return sequencing_qc()

    monkeypatch.setattr(rss, "reported_variants", _no_small_reviews)
    monkeypatch.setattr(rss, "_canonical_sequencing_qc", _sequencing_qc)


def test_signout_check_flags_sv_evidence_that_drifted_after_sign_out(monkeypatch) -> None:
    _as_now(monkeypatch, reported=[_reported_sv()], structural_drifted=[])
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    out = asyncio.run(check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user()))
    assert (out["matches"], out["not_captured"]) == (True, [])

    # A re-import changed the genes the CNV overlaps.
    _as_now(monkeypatch, reported=[_reported_sv()], structural_drifted=[_sv_drift_entry()])
    out = asyncio.run(check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user()))
    assert out["matches"] is False
    assert out["changed_sections"] == ["structural_drift"]


# ---------------------------------------------------------------------------
# The signed analysis record (owner decisions of 2026-10-14)
# ---------------------------------------------------------------------------
#
# A sign-out is the analytical sign-off: it freezes what the analysis looked at (the reported
# variants' descriptions, the gene panels its searches applied, the reference-data releases,
# the repeat expansions and the Paraphase results), says what it is, and carries a report
# code the EPD report quotes.

_PANEL = {
    "panel_id": "33333333-3333-3333-3333-333333333333",
    "name": "Epilepsy",
    "version": 2,
    "source": "panelapp",
    "gene_count": 120,
    "external_id": "402",
    "external_version": "3.1",
    "external_version_created": "2026-08-01",
    "confidence_levels": ["3"],
    "source_updated_at": "2026-09-01T08:00:00+00:00",
    "first_applied_at": "2026-10-10T09:00:00+00:00",
    "first_applied_by": "analyst",
    "first_search": "small_variants",
    "analysis": None,
}


def _with_sections(monkeypatch, **overrides) -> None:
    async def _sections(
        session,
        *,
        context,
        qc_report,
        reported_ids,
        structural_ids,
        pathogenic_small,
        pathogenic_structural,
        small_reviews,
        structural_reviews,
        carrier_screen,
        shared_nipt=None,
        scope=None,
        finding_kinds=None,
    ):
        return built(RecordSections, {**copy.deepcopy(_RECORD_SECTIONS), **copy.deepcopy(overrides)})

    monkeypatch.setattr(rss, "build_record_sections", _sections)


# --- One sign-out per analysis (the owner's decision of 2026-11-19) ------------------------


def _holds(monkeypatch, *analyses: str, package_imports: dict | None = None) -> None:
    """The family holds ``analyses``, imported from ``package_imports`` (none by default: every
    datum is then claimed by no analysis, and each sign-out holds it)."""

    async def _held(_session, family_uuid):
        assert family_uuid == "u1"
        return {"analyses": sorted(analyses), "package_imports": package_imports or {}}

    async def _finding_kinds(_session, _context, _scope):
        # The family holds no repeat call: both kinds are every analysis's.
        return FINDING_KINDS

    monkeypatch.setattr(rss, "_family_metadata", _held)
    monkeypatch.setattr(rss, "finding_kinds_held", _finding_kinds)


def test_a_sign_out_names_the_analysis_it_closes() -> None:
    # The family's only analysis, or the whole family when it holds none.
    assert rss.resolve_signout_analysis([], None) is None
    assert rss.resolve_signout_analysis(["conventional_nipt"], None) == "conventional_nipt"
    assert rss.resolve_signout_analysis(["conventional_nipt", "monogenic_nipt"], "monogenic_nipt") == "monogenic_nipt"
    # A family holding several must be told which; one it does not hold is refused.
    with pytest.raises(HTTPException) as several:
        rss.resolve_signout_analysis(["conventional_nipt", "monogenic_nipt"], None)
    assert several.value.status_code == 422
    assert "several analyses (conventional_nipt, monogenic_nipt)" in str(several.value.detail)
    with pytest.raises(HTTPException) as unknown:
        rss.resolve_signout_analysis(["conventional_nipt"], "short_read_wgs")
    assert unknown.value.status_code == 422
    # Named by what the family holds, not by the value asked.
    assert unknown.value.detail == "This family holds no such analysis to sign out; it holds conventional_nipt."


def test_the_record_of_a_family_holding_two_analyses_names_the_one_signed_out(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _holds(monkeypatch, "conventional_nipt", "monogenic_nipt")
    # A conventional NIPT's record holds its result (else its sign-out is gated).
    _with_sections(monkeypatch, cnipt=_cnipt_section())
    out = asyncio.run(
        rss.sign_out_report(_Session(), family_id="FAM1", user=_user(), analysis_type="conventional_nipt")
    )
    assert out["snapshot"]["analysis_type"] == "conventional_nipt"
    # Named in the record hashed and chained.
    assert out["content_hash"] == rss.canonical_hash(out["snapshot"])
    with pytest.raises(HTTPException) as unnamed:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert unnamed.value.status_code == 422


def test_a_family_of_one_analysis_signs_it_out_without_naming_it(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _holds(monkeypatch, "short_read_wgs")
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
    assert out["snapshot"]["analysis_type"] == "short_read_wgs"


def test_the_snapshot_freezes_what_the_analysis_looked_at_and_what_the_record_is(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _with_sections(monkeypatch, gene_panels={"applied": [_PANEL]})
    snapshot = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))

    for section in RECORD_SECTIONS:
        # Each is report content: the sign-out check compares it.
        assert section.key in check.REPORT_CONTENT_SECTIONS
        # The family here is no PGT family (it has no embryo) and no NIPT family, so it
        # holds every section, those of one application as null.
        assert section.key in snapshot, section.key
        assert (snapshot[section.key] is None) is (section.application is not None), section.key
    assert snapshot["gene_panels"] == {"applied": [_PANEL]}
    assert snapshot["record_statement"] == (
        "This record is the analytical sign-off in CoGA, which closes and freezes the analysis; "
        "the medical sign-off of the patient report happens in the EPD, which refers to this "
        "record by its report code."
    )
    assert snapshot["record_format"] == "coga-signed-record/1"
    # What the record is, not what it reports.
    assert not {"record_statement", "record_format"} & set(check.REPORT_CONTENT_SECTIONS)


@pytest.mark.parametrize(
    "change",
    [
        {"gene_panels": {"applied": [{**_PANEL, "version": 3}]}},
        {"variant_descriptions": {"small": [complete_body()["variant_descriptions"]["small"][0]], "structural": []}},
        {
            "repeat_expansions": {
                "catalogue": {"loci": 1, "sources": [], "digest": "1" * 64},
                "count_unit_margin": 5,
                "loci": [],
                "unanswered": None,
            }
        },
        {"paraphase": {"catalogue": {"regions": 1, "digest": "1" * 64}, "genes": [], "unanswered": None}},
        {"package_intake": {"deliveries": [complete_body()["package_intake"]["deliveries"][0]]}},
        {
            "reference_data": {
                "gene_reference": {"genes": [], "sources": [], "not_in_reference": []},
                "clinical_cnvs": complete_body()["reference_data"]["clinical_cnvs"],
                "clinvar_coga": None,
            }
        },
    ],
)
def test_each_new_section_is_bound_into_the_content_hash_and_compared(monkeypatch, change) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    _with_sections(monkeypatch, **change)
    current = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    assert rss.canonical_hash(current) != rss.canonical_hash(signed)

    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["matches"] is False
    assert out["changed_sections"] == list(change)


# --- A NIPT family's record: its NIPT results (signed_record_nipt) ---------------------

_MALE_DNA = PLASMA_PROFILE_VERDICTS["male_like_not_maternal_plasma"][1]
_DISCORDANT = (
    "The father's X alleles read female and the plasma's chrY coverage reads male: the two "
    "signals disagree; check the samples."
)
_NO_FF = "Not estimated, from 3 category-7 sites (an estimate needs at least 5)."


def _nipt_section(*, ff: str = "pass", fetal_sex: str = "pass", plasma: str = "pass", panel: bool = True) -> dict:
    """A NIPT family's ``nipt`` section, each check with the verdict given, and its diagnostic
    gene panel (``panel``: False for none)."""
    section = nipt_section(samples={"father": "FATHER1", "maternal_plasma": "CFDNA1", "fetuses": []})
    section["diagnostic_panel"] = (
        {**section["diagnostic_panel"], "panel_id": "0d1a2b3c-4d5e-4f60-8a7b-9c0d1e2f3a4b", "name": "NIPT diagnostic", "version": 3}
        if panel
        else None
    )
    # Which candidates nobody reviewed is another gate's (test_unfinished_reviews.py).
    section["diagnostic_candidates"]["de_novo"] = []
    section["fetal_fraction"].update(
        {
            "ff": 0.12 if ff != "fail" else 0.0,
            "ff_computed": 0.12 if ff != "fail" else None,
            "n_sites": 40 if ff != "fail" else 3,
            "status": ff,
            "message": _NO_FF if ff == "fail" else "12.0% (95% CI 10.9%–13.1%) from 40 category-7 sites.",
        }
    )
    section["checks"]["paternity"].update(
        {"status": "pass", "message": "Paternity supported (61 of 122 (50%) of his het alleles seen (half expected))."}
    )
    section["checks"]["fetal_sex"].update(
        {
            "call": {"pass": "female", "warn": "indeterminate", "fail": "discordant"}[fetal_sex],
            "status": fetal_sex,
            "message": _DISCORDANT if fetal_sex == "fail" else "Female, read from the father's X alleles.",
        }
    )
    section["checks"]["plasma_sample"].update(
        {
            "status": plasma,
            "message": _MALE_DNA if plasma == "fail" else "Female plasma with a male fetal chrY signal.",
            "profile": "male_like_not_maternal_plasma" if plasma == "fail" else "female_with_male_fetal_signal",
        }
    )
    # QA's bound, not a provisional one: the gate's own concern is tested apart.
    section["checks"]["expected_fetal_reads"]["provisional"] = False
    section.update({"variants": [], "not_classified": [], "recessive_genes": []})
    return section


_NIPT_REFUSED = [
    "NIPT fetal sex: the father's X alleles read female and the plasma's chrY coverage reads male: "
    "the two signals disagree; check the samples.",
    "Sample CFDNA1 (maternal plasma): male DNA (chrY at the autosomal level, chrX low): this sample "
    "cannot be maternal plasma.",
]


def test_a_failed_nipt_quality_check_gates_the_sign_out_like_a_failed_sample_qc(monkeypatch) -> None:
    # The Sample QC passes, but the NIPT page fails male DNA given as the maternal plasma and
    # fetal-sex signals that disagree (REQ-NIPT-015, TF-06 H4): a NIPT family is signed out
    # with its NIPT results, so those gate it too, under the Sample QC's acknowledgement.
    _patch_common(monkeypatch, drifted_count=0)
    _with_sections(monkeypatch, nipt=_nipt_section(fetal_sex="fail", plasma="fail"))
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user()))
    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    assert detail["gate"] == "sample_qc"
    assert detail["nipt_failed_checks"] == _NIPT_REFUSED
    assert detail["qc_summary"]["messages"] == _NIPT_REFUSED
    assert detail["unverifiable_checks"] == []
    assert detail["failed_checks"] == [] and detail["warning_checks"] == []
    assert detail["message"] == f"{_NIPT_CHECK_FAILED} {_RESOLVE_OR_ACKNOWLEDGE}"
    assert not _inserts(session)


def test_a_fetal_fraction_that_could_not_be_estimated_gates_the_sign_out(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _with_sections(monkeypatch, nipt=_nipt_section(ff="fail"))
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert (excinfo.value.status_code, excinfo.value.detail["gate"]) == (409, "sample_qc")
    assert excinfo.value.detail["nipt_failed_checks"] == [
        "NIPT fetal fraction: not estimated, from 3 category-7 sites (an estimate needs at least 5)."
    ]


def test_a_failed_nipt_check_is_named_beside_a_failed_sample_qc(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0, qc_status="fail")
    _with_sections(monkeypatch, nipt=_nipt_section(plasma="fail"))
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    detail = excinfo.value.detail
    assert detail["message"] == f"{_QC_FAILED} {_NIPT_CHECK_FAILED} {_RESOLVE_OR_ACKNOWLEDGE}"
    assert detail["nipt_failed_checks"] == [_NIPT_REFUSED[1]]


def test_a_nipt_refusal_lists_each_group_of_concerns_beside_the_failures(monkeypatch) -> None:
    # A NIPT family whose mother's sex check failed and whose maternal plasma is male DNA,
    # while its paternity and maternal lineage could not run (too few informative sites):
    # the refusal said only that the QC and a NIPT check failed, and its dialog never showed
    # the maternal lineage. The message names each kind of concern, and each concern is in
    # its own group, once.
    report = SampleIntegrityReport(
        overall_status="fail",
        application="nipt",
        sex_checks=[
            SexCheck(
                "MOTHER1", "female", "male", 0.01, 500, "fail",
                "Recorded female but genotypes indicate male (1.0% chrX het over 500 sites) — "
                "possible sample swap or mislabel.",
            ),
        ],
        paternity_check=evaluate_paternity(
            "FATHER1",
            hom_alt_transmitted=3,
            hom_alt_not_transmitted=0,
            het_transmitted=0,
            het_not_transmitted=0,
        ),
        fetal_sex_check=evaluate_fetal_sex("indeterminate", 0, 0, 0),
        category_qc_check=evaluate_nipt_category_qc({2: 3, 3: 1}),
    )
    _with_sections(monkeypatch, nipt=_nipt_section(plasma="fail"))
    detail = _qc_refusal(monkeypatch, report)

    assert detail["message"] == (
        f"{_QC_FAILED} {_COULD_NOT_RUN} {_NIPT_CHECK_FAILED} {_RESOLVE_OR_ACKNOWLEDGE}"
    )
    assert detail["failed_checks"] == [
        "Sample MOTHER1: recorded female but genotypes indicate male (1.0% chrX het over 500 "
        "sites) — possible sample swap or mislabel."
    ]
    assert detail["unverifiable_checks"] == [
        "Sample FATHER1 (father): too few paternal-informative sites (3 homozygous, 0 het) to "
        "assess paternity.",
        "NIPT maternal lineage could not be verified (4/20 maternal-informative sites) — "
        "possible wrong mother.",
    ]
    assert detail["nipt_failed_checks"] == [_NIPT_REFUSED[1]]
    assert detail["warning_checks"] == [
        "Fetal sex indeterminate — too few informative paternal-X sites (0 paternal-X "
        "transmitted, 0 absent of 0 sites).",
    ]

    # The acknowledged sign-out's audit event records the same groups, and the fingerprint of
    # what the dialog showed of them.
    captured = _capture_audit(monkeypatch)
    asyncio.run(
        _sign_out(
            _Session(), family_id="FAM1", user=_user(), acknowledge_qc=True,
            qc_acknowledgement_reason="Samples re-drawn and re-run; identities confirmed.",
            qc_concerns_fingerprint=detail["concerns_fingerprint"],
        )
    )
    after = captured["after"]
    assert after["qc_concerns_fingerprint"] == detail["concerns_fingerprint"]
    assert after["qc_failed"] == detail["failed_checks"]
    assert after["qc_unverifiable"] == detail["unverifiable_checks"]
    assert after["nipt_failed_checks"] == detail["nipt_failed_checks"]
    assert after["qc_warnings"] == detail["warning_checks"]


def test_an_acknowledged_nipt_check_is_frozen_and_audited(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _with_sections(monkeypatch, nipt=_nipt_section(fetal_sex="fail", plasma="fail"))
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            rss.sign_out_report(
                _Session(), family_id="FAM1", user=_user(), acknowledge_qc=True, qc_acknowledgement_reason=" "
            )
        )
    assert excinfo.value.status_code == 422
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_qc=True,
            qc_acknowledgement_reason="Plasma tube re-drawn and re-run; the samples are confirmed.",
        )
    )
    snapshot = out["snapshot"]
    assert snapshot["acknowledged_qc"] is True
    assert snapshot["qc_acknowledgement_reason"] == "Plasma tube re-drawn and re-run; the samples are confirmed."
    # The failed checks themselves are in the record's NIPT section, as they were.
    assert snapshot["nipt"]["checks"]["plasma_sample"]["status"] == "fail"
    assert captured["after"]["nipt_failed_checks"] == _NIPT_REFUSED
    assert ", QC override acknowledged" in captured["summary"]


@pytest.mark.parametrize(
    "section",
    [
        _nipt_section(),
        # A low-confidence estimate, no fetal sex, no sex profile: warnings, as on the page.
        {
            **_nipt_section(ff="warn", fetal_sex="warn"),
            "checks": {
                **_nipt_section(fetal_sex="warn")["checks"],
                "plasma_sample": {
                    **_nipt_section()["checks"]["plasma_sample"],
                    "status": "unknown",
                    "message": "No per-target coverage: no sex profile.",
                    "profile": None,
                },
            },
        },
    ],
)
def test_nipt_checks_that_did_not_fail_do_not_gate(monkeypatch, section) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _with_sections(monkeypatch, nipt=section)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
    assert out["snapshot"]["acknowledged_qc"] is False
    assert out["snapshot"]["nipt"] == section
    assert captured["after"]["nipt_failed_checks"] == []


def test_a_family_that_is_no_nipt_family_is_gated_and_audited_as_before(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
    assert out["snapshot"]["nipt"] is None
    assert captured["after"]["nipt_failed_checks"] == []


def test_a_nipt_familys_results_are_bound_into_the_content_hash_and_compared(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    _with_sections(monkeypatch, nipt=_nipt_section())
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert (out["matches"], out["changed_sections"]) == (True, [])

    # A re-import moved the fetal fraction.
    moved = _nipt_section()
    moved["fetal_fraction"] = {**moved["fetal_fraction"], "ff": 0.13, "ff_computed": 0.13}
    _with_sections(monkeypatch, nipt=moved)
    current = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    assert rss.canonical_hash(current) != rss.canonical_hash(signed)
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["matches"] is False
    assert out["changed_sections"] == ["nipt"]


def test_a_nipt_coverage_note_gone_since_sign_out_is_a_change(monkeypatch) -> None:
    # The notes of the NIPT coverage check over the coverage tracks are frozen with the section
    # and compared with it.
    notes = {
        "gene": None,
        "panel": None,
        "regions": [{"label": "GENE1", "chrom": "7", "start": 10, "end": 20}],
        "notes": ["CFDNA1: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as depth."],
    }
    _patch_check(monkeypatch, reviews=[_REVIEW])

    def _check(signed: dict) -> dict:
        return asyncio.run(
            check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
        )

    _with_sections(monkeypatch, nipt={**_nipt_section(), "coverage_notes": notes})
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    assert _check(signed)["matches"] is True
    _with_sections(monkeypatch, nipt={**_nipt_section(), "coverage_notes": {**notes, "notes": []}})
    out = _check(signed)
    assert (out["matches"], out["changed_sections"]) == (False, ["nipt"])


def test_the_check_of_a_family_that_is_no_nipt_family_names_no_nipt_section(monkeypatch) -> None:
    # Neither the record nor the family's data holds it: not compared.
    _patch_check(monkeypatch, reviews=[_REVIEW])
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert "nipt" in check.REPORT_CONTENT_SECTIONS
    assert (out["matches"], out["changed_sections"]) == (True, [])


@pytest.mark.parametrize(
    "why", ["The NIPT results could not be read.", "The NIPT trio could not be resolved."]
)
def test_nipt_results_that_could_not_be_read_gate_the_sign_out(monkeypatch, why) -> None:
    # Without its NIPT results the record verifies none of their checks: a fetal fraction not
    # estimated or a failed QC gate would otherwise sign out unseen.
    _patch_common(monkeypatch, drifted_count=0)
    _with_sections(monkeypatch, nipt={"unavailable": why})
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    detail = excinfo.value.detail
    assert excinfo.value.status_code == 409 and detail["gate"] == "sample_qc"
    assert detail["nipt_failed_checks"] == [
        f"NIPT results: {why[0].lower()}{why[1:-1]}. The record holds no NIPT result, so none of its quality checks "
        "is verified."
    ]


def test_nipt_results_not_captured_are_named_by_the_check_and_the_audit(monkeypatch) -> None:
    unavailable = {"unavailable": "The NIPT results could not be read."}
    _patch_common(monkeypatch, drifted_count=0)
    _with_sections(monkeypatch, nipt=unavailable)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_qc=True,
            qc_acknowledgement_reason="The NIPT results are read again after the database is restored.",
        )
    )
    gap = {"section": "nipt", "item": "NIPT results", "reason": "The NIPT results could not be read."}
    assert gap in out["not_captured"]
    assert gap in captured["after"]["not_captured"]


# A PGT family's embryo calls as signed_record_sections freezes them (pgt_analysis.py): only a
# family with an embryo holds the section.
_PGT_ANALYSIS = {
    "indications": [
        {
            "position": 1,
            "label": "GENE1",
            "region_of_interest": {"query": "GENE1", "label": "GENE1", "source": "gene", "chrom": "7", "start": 10, "end": 20},
            "window": {"chrom": "7", "start": 0, "end": 1_000_020},
            "inheritance_model": "AD",
            "clear_donor": None,
            "causal_variants": [],
            "causal_variants_outside": [],
            "carrier_tests_of": [],
            "members": [],
            "disease_haplotype_resolved": True,
            "disease_haplotypes": [
                {
                    "origin": "paternal",
                    "homolog": "1",
                    "kind": "dominant",
                    "read_from": [{"sample": "FATHER", "status": "affected", "homologs": ["0", "1"], "recombinations": []}],
                }
            ],
            "contradictions": [],
            "gated_members": [],
            "unused_relatives": [],
            "phase_corrections": [],
            "embryos": [
                {
                    "sample": "E1",
                    "sex": "female",
                    "call": "affected_or_at_risk",
                    "roi_not_covered": False,
                    "undecided_sides": [],
                    "sex_dependent": None,
                    "one_side": None,
                    "inherited": [{"origin": "paternal", "homolog": "1", "start": 0, "end": 30}],
                    "recombinations": [],
                    "qc": {
                        "informative_sites": 40,
                        "mendel_errors": 0,
                        "mendel_rate": 0.0,
                        "paternal_markers": 6,
                        "maternal_markers": 2,
                        "paternal_markers_left": 3,
                        "paternal_markers_right": 3,
                        "maternal_markers_left": 1,
                        "maternal_markers_right": 1,
                        "paternal_discordance": 0.0,
                        "maternal_discordance": 0.0,
                        "paternal_block_markers": 2,
                        "maternal_block_markers": 1,
                        "paternal_block_discordance": 0.0,
                        "maternal_block_discordance": 0.0,
                    },
                    "qc_verdict": None,
                    "mixed_homologs": [],
                    "markers_off_block": [],
                    "sides_without_markers": [],
                }
            ],
            "blocks_read": 4,
            "blocks_digest": "d" * 64,
            "markers_truncated": False,
        }
    ],
    "combined": [
        {
            "sample": "E1",
            "sex": "female",
            "call": "affected_or_at_risk",
            "indications": [1],
            "conclusion": {
                "results": [
                    {
                        "position": 1,
                        "label": "GENE1",
                        "call": "affected_or_at_risk",
                        "one_side": None,
                        "result": "affected_or_at_risk",
                    }
                ],
                "chromosomes": "not_requested",
                "note": None,
                "current": True,
                "updated_by": "analyst",
                "updated_at": "2026-11-18T10:00:00Z",
            },
        }
    ],
    "copy_number": {
        "longer_than": 10_000_000,
        "embryos": [{"sample": "E1", "callers": [], "changes": [], "shorter_calls": 0}],
    },
    "pipeline_reading": None,
    "inputs": {"haplotype_sources": [], "blocks_outdated": False},
    "rules": {
        "window_flank": 1_000_000,
        "recombination_flank": 250_000,
        "phase_switch_uncertainty": 2_000_000,
        "qc_thresholds": {
            "min_informative_sites": 20,
            "max_mendel_rate": 0.02,
            "min_markers_per_flank": 6,
            "max_marker_discordance": 0.1,
            "min_discordance_markers": 20,
        },
    },
}


def _no_sequencing_qc(monkeypatch) -> None:
    async def _sequencing_qc(session, context, scope=None):
        return sequencing_qc()

    monkeypatch.setattr(rss, "_canonical_sequencing_qc", _sequencing_qc)


def test_a_pgt_familys_sign_out_freezes_its_embryo_calls_into_the_hashed_record(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _no_sequencing_qc(monkeypatch)
    _with_sections(monkeypatch, pgt_analysis=_PGT_ANALYSIS)
    captured = _capture_audit(monkeypatch)
    session = _Session()
    # The signer first confirms the indications the refusal lists (signout_indications).
    with pytest.raises(HTTPException) as refused:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user()))
    assert refused.value.detail["gate"] == "pgt_indications_confirmation"
    assert not [args for args, _ in session.executed if "INSERT INTO report_signouts" in str(args[0])]
    confirmation = refused.value.detail["concerns_fingerprint"]
    out = asyncio.run(
        rss.sign_out_report(
            session, family_id="FAM1", user=_user(), indications_confirmation_fingerprint=confirmation
        )
    )

    [insert] = [args for args, _ in session.executed if "INSERT INTO report_signouts" in str(args[0])]
    stored = json.loads(insert[1]["snapshot"])
    assert stored["pgt_analysis"] == _PGT_ANALYSIS
    assert stored["indications_confirmed"] is True
    assert rss.canonical_hash(stored) == out["content_hash"]
    assert captured["after"]["not_captured"] == []
    assert captured["after"]["indications_confirmation_fingerprint"] == confirmation
    assert "PGT indications confirmed" in captured["summary"]


def test_a_family_without_the_pgt_embryo_calls_is_signed_out_with_no_confirmation(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _no_sequencing_qc(monkeypatch)
    _with_sections(monkeypatch)
    captured = _capture_audit(monkeypatch)
    session = _Session()
    asyncio.run(_sign_out(session, family_id="FAM1", user=_user()))

    [insert] = [args for args, _ in session.executed if "INSERT INTO report_signouts" in str(args[0])]
    assert json.loads(insert[1]["snapshot"])["indications_confirmed"] is False
    assert captured["after"]["indications_confirmation_fingerprint"] is None


def test_a_pgt_analysis_that_could_not_be_built_is_not_signed_out(monkeypatch) -> None:
    # Its embryo calls, and the indications they were made for, cannot be frozen or confirmed.
    _patch_common(monkeypatch, drifted_count=0)
    _no_sequencing_qc(monkeypatch)
    _with_sections(monkeypatch, pgt_analysis={"unavailable": "The PGT analysis's embryo results could not be read."})
    session = _Session()
    with pytest.raises(HTTPException) as refused:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user()))

    assert refused.value.status_code == 409
    assert refused.value.detail["gate"] == "pgt_indications_incomplete"
    assert "could not be built" in refused.value.detail["message"]
    assert not [args for args, _ in session.executed if "INSERT INTO report_signouts" in str(args[0])]


def test_a_pgt_family_with_an_unread_relative_is_not_signed_out_whatever_is_sent_along(monkeypatch) -> None:
    # Decided from the section the record would freeze, before any confirmation or acknowledgement.
    _patch_common(monkeypatch, drifted_count=1)
    _no_sequencing_qc(monkeypatch)
    _with_sections(monkeypatch, pgt_analysis=PGT_RELATIVES_UNREAD.model_dump())
    session = _Session()
    with pytest.raises(RelativesUnread) as refused:
        asyncio.run(
            rss.sign_out_report(
                session,
                family_id="FAM1",
                user=_user(),
                project_id="P1",
                acknowledge_drift=True,
                drift_acknowledgement_reason="reviewed",
                indications_confirmation_fingerprint="f" * 64,
            )
        )

    assert (refused.value.status_code, refused.value.family_id, refused.value.project_id) == (409, "FAM1", "P1")
    assert not [args for args, _ in session.executed if "INSERT INTO report_signouts" in str(args[0])]


def test_signout_check_compares_the_embryo_calls_a_pgt_familys_record_holds(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    _with_sections(monkeypatch, pgt_analysis=_PGT_ANALYSIS)
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["matches"] is True

    # After sign-out an embryo's call changes (a member's status edited, blocks re-imported).
    changed = copy.deepcopy(_PGT_ANALYSIS)
    changed["indications"][0]["embryos"][0]["call"] = "unaffected_non_carrier"
    changed["combined"][0]["call"] = "unaffected_non_carrier"
    _with_sections(monkeypatch, pgt_analysis=changed)
    current = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    assert rss.canonical_hash(current) != rss.canonical_hash(signed)
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["matches"] is False
    assert out["changed_sections"] == ["pgt_analysis"]
    assert out["changed_indications"] == [1]


@pytest.mark.parametrize("call_changed", [False, True])
def test_signout_check_names_a_gain_called_since_whether_or_not_an_embryo_call_changed(
    monkeypatch, call_changed: bool
) -> None:
    # An import again can bring a trisomy along with a changed call: naming the indication alone
    # would hide it.
    _patch_check(monkeypatch, reviews=[_REVIEW])
    _with_sections(monkeypatch, pgt_analysis=_PGT_ANALYSIS)
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))

    changed = copy.deepcopy(_PGT_ANALYSIS)
    changed["copy_number"]["embryos"][0]["shorter_calls"] = 1
    if call_changed:
        changed["indications"][0]["embryos"][0]["call"] = "carrier"
    _with_sections(monkeypatch, pgt_analysis=changed)
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["changed_sections"] == ["pgt_analysis"]
    assert (out["changed_indications"], out["changed_copy_number"]) == ([1] if call_changed else [], True)


def test_signout_check_names_a_conclusion_changed_since_and_not_one_whose_result_did(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    _with_sections(monkeypatch, pgt_analysis=_PGT_ANALYSIS)
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))

    def named(**change: Any) -> tuple[list[str], bool]:
        changed = copy.deepcopy(_PGT_ANALYSIS)
        changed["combined"][0]["conclusion"].update(change)
        _with_sections(monkeypatch, pgt_analysis=changed)
        out = asyncio.run(
            check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
        )
        return out["changed_sections"], out["changed_conclusions"]

    assert named() == ([], False)
    assert named(chromosomes="abnormal", note="Trisomy 21.") == (["pgt_analysis"], True)
    # CoGA reads the embryo otherwise: its results changed, not what was concluded.
    assert named(current=False) == (["pgt_analysis"], False)


def test_signout_check_names_the_indications_whose_embryo_calls_changed(monkeypatch) -> None:
    # Two indications signed; after sign-out only the second's call changes, and a third is added.
    _patch_check(monkeypatch, reviews=[_REVIEW])
    second = copy.deepcopy(_PGT_ANALYSIS["indications"][0])
    second.update(position=2, label="GENE2")
    two = copy.deepcopy(_PGT_ANALYSIS)
    two["indications"].append(second)
    _with_sections(monkeypatch, pgt_analysis=two)
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))

    changed = copy.deepcopy(two)
    changed["indications"][1]["embryos"][0]["call"] = "carrier"
    changed["indications"].append({**copy.deepcopy(second), "position": 3, "label": "GENE3"})
    _with_sections(monkeypatch, pgt_analysis=changed)
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["changed_sections"] == ["pgt_analysis"]
    assert (out["changed_indications"], out["changed_copy_number"]) == ([2, 3], False)


def test_signout_check_reads_embryo_calls_the_family_gained_since_sign_out_as_a_change(monkeypatch) -> None:
    # Signed while the family had no embryo, so the record holds no embryo calls; the family's
    # data gives them now (an embryo added since): the section only one side holds is a change.
    _patch_check(monkeypatch, reviews=[_REVIEW])
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    assert signed["pgt_analysis"] is None
    _with_sections(monkeypatch, pgt_analysis=_PGT_ANALYSIS)
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert (out["matches"], out["changed_sections"]) == (False, ["pgt_analysis"])
    assert out["changed_indications"] == [1]
    assert out["not_captured"] == []


def test_signout_check_does_not_name_the_pgt_section_for_a_family_without_embryos(monkeypatch) -> None:
    # Neither the record nor the family's data holds it: it is no section of this family.
    _patch_check(monkeypatch, reviews=[_REVIEW])
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert signed["pgt_analysis"] is None
    assert out["matches"] is True and out["changed_sections"] == []
    assert out["changed_indications"] == []


def test_signout_check_says_when_a_family_lost_the_embryo_calls_its_record_holds(monkeypatch) -> None:
    # The record holds them; the family's data no longer gives them (its embryos removed).
    _patch_check(monkeypatch, reviews=[_REVIEW])
    _with_sections(monkeypatch, pgt_analysis=_PGT_ANALYSIS)
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    _with_sections(monkeypatch)
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["matches"] is False and out["changed_sections"] == ["pgt_analysis"]


# The same analysis with each embryo's phasing-QC verdict and the thresholds it was made against
# (pgt_embryo_qc); _PGT_ANALYSIS above leaves them out.
def _with_qc_verdict(analysis: dict, **thresholds: float) -> dict:
    from backend.app.schemas import PgtEmbryoQcOut, PgtQcThresholdsOut
    from backend.app.services import pgt_embryo_qc

    limits = PgtQcThresholdsOut(**{**pgt_embryo_qc.QC_THRESHOLDS.model_dump(), **thresholds})
    out = copy.deepcopy(analysis)
    for embryo in out["indications"][0]["embryos"]:
        embryo["qc_verdict"] = pgt_embryo_qc.embryo_qc_verdict(
            PgtEmbryoQcOut(**embryo["qc"]), ("paternal",), limits
        ).model_dump(mode="json")
    out["rules"]["qc_thresholds"] = limits.model_dump(mode="json")
    return out


def test_signout_check_reads_a_changed_qc_verdict_or_threshold_as_a_change(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    signed_analysis = _with_qc_verdict(_PGT_ANALYSIS)
    _with_sections(monkeypatch, pgt_analysis=signed_analysis)
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["matches"] is True

    # The laboratory lowers the marker threshold after sign-out: the verdict the record froze
    # is no longer the one CoGA gives, and the check says so.
    relaxed = _with_qc_verdict(_PGT_ANALYSIS, min_markers_per_flank=3)
    assert (
        relaxed["indications"][0]["embryos"][0]["qc_verdict"]
        != signed_analysis["indications"][0]["embryos"][0]["qc_verdict"]
    )
    assert relaxed["rules"]["qc_thresholds"]["min_markers_per_flank"] == 3
    _with_sections(monkeypatch, pgt_analysis=relaxed)
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert (out["matches"], out["changed_sections"]) == (False, ["pgt_analysis"])


# --- A conventional NIPT family's record: its cNIPT results (signed_record_cnipt) ----------

_CNIPT_CONCERN = "A conventional NIPT has no result, or its result rests on provisional bounds."


def _cnipt_bound(key: str, label: str, *, provisional: bool) -> dict:
    return {"key": key, "label": label, "unit": "fraction", "warn_value": None, "error_value": 0.04, "provisional": provisional}


def _cnipt_section(*, status: str = "result", provisional: bool = False) -> dict:
    """A conventional NIPT family's ``cnipt`` section: one plasma, with the status given, its
    bounds QA's or provisional."""
    sample = {
        **cnipt_section()["samples"][0],
        "sample_id": "CFDNA1",
        "qc_file": "CFDNA1_qc.json",
        "status": status,
        "no_result_reasons": ["the fetal fraction (3.1%) is below 4.0%"] if status == "no_result" else [],
        "targets": [
            {
                "target": "21",
                "verdict": "no_result" if status == "no_result" else "low_risk",
                "reasons": [],
                "claimed": True,
                "assessment": None,
            }
        ],
        "findings": [],
        "bounds": [
            _cnipt_bound("cnipt.fetal_fraction", "cNIPT: fetal fraction", provisional=provisional),
            _cnipt_bound("cnipt.sca_confidence", "cNIPT: sex-chromosome call confidence", provisional=provisional),
        ],
        "inputs": {"qc_digest": "0" * 64, "segments": 1, "segments_digest": "1" * 64, "segment_files": []},
    }
    return cnipt_section(samples=[sample])


def test_a_cnipt_plasma_without_a_result_gates_the_sign_out_under_the_sample_qc(monkeypatch) -> None:
    # A conventional NIPT family is signed out with its cNIPT results: a plasma without a
    # result is signed out only when the signer acknowledges it, with a reason.
    _patch_common(monkeypatch, drifted_count=0)
    _with_sections(monkeypatch, cnipt=_cnipt_section(status="no_result"))
    session = _Session()
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(session, family_id="FAM1", user=_user()))
    assert excinfo.value.status_code == 409
    detail = excinfo.value.detail
    assert detail["gate"] == "sample_qc"
    concern = "Sample CFDNA1 (cNIPT maternal plasma): no result — the fetal fraction (3.1%) is below 4.0%."
    assert detail["cnipt_concerns"] == [concern]
    assert detail["qc_summary"]["messages"] == [concern]
    assert detail["nipt_failed_checks"] == [] and detail["failed_checks"] == []
    assert detail["message"] == f"{_CNIPT_CONCERN} {_RESOLVE_OR_ACKNOWLEDGE}"
    assert not _inserts(session)


def test_a_cnipt_result_on_provisional_bounds_is_acknowledged_frozen_and_audited(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    section = _cnipt_section(provisional=True)
    _with_sections(monkeypatch, cnipt=section)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    concern = (
        "Sample CFDNA1 (cNIPT maternal plasma): the result rests on provisional bounds, which QA "
        "has not set: fetal fraction; sex-chromosome call confidence."
    )
    assert excinfo.value.detail["cnipt_concerns"] == [concern]

    captured = _capture_audit(monkeypatch)
    out = asyncio.run(
        _through_the_dialogs(
            _Session(),
            family_id="FAM1",
            user=_user(),
            acknowledge_qc=True,
            qc_acknowledgement_reason="Development build: the bounds are being validated.",
        )
    )
    snapshot = out["snapshot"]
    assert snapshot["acknowledged_qc"] is True
    assert snapshot["cnipt"] == section
    assert captured["after"]["cnipt_concerns"] == [concern]
    assert ", QC override acknowledged" in captured["summary"]


def test_a_cnipt_result_on_qa_bounds_does_not_gate(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _with_sections(monkeypatch, cnipt=_cnipt_section())
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert out["snapshot"]["acknowledged_qc"] is False
    assert captured["after"]["cnipt_concerns"] == []


def test_a_cnipt_plasma_on_qa_bounds_signs_out_without_a_sample_qc_acknowledgement(monkeypatch) -> None:
    # The cNIPT Sample QC runs no check (owner decision of 2026-11-19: no genotypes, and the
    # fetal sex is known only from the analysis): its "skip" is no concern, so a result on
    # QA's bounds signs out without an acknowledgement.
    report = SampleIntegrityReport(overall_status="skip", application="cnipt")
    _patch_common(monkeypatch, drifted_count=0, qc_status="skip")
    _patch_qc_report(monkeypatch, report)
    _with_sections(monkeypatch, cnipt=_cnipt_section())
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(rss.sign_out_report(_Session(), family_id="FAM1", user=_user()))
    assert out["snapshot"]["acknowledged_qc"] is False
    assert out["snapshot"]["sample_qc"]["application"] == "cnipt"
    assert captured["after"]["qc_unverifiable"] == [] and captured["after"]["cnipt_concerns"] == []


def test_a_conventional_nipt_record_that_froze_no_result_gates_the_sign_out() -> None:
    # The sign-out of a conventional NIPT closes its result: a section that could not be read,
    # none, or one without a plasma is a concern; another analysis's record without one is not.
    unread = {"unavailable": "The conventional NIPT results could not be read."}

    def _concerns(analysis_type: str | None, cnipt: dict | None) -> list[str]:
        return sgm._cnipt_concerns(built(ReportSnapshotBody, quiet_body(analysis_type=analysis_type, cnipt=cnipt)))

    assert _concerns("conventional_nipt:ZW1", unread) == [
        "Conventional NIPT: the results could not be read: the record holds no result of a maternal plasma."
    ]
    assert _concerns("conventional_nipt:ZW1", None) == [
        "Conventional NIPT: the results were not read: the record holds no result of a maternal plasma."
    ]
    assert _concerns("conventional_nipt:ZW1", cnipt_section(samples=[])) == [
        "Conventional NIPT: no maternal plasma of the analysis holds a ccnv result."
    ]
    assert _concerns("monogenic_nipt:ZW1", unread) == []
    assert _concerns(None, None) == []


def test_a_family_without_ccnv_output_holds_no_cnipt_section(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
    assert out["snapshot"]["cnipt"] is None
    assert captured["after"]["cnipt_concerns"] == []


def test_a_cnipt_familys_results_are_bound_into_the_content_hash_and_compared(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    _with_sections(monkeypatch, cnipt=_cnipt_section())
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert (out["matches"], out["changed_sections"]) == (True, [])

    # QA set the bounds since: the result rests on other bounds.
    _with_sections(monkeypatch, cnipt=_cnipt_section(provisional=True))
    out = asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )
    assert out["matches"] is False
    assert "cnipt" in out["changed_sections"]


def test_a_pregnancy_is_bound_into_the_record_and_a_fact_changed_later_is_named(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    _with_sections(monkeypatch, pregnancy=PREGNANCY)
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    assert signed["pregnancy"] == PREGNANCY

    def compared() -> tuple[bool, list[str]]:
        out = asyncio.run(
            check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
        )
        return out["matches"], out["changed_sections"]

    assert compared() == (True, [])
    _with_sections(
        monkeypatch, pregnancy={**PREGNANCY, "facts": {"gestational_age": "11+2", "circumstances": ["vanishing_twin"]}}
    )
    assert compared() == (False, ["pregnancy"])


def test_a_pregnancy_outside_the_population_or_not_stated_holds_no_sign_out(monkeypatch) -> None:
    # Only shown (the owner's decision of 2026-12-23): no gate, no reason.
    for population in ("outside", "unknown"):
        _patch_common(monkeypatch, drifted_count=0)
        _with_sections(monkeypatch, pregnancy={**PREGNANCY, "population": population})
        captured = _capture_audit(monkeypatch)
        out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))
        assert out["snapshot"]["pregnancy"]["population"] == population
        assert captured["after"]["cnipt_concerns"] == []


# --- The repeat calls' near-boundary warnings and QA's counting-units records ---------------
#
# The record freezes them (signed_record_findings.repeat_expansion_calls): each allele carries
# its near-boundary warning and each locus QA's record of TRGT's counting units there
# (repeat_count_units). The sections are built in test_signed_record_repeat_count_units.py; here
# the check reads them.

_NO_RECORD = {"count_offset": 0, "reason": None, "updated_by": None, "updated_at": None}
_RECORDED = {
    "count_offset": 0,
    "reason": "No constant correction fits FMR1",
    "updated_by": "qa-lead",
    "updated_at": "2026-10-20T09:30:00+00:00",
}
_CORRECTED = {**_RECORDED, "count_offset": 2, "reason": "Offset from report 13", "updated_at": "2026-10-21T08:00:00+00:00"}
_WARNING_53 = {"repeat_count": 53, "margin": 3, "boundaries": [{"repeat_count": 55, "status": "premutation"}]}


def _repeat_section(count_units: dict, *, count: int = 53, warning: dict | None = None) -> dict:
    """``repeat_expansions`` with a woman's FMR1 call of 30 and ``count`` (53: grey zone, near the
    premutation at 55), at a locus with QA's record ``count_units``."""
    return {
        "catalogue": {"loci": 1, "sources": ["STRchive"], "digest": "1" * 64},
        "count_unit_margin": 3,
        "unanswered": None,
        "loci": [
            {
                "locus_id": "FXS_FMR1",
                "gene": "FMR1",
                "disease": "Fragile X syndrome",
                "inheritance": "XLD",
                "chrom": "chrX",
                "start": 147912049,
                "end": 147912111,
                "motif": "CGG",
                "thresholds": {
                    "intermediate_min": 45,
                    "premutation_min": 55,
                    "pathogenic_min": 201,
                    "benign_min": 5,
                    "benign_max": 44,
                    "pathogenic_max": 2000,
                },
                "status": "intermediate",
                "count_units": count_units,
                "calls": [
                    {
                        "sample": "S1",
                        "genotype": "1/2",
                        "status": "intermediate",
                        "inheritance_reading": None,
                        "parental_fit": None,
                        "note": None,
                        "alleles": [
                            {"repeat_count": 30, "trgt_repeat_count": 30, "bp_length": 90, "length_range": None, "support_reads": 20, "purity": None, "methylation": None, "interruption_label": None, "status": "normal", "count_unit_warning": None, "parents": None},
                            {"repeat_count": count, "trgt_repeat_count": count, "bp_length": count * 3, "length_range": None, "support_reads": 18, "purity": None, "methylation": None, "interruption_label": None, "status": "intermediate", "count_unit_warning": warning, "parents": None},
                        ],
                    }
                ],
            }
        ],
    }


def _check_against(monkeypatch, signed_section: dict, current_section: dict) -> dict:
    _with_sections(monkeypatch, repeat_expansions=signed_section)
    signed = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    _with_sections(monkeypatch, repeat_expansions=current_section)
    return asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )


def test_signout_check_reads_a_correction_since_sign_out_as_a_change(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    signed_section = _repeat_section(_NO_RECORD, warning=_WARNING_53)
    out = _check_against(monkeypatch, signed_section, signed_section)
    assert (out["matches"], out["changed_sections"]) == (True, [])

    # QA records a correction of +2 at FMR1 after sign-out: the 53 is classified as 55 now.
    corrected_warning = {"repeat_count": 55, "margin": 3, "boundaries": [{"repeat_count": 54, "status": "intermediate"}]}
    out = _check_against(monkeypatch, signed_section, _repeat_section(_CORRECTED, count=55, warning=corrected_warning))
    assert (out["matches"], out["changed_sections"]) == (False, ["repeat_expansions"])


def test_signout_check_reads_a_record_made_since_sign_out_as_a_change(monkeypatch) -> None:
    # The same counts and warnings, but QA's record beside them is new: the signed record held
    # none, so the report says the repeat expansions changed since.
    _patch_check(monkeypatch, reviews=[_REVIEW])
    out = _check_against(
        monkeypatch, _repeat_section(_NO_RECORD, warning=_WARNING_53), _repeat_section(_RECORDED, warning=_WARNING_53)
    )
    assert (out["matches"], out["changed_sections"]) == (False, ["repeat_expansions"])


def test_signout_check_compares_a_repeat_section_not_captured_at_sign_out_whole(monkeypatch) -> None:
    _patch_check(monkeypatch, reviews=[_REVIEW])
    unavailable = {"unavailable": "The repeat-expansion calls could not be read."}
    out = _check_against(monkeypatch, unavailable, _repeat_section(_NO_RECORD, warning=_WARNING_53))
    assert (out["matches"], out["changed_sections"]) == (False, ["repeat_expansions"])
    assert out["not_captured"] == [
        {"section": "repeat_expansions", "item": "Repeat expansions", "reason": unavailable["unavailable"]}
    ]


def test_a_sign_out_carries_its_report_code(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    captured = _capture_audit(monkeypatch)
    out = asyncio.run(_sign_out(_Session(), family_id="FAM1", user=_user()))

    code = report_code("FAM1", 1, out["content_hash"])
    assert code is not None and out["report_code"] == code
    assert parse_report_code(code).version == 1
    # On the clinical audit trail with the sign-out, in its summary and its record.
    assert captured["after"]["report_code"] == code
    assert f"report code {code}" in captured["summary"]
    # As a detail read serves it.
    assert ReportSignoutDetail.model_validate(out).report_code == code


def test_a_report_code_another_record_has_is_never_given_again(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    asked: list[str] = []

    async def _first_taken(session, code):
        asked.append(code)
        return len(asked) == 1  # the first code this sign-out makes is another record's

    monkeypatch.setattr(rss, "_report_code_taken", _first_taken)
    session = _Session()
    out = asyncio.run(_sign_out(session, family_id="FAM1", user=_user()))

    assert len(asked) == 2 and asked[0] != asked[1]
    assert out["report_code"] == asked[1]
    # Signed a microsecond later: its own time, its own content hash, its own code.
    [insert] = [args for args, _ in session.executed if "INSERT INTO report_signouts" in str(args[0])]
    stored = json.loads(insert[1]["snapshot"])
    assert stored["generated_at"] == out["signed_out_at"].isoformat()
    assert rss.canonical_hash(stored) == out["content_hash"] == insert[1]["content_hash"]
    assert report_code("FAM1", 1, out["content_hash"]) == asked[1]
    # The lock every sign-out takes while it makes its code unique.
    locks = [args[1].get("k") for args, _ in session.executed if "pg_advisory_xact_lock" in str(args[0])]
    assert "report-code" in locks


def test_a_listed_version_names_its_report_code() -> None:
    row = {
        "version": 2,
        "signed_out_by": "lab-signer",
        "signed_out_at": datetime(2026, 10, 14, 9, 0),
        "content_hash": "ab" * 32,
        "family_identifier": "FAM1",
    }
    assert sq._serialize_signout(row)["report_code"] == report_code("FAM1", 2, "ab" * 32)
    # A row whose fields cannot make one names none, rather than a wrong one.
    assert sq._serialize_signout({**row, "family_identifier": None})["report_code"] is None


class _CodeSession:
    """Answers the report-code candidates read with fixed rows, and the read of the analysis's latest
    version with ``latest``, else with the first of them."""

    def __init__(self, rows: list[dict], latest: dict | None = None) -> None:
        self.rows = rows
        self.latest = [latest] if latest else rows
        self.params: list = []

    async def execute(self, statement, params=None):
        self.params.append(params)
        rows = self.latest if statement is sq._LATEST_SIGNOUT else self.rows
        return types.SimpleNamespace(
            mappings=lambda: types.SimpleNamespace(
                all=lambda: list(rows), first=lambda: rows[0] if rows else None
            )
        )


_FAMILY_UUID = "44444444-4444-4444-4444-444444444444"
_CONTENT_HASH = "5f" * 32
_OUTCOME = SIGNOUT_FIELDS["outcome"]


def _code_row(**overrides) -> dict:
    return {
        "family_uuid": _FAMILY_UUID,
        "family_identifier": "FAM1",
        "version": 2,
        "content_hash": _CONTENT_HASH,
        "signed_out_at": datetime(2026, 10, 14, 9, 0),
        "signed_out_by": "lab-signer",
        "analysis_type": "long_read_wgs",
        "outcome": _OUTCOME,
        **overrides,
    }


def _visible_family(monkeypatch, *, family_uuid: str = _FAMILY_UUID, raises: Exception | None = None) -> list:
    asked: list = []

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        asked.append(family_identifier)
        if raises is not None:
            raise raises
        return types.SimpleNamespace(family_uuid=family_uuid, family_id=family_identifier, assembly_id=None, assembly_name=None)

    monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(sq, "build_family_metadata_context", _ctx)
    return asked


def test_a_report_code_finds_its_record(monkeypatch) -> None:
    asked = _visible_family(monkeypatch)
    code = report_code("FAM1", 2, _CONTENT_HASH)
    assert code is not None
    session = _CodeSession([_code_row(), _code_row(family_identifier="FAM9")])
    # Typed back in lower case, with spaces.
    out = asyncio.run(
        rss.find_report_signout_by_code(session, code=code.lower().replace("-", " "), user=_user())
    )
    assert out == {
        "report_code": code,
        "family_id": "FAM1",
        "version": 2,
        "signed_out_at": datetime(2026, 10, 14, 9, 0),
        "signed_out_by": "lab-signer",
        "content_hash": _CONTENT_HASH,
        "outcome": _OUTCOME,
        "superseded_by": None,
    }
    # Opened through its family, as the user may open it.
    assert asked == ["FAM1"]
    # Read by its version and the content-hash prefix its code spells, never spliced in; then the
    # latest version of its own analysis.
    assert session.params == [
        {"version": 2, "prefix": _CONTENT_HASH[:3]},
        {"family_uuid": _FAMILY_UUID, "analysis": "long_read_wgs"},
    ]


def test_the_lookup_names_the_version_that_supersedes_the_one_found(monkeypatch) -> None:
    _visible_family(monkeypatch)
    code = report_code("FAM1", 2, _CONTENT_HASH)
    assert code is not None
    session = _CodeSession([_code_row()], latest=_code_row(version=4))
    found = asyncio.run(rss.find_report_signout_by_code(session, code=code, user=_user()))
    # The outcome is the one signed under the code; a later version of the analysis may say another.
    assert (found["version"], found["outcome"], found["superseded_by"]) == (2, _OUTCOME, 4)


def test_a_string_that_is_not_a_report_code_is_refused_as_a_typo(monkeypatch) -> None:
    _visible_family(monkeypatch)
    code = report_code("FAM1", 2, _CONTENT_HASH)
    assert code is not None
    position = next(index for index in range(len(code) - 1) if code[index] != code[index + 1] and "-" not in code[index:index + 2])
    swapped = code[:position] + code[position + 1] + code[position] + code[position + 2:]
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(rss.find_report_signout_by_code(_CodeSession([_code_row()]), code=swapped, user=_user()))
    assert excinfo.value.status_code == 422
    assert excinfo.value.detail["code"] == "report_code_invalid"
    assert "mistyped" in excinfo.value.detail["message"]


def test_an_unknown_and_an_inaccessible_report_code_answer_the_same_404(monkeypatch) -> None:
    code = report_code("FAM1", 2, _CONTENT_HASH)
    assert code is not None

    _visible_family(monkeypatch)
    with pytest.raises(HTTPException) as unknown:
        asyncio.run(rss.find_report_signout_by_code(_CodeSession([]), code=code, user=_user()))

    # The record exists, but its family is outside the caller's projects.
    _visible_family(monkeypatch, raises=RecordNotVisible("family", "Family not found"))
    with pytest.raises(HTTPException) as hidden:
        asyncio.run(rss.find_report_signout_by_code(_CodeSession([_code_row()]), code=code, user=_user()))

    assert unknown.value.status_code == hidden.value.status_code == 404
    assert unknown.value.detail == hidden.value.detail == "No signed record has this report code."
    # Only the audit tells them apart (REQ-SEC-001).
    assert isinstance(hidden.value, RecordNotVisible) and hidden.value.kind == "family"
    assert not isinstance(unknown.value, RecordNotVisible)


def test_the_record_of_a_deleted_family_is_not_opened_by_its_code(monkeypatch) -> None:
    code = report_code("FAM1", 2, _CONTENT_HASH)
    assert code is not None
    asked = _visible_family(monkeypatch)
    with pytest.raises(HTTPException) as deleted:
        asyncio.run(
            rss.find_report_signout_by_code(_CodeSession([_code_row(family_uuid=None)]), code=code, user=_user())
        )
    assert (deleted.value.status_code, deleted.value.detail) == (404, "No signed record has this report code.")
    assert asked == []

    # Nor by a family made since under its identifier.
    _visible_family(monkeypatch, family_uuid="55555555-5555-5555-5555-555555555555")
    with pytest.raises(HTTPException) as recreated:
        asyncio.run(rss.find_report_signout_by_code(_CodeSession([_code_row()]), code=code, user=_user()))
    assert (recreated.value.status_code, recreated.value.detail) == (404, "No signed record has this report code.")


def test_a_report_code_is_taken_only_by_the_record_it_names() -> None:
    code = report_code("FAM1", 2, _CONTENT_HASH)
    assert code is not None
    # The autouse stub stands in for it elsewhere; here the real reader runs on fixed rows.
    taken = _REPORT_CODE_TAKEN
    assert asyncio.run(taken(_CodeSession([_code_row()]), code)) is True
    # Same version and hash prefix, another family: another code.
    assert asyncio.run(taken(_CodeSession([_code_row(family_identifier="FAM2")]), code)) is False
    assert asyncio.run(taken(_CodeSession([]), code)) is False


def test_a_family_that_is_gone_answers_like_an_unknown_code_and_other_errors_pass_through(monkeypatch) -> None:
    code = report_code("FAM1", 2, _CONTENT_HASH)
    assert code is not None
    _visible_family(monkeypatch, raises=HTTPException(status_code=404, detail="Family not found"))
    with pytest.raises(HTTPException) as gone:
        asyncio.run(rss.find_report_signout_by_code(_CodeSession([_code_row()]), code=code, user=_user()))
    assert (gone.value.status_code, gone.value.detail) == (404, "No signed record has this report code.")
    assert not isinstance(gone.value, RecordNotVisible)

    _visible_family(monkeypatch, raises=HTTPException(status_code=400, detail="Bad project"))
    with pytest.raises(HTTPException) as other:
        asyncio.run(rss.find_report_signout_by_code(_CodeSession([_code_row()]), code=code, user=_user()))
    assert (other.value.status_code, other.value.detail) == (400, "Bad project")


def test_the_list_of_signed_versions_names_each_ones_report_code(monkeypatch) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    rows = [
        {
            "version": version,
            "signed_out_by": "lab-signer",
            "signed_out_at": datetime(2026, 10, 14, 9, version),
            "content_hash": content_hash,
            "family_identifier": "FAM1",
        }
        for version, content_hash in ((2, "ab" * 32), (1, "cd" * 32))
    ]
    out = asyncio.run(rss.list_report_signouts(_RowsSession(rows), family_id="FAM1", user=_user()))
    assert [entry["report_code"] for entry in out["signouts"]] == [
        report_code("FAM1", 2, "ab" * 32),
        report_code("FAM1", 1, "cd" * 32),
    ]
    assert out["latest"]["report_code"] == report_code("FAM1", 2, "ab" * 32)


def test_the_list_of_signed_versions_gives_the_latest_of_each_analysis(monkeypatch) -> None:
    # One series of versions per family, each record naming its analysis: the cNIPT signed out
    # first, then the mNIPT, then the cNIPT amended.
    _patch_common(monkeypatch, drifted_count=0)
    rows = [
        {
            "version": version,
            "analysis_type": analysis,
            "signed_out_by": "lab-signer",
            "signed_out_at": datetime(2026, 11, 19, 9, version),
            "content_hash": f"{version:02d}" * 32,
            "family_identifier": "FAM1",
        }
        for version, analysis in ((3, "conventional_nipt"), (2, "monogenic_nipt"), (1, "conventional_nipt"))
    ]
    out = asyncio.run(rss.list_report_signouts(_RowsSession(rows), family_id="FAM1", user=_user()))
    assert [entry["version"] for entry in out["signouts"]] == [3, 2, 1]
    assert out["latest"]["version"] == 3
    assert [(entry["analysis_type"], entry["version"]) for entry in out["latest_per_analysis"]] == [
        ("conventional_nipt", 3),
        ("monogenic_nipt", 2),
    ]


def _two_nipt_records() -> dict:
    """The package records of a family holding both NIPTs of a pregnancy, as the import writes
    them: the monogenic NIPT's callset and coverage BED, the conventional NIPT's ccnv output."""
    return {
        "monogenic_nipt": {
            "datasets": {"snv": {}, "coverage": {}},
            "sources": package_sources(["snv", "coverage"], "nipt"),
        },
        "conventional_nipt": {"datasets": {"ccnv": {}}, "sources": package_sources(["ccnv"], None)},
    }


# The family's import marks as the writers write them (family_package_registration): the
# monogenic NIPT's import (job-1) failed for its callset, having imported its coverage; then the
# conventional NIPT's (job-2) failed for ccnv.
_NIPTS_FLAG = family_package_flags.merged_import_failure(
    family_package_flags.merged_import_failure(
        None,
        at="2026-11-19T08:00:00+00:00",
        job_id="job-1",
        analysis_type="monogenic_nipt",
        failed=["snv"],
        imported=["coverage"],
        scopes={"snv": {"source": "nipt", "samples": None}},
        imported_scopes={},
    ),
    at="2026-11-19T09:00:00+00:00",
    job_id="job-2",
    analysis_type="conventional_nipt",
    failed=["ccnv"],
    imported=[],
    scopes={"ccnv": {"source": None, "samples": None}},
    imported_scopes={},
)
# A monogenic NIPT import (job-3) that stopped in its callset; an upload's mark (of no analysis);
# and a monogenic NIPT overwrite (job-4) whose restore did not finish, which rewrote the whole
# family's rows.
_NIPTS_ENTRIES = {
    "job-3": family_package_flags.ImportMark(
        key="job-3",
        job_id="job-3",
        at="2026-11-19T10:00:00+00:00",
        datasets=("snv",),
        analysis_type="monogenic_nipt",
        scopes={"snv": {"source": "nipt", "samples": None}},
    ).entry(),
    "upload-u1": family_package_marks.FamilyWriteMark(
        key="upload-u1",
        at="2026-11-19T11:00:00+00:00",
        items=({"dataset": "mito", "scope": {"source": None, "samples": ["PLASMA"]}},),
    ).entry(),
    "job-4": {
        **family_package_flags.ImportMark(
            key="job-4",
            job_id="job-4",
            at="2026-11-19T12:00:00+00:00",
            datasets=("coverage",),
            analysis_type="monogenic_nipt",
        ).entry(),
        "datasets": ["ccnv", "coverage"],
        "whole_family": [
            {"dataset": "ccnv", "scope": {"source": None, "samples": None}},
            {"dataset": "coverage", "scope": {"source": None, "samples": ["PLASMA"]}},
        ],
    },
}


def _frozen_entry(key: str, **extra: Any) -> dict:
    entry = _NIPTS_ENTRIES[key]
    return {
        "job_id": entry["job_id"],
        "at": entry["at"],
        "analysis_type": entry["analysis_type"],
        "datasets": entry["datasets"],
        "finished_datasets": entry["finished_datasets"],
        "whole_family": False,
        **extra,
    }


def _stored_marks(monkeypatch, flag: Any, entries: Any) -> None:
    """The family's stored import marks, read and scoped as the sign-out reads them."""

    async def _flag(session, family_uuid, scope):
        return json_of(sgm.frozen_import_flag(copy.deepcopy(flag), scope))

    async def _entries(session, family_uuid, scope):
        return json_of(sgm.frozen_unfinished_entries(copy.deepcopy(entries), scope))

    monkeypatch.setattr(rss, "import_incomplete_state", _flag)
    monkeypatch.setattr(rss, "import_unfinished_state", _entries)


def _monogenic_nipt_reviews(monkeypatch, seen: dict, reviews: list[dict]) -> None:
    """The reviews of a family whose ``reviews`` are the monogenic NIPT's own (analysis_reviews):
    read in the scope the sign-out reads them in, which ``seen`` records, and frozen as
    ``reviews`` when that scope reads the monogenic NIPT's."""

    async def _read(session, context, finding_kinds):
        scope = context.scope
        seen["review_scope"] = scope
        held = review_belongs(scope.analysis, scope.held, "monogenic_nipt")
        return SignoutReviews(
            small=[{**review, "compound_het_tags": []} for review in reviews] if held else [],
            structural=[],
            findings={kind: {} for kind in finding_kinds},
        )

    def _reported(rows):
        return built(list[SnapshotReportedVariant], [dict(review) for review in reviews]) if rows else []

    monkeypatch.setattr(rss, "read_signout_reviews", _read)
    monkeypatch.setattr(rss, "reported_variants", _reported)


def _scoped_patches(monkeypatch, seen: dict) -> None:
    _patch_common(monkeypatch, drifted_count=0)
    _stored_marks(monkeypatch, _NIPTS_FLAG, _NIPTS_ENTRIES)
    _holds(monkeypatch, "conventional_nipt", "monogenic_nipt", package_imports=_two_nipt_records())

    async def _drift(session, context, *, small_reviews, structural_reviews):
        seen["drift_analysis"] = context.scope.analysis
        return {"checked": 0, "drifted_count": 0, "drifted": [], "structural": _NO_STRUCTURAL_DRIFT}

    async def _qc(
        session, *, family_id, user, project_id=None, shared_nipt=None, analysis_types=None, signout_scope=None,
        analysis=None,
    ):
        seen["qc"] = (analysis, signout_scope)
        return SampleIntegrityReport(overall_status="pass")

    async def _sections(
        session,
        *,
        context,
        qc_report,
        reported_ids,
        structural_ids,
        pathogenic_small,
        pathogenic_structural,
        small_reviews,
        structural_reviews,
        carrier_screen,
        shared_nipt=None,
        scope=None,
        finding_kinds=None,
    ):
        seen["sections"] = (list(reported_ids), scope)
        return built(RecordSections, copy.deepcopy(_RECORD_SECTIONS))

    async def _changes(session, family_uuid):
        return built(
            list[SnapshotPackageSourceChange],
            [
                package_source_change(analysis_type="conventional_nipt", kind="gone"),
                package_source_change(analysis_type="monogenic_nipt", kind="changed"),
            ],
        )

    monkeypatch.setattr(rss, "classification_drift", _drift)
    monkeypatch.setattr(rss, "get_family_sample_integrity_qc", _qc)
    monkeypatch.setattr(rss, "build_record_sections", _sections)
    monkeypatch.setattr(signout_import_state, "package_source_changes_state", _changes)
    _monogenic_nipt_reviews(monkeypatch, seen, [_REVIEW])


def test_a_sign_out_of_one_analysis_freezes_and_checks_that_analysis_s_data_only(monkeypatch) -> None:
    # The conventional NIPT of a family holding both NIPTs: the monogenic NIPT's review of its
    # variant is not the conventional NIPT's (analysis_reviews), so the variant is neither frozen
    # nor checked for drift, and the record holds the conventional NIPT's import states, folder
    # change and Sample QC.
    seen: dict = {}
    _scoped_patches(monkeypatch, seen)
    snapshot = json_of(asyncio.run(
        rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user(), analysis_type="conventional_nipt")
    ))
    assert snapshot["analysis_type"] == "conventional_nipt"
    assert snapshot["reported_variants"] == []
    # The reviews and the drift read are the conventional NIPT's.
    assert seen["drift_analysis"] == "conventional_nipt"
    assert seen["review_scope"].analysis == "conventional_nipt"
    assert seen["review_scope"].held == frozenset({"conventional_nipt", "monogenic_nipt"})
    reported, scope = seen["sections"]
    assert reported == [] and scope.analysis == "conventional_nipt" and not scope.whole
    qc_analysis, qc_scope = seen["qc"]
    assert qc_analysis == "conventional_nipt"
    held = [source for source in ("nipt", "ccnv", "upload") if qc_scope.holds("small_variants", [source])]
    assert held == ["ccnv", "upload"]
    # Its own failure alone, with its own import's time, job and imported datasets: not the
    # monogenic NIPT's, though both NIPTs may list a dataset of one type.
    assert snapshot["import_incomplete"] == {
        "at": "2026-11-19T09:00:00+00:00",
        "failed_datasets": ["ccnv"],
        "imported_datasets": [],
        "job_id": "job-2",
        "failed_jobs": {"ccnv": "job-2"},
        "failed_analysis_types": {"ccnv": ["conventional_nipt"]},
    }
    # The upload's mark (of no analysis) and the restore that did not finish (it rewrote the
    # whole family's rows); not the monogenic NIPT's import that stopped.
    assert snapshot["import_unfinished"] == {
        "upload-u1": _frozen_entry("upload-u1"),
        "job-4": _frozen_entry("job-4", whole_family=True),
    }
    assert snapshot["package_source_changes"] == [package_source_change(analysis_type="conventional_nipt", kind="gone")]


def test_the_other_analysis_s_sign_out_holds_its_own_part_of_the_same_family(monkeypatch) -> None:
    seen: dict = {}
    _scoped_patches(monkeypatch, seen)
    snapshot = json_of(asyncio.run(
        rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user(), analysis_type="monogenic_nipt")
    ))
    assert [entry["variant_id"] for entry in snapshot["reported_variants"]] == ["1-1-A-G"]
    assert seen["drift_analysis"] == "monogenic_nipt" and seen["review_scope"].analysis == "monogenic_nipt"
    assert seen["qc"][0] == "monogenic_nipt"
    assert snapshot["import_incomplete"] == {
        "at": "2026-11-19T08:00:00+00:00",
        "failed_datasets": ["snv"],
        "imported_datasets": ["coverage"],
        "job_id": "job-1",
        "failed_jobs": {"snv": "job-1"},
        "failed_analysis_types": {"snv": ["monogenic_nipt"]},
    }
    assert snapshot["import_unfinished"] == {
        "job-3": _frozen_entry("job-3"),
        "upload-u1": _frozen_entry("upload-u1"),
        "job-4": _frozen_entry("job-4", whole_family=True),
    }
    assert snapshot["package_source_changes"] == [package_source_change(analysis_type="monogenic_nipt", kind="changed")]
    # Its gate names the analysis of what it holds.
    message = _gate_message(snapshot["import_incomplete"], snapshot["import_unfinished"])
    assert "failed for snv (monogenic NIPT)" in message
    assert "an import of this family's monogenic NIPT data (2026-11-19T10:00:00+00:00) stopped" in message


def test_an_import_that_failed_only_another_analysis_s_datasets_leaves_this_one_complete(monkeypatch) -> None:
    seen: dict = {}
    _scoped_patches(monkeypatch, seen)
    only_mnipt = family_package_flags.merged_import_failure(
        None,
        at="2026-11-19T08:00:00+00:00",
        job_id="job-1",
        analysis_type="monogenic_nipt",
        failed=["snv", "ccnv"],
        imported=[],
        scopes={"snv": {"source": "nipt", "samples": None}, "ccnv": {"source": None, "samples": None}},
        imported_scopes={},
    )
    _stored_marks(monkeypatch, only_mnipt, {"job-3": _NIPTS_ENTRIES["job-3"]})
    snapshot = json_of(asyncio.run(
        rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user(), analysis_type="conventional_nipt")
    ))
    # Not even a dataset of a type the conventional NIPT lists (ccnv): the failure is the
    # monogenic NIPT's import's.
    assert snapshot["import_incomplete"] is None
    assert snapshot["import_unfinished"] == {}


def test_a_family_of_one_analysis_is_checked_whole(monkeypatch) -> None:
    seen: dict = {}
    _scoped_patches(monkeypatch, seen)
    _holds(monkeypatch, "monogenic_nipt", package_imports={"monogenic_nipt": _two_nipt_records()["monogenic_nipt"]})
    snapshot = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    qc_analysis, qc_scope = seen["qc"]
    assert qc_analysis is None and qc_scope.whole
    assert seen["sections"][1].whole
    # Its reviews are the analysis's: its own, and the shared ones.
    assert seen["review_scope"].analysis == "monogenic_nipt"
    assert seen["review_scope"].held == frozenset({"monogenic_nipt"})
    assert [entry["variant_id"] for entry in snapshot["reported_variants"]] == ["1-1-A-G"]
    # Every mark, the flag as stored.
    assert snapshot["import_incomplete"] == {
        "at": "2026-11-19T09:00:00+00:00",
        "failed_datasets": ["ccnv", "snv"],
        "imported_datasets": [],
        "job_id": "job-2",
        "failed_jobs": {"ccnv": "job-2", "snv": "job-1"},
        "failed_analysis_types": {"ccnv": ["conventional_nipt"], "snv": ["monogenic_nipt"]},
    }
    assert sorted(snapshot["import_unfinished"]) == ["job-3", "job-4", "upload-u1"]
    assert len(snapshot["package_source_changes"]) == 2


def test_a_failed_dataset_names_the_analyses_and_an_upload_it_failed_in() -> None:
    assert sgm._failed_dataset_words("snv", ["long_read_wgs"]) == "snv (long-read WGS)"
    assert sgm._failed_dataset_words("snv", [None, "long_read_wgs"]) == "snv (long-read WGS, an upload)"
    # Only uploads, or a package that named no analysis: the dataset alone.
    assert sgm._failed_dataset_words("snv", [None]) == "snv"
    assert sgm._failed_dataset_words("snv", ["unspecified"]) == "snv"


def test_another_analysis_s_failure_leaves_an_analysis_s_frozen_flag_as_it_was() -> None:
    # What a sign-out of one analysis freezes of the flag is built from its own failures (and
    # those of no analysis) alone, so a later failure of another analysis, or the striking of
    # one, leaves its record matching.
    scope = SignoutScope(analysis="monogenic_nipt", own={}, held=frozenset({"conventional_nipt", "monogenic_nipt"}))
    first = family_package_flags.merged_import_failure(
        None,
        at="2026-11-19T08:00:00+00:00",
        job_id="job-1",
        analysis_type="monogenic_nipt",
        failed=["snv"],
        imported=["coverage"],
        scopes={"snv": {"source": "nipt", "samples": None}},
        imported_scopes={},
    )
    before = json_of(sgm.frozen_import_flag(first, scope))
    # The conventional NIPT's import fails later, for a dataset of the same type and scope.
    later = family_package_flags.merged_import_failure(
        first,
        at="2026-11-19T09:00:00+00:00",
        job_id="job-2",
        analysis_type="conventional_nipt",
        failed=["qc"],
        imported=["ccnv"],
        scopes={"qc": {"source": None, "samples": ["PLASMA"]}},
        imported_scopes={},
    )
    assert later["job_id"] == "job-2" and later["at"] == "2026-11-19T09:00:00+00:00"
    assert json_of(sgm.frozen_import_flag(later, scope)) == before
    # Its failure struck again by its own import: the flag's time and job stay the later
    # import's, the monogenic NIPT's record stays as it was.
    struck = family_package_flags.failures_left_after(
        later, {"qc": {"source": None, "samples": ["PLASMA"]}}, analysis_type="conventional_nipt"
    ).flag
    assert struck is not None and struck["at"] == "2026-11-19T09:00:00+00:00"
    assert json_of(sgm.frozen_import_flag(struck, scope)) == before
    # An upload's failure (of no analysis) is every analysis's.
    upload = family_package_flags.merged_import_failure(
        later,
        at="2026-11-19T10:00:00+00:00",
        job_id=None,
        analysis_type=None,
        failed=["sv_sniffles"],
        imported=[],
        scopes={"sv_sniffles": {"source": None, "samples": ["PLASMA"]}},
        imported_scopes={},
    )
    frozen = json_of(sgm.frozen_import_flag(upload, scope))
    assert frozen is not None
    assert frozen["failed_datasets"] == ["snv", "sv_sniffles"]
    assert frozen["failed_jobs"] == {"snv": "job-1", "sv_sniffles": None}
    assert frozen["failed_analysis_types"] == {"snv": ["monogenic_nipt"], "sv_sniffles": [None]}
    # Its time, job and imported datasets are its latest failure's: the upload's.
    assert (frozen["at"], frozen["job_id"], frozen["imported_datasets"]) == ("2026-11-19T10:00:00+00:00", None, [])


def test_a_change_to_one_analysis_leaves_the_other_s_check_matching(monkeypatch) -> None:
    # The conventional NIPT is signed out; then the analyst tags another monogenic NIPT variant
    # for the report and reclassifies the first. The conventional NIPT's record still matches.
    seen: dict = {}
    _scoped_patches(monkeypatch, seen)
    stub_no_finding_reviews(monkeypatch)
    signed = json_of(asyncio.run(
        rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user(), analysis_type="conventional_nipt")
    ))

    _monogenic_nipt_reviews(
        monkeypatch, seen, [{**_REVIEW, "acmg_class": "acmg_class_5"}, {**_REVIEW, "variant_id": "2-2-C-T"}]
    )
    _holds(monkeypatch, "conventional_nipt", "monogenic_nipt", package_imports=_two_nipt_records())
    out = asyncio.run(
        check.compare_report_with_latest_signout(
            _CheckSession(_signed_row(signed)), family_id="FAM1", user=_user(), analysis_type="conventional_nipt"
        )
    )
    assert (out["analysis_type"], out["matches"], out["changed_sections"]) == ("conventional_nipt", True, [])
    # The monogenic NIPT's check, of its own variants, sees the change.
    monogenic = asyncio.run(
        check.compare_report_with_latest_signout(
            _CheckSession(_signed_row({**signed, "analysis_type": "monogenic_nipt"})),
            family_id="FAM1",
            user=_user(),
            analysis_type="monogenic_nipt",
        )
    )
    assert monogenic["matches"] is False
    assert "reported_variants" in monogenic["changed_sections"]
    with pytest.raises(HTTPException) as unnamed:
        asyncio.run(check.compare_report_with_latest_signout(_CheckSession(None), family_id="FAM1", user=_user()))
    assert unnamed.value.status_code == 422


def test_the_report_code_endpoint_serves_the_lookup(monkeypatch) -> None:
    from backend.app.routers import report_codes

    seen: dict = {}

    async def _find(session, *, code, user):
        seen["code"] = code
        return {
            "report_code": "7KQM2X-2-4PHT",
            "family_id": "FAM1",
            "version": 2,
            "signed_out_at": datetime(2026, 10, 14, 9, 0),
            "signed_out_by": "lab-signer",
            "content_hash": _CONTENT_HASH,
            "outcome": _OUTCOME,
            "superseded_by": 3,
        }

    monkeypatch.setattr(report_codes, "find_report_signout_by_code", _find)
    out = asyncio.run(
        report_codes.find_signed_record_by_report_code("7kqm2x-2-4pht", session=object(), user=_user())
    )
    assert seen == {"code": "7kqm2x-2-4pht"}
    assert (out.family_id, out.version, out.report_code) == ("FAM1", 2, "7KQM2X-2-4PHT")
    assert out.outcome is not None and out.outcome.model_dump() == _OUTCOME
    assert out.superseded_by == 3


# --- What a sign-out freezes as reported: a variant's own report tag or its pair's


class _ReviewRowsSession:
    """The review rows the report-tag selection answers, as Postgres would return them."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.executed: list[tuple[str, dict]] = []

    async def execute(self, statement, params=None):
        self.executed.append((str(statement), params))
        return MappingRows(self.rows)


def _read_once(session: Any, scope: AnalysisScope) -> SignoutReviews:
    """The sign-out's one read of the family's reviews in ``scope`` (no repeat or Paraphase kind)."""
    return asyncio.run(rss.read_signout_reviews(session, types.SimpleNamespace(family_uuid="u1", scope=scope, assembly_id=None, assembly_name=None), ()))


def _reported_small(rows: list[dict], scope: AnalysisScope) -> list[dict]:
    """The small variants the sign-out freezes from the review ``rows`` Postgres returns."""
    return json_of(rss.reported_variants(_read_once(_ReviewRowsSession(rows), scope).small))


def _review_row(variant_id: str, *, tags=(), pair_tags=None, partner: str | None = None) -> dict:
    """A small_variant_reviews row: the variant's own review and, with ``pair_tags``, the
    compound-het pair review its row holds (each variant's row holds the pair's fields)."""
    row = {
        "variant_id": variant_id,
        "classification": None,
        "acmg_class": None,
        "acmg": None,
        "tags": list(tags),
        "note": None,
        "acmg_evidence_snapshot": None,
        "classified_for": None,
        "classified_by": None,
        "classified_at": None,
        "compound_het_group_id": None,
        "compound_het_partner_variant_ids": [],
        "compound_het_gene": None,
        "compound_het_classification": None,
        "compound_het_tags": [],
        "compound_het_note": None,
        "compound_het_phase_status": None,
    }
    if pair_tags is not None:
        row.update(
            compound_het_group_id="pair-1",
            compound_het_partner_variant_ids=[partner],
            compound_het_gene="GENE_RECESS",
            compound_het_classification="likely_pathogenic_pair",
            compound_het_tags=list(pair_tags),
            compound_het_note="In trans in the index.",
            compound_het_phase_status="unknown",
        )
    return row


def test_the_reported_variants_are_the_analysis_s_own_reviews_and_the_shared_ones() -> None:
    # A review is one analysis's (the owner's decision of 2026-11-20): a sign-out of the
    # long-read analysis reads its own reviews and the shared ones (made while the family held no
    # analysis), and a variant's own review in it replaces the shared one, also when it no longer
    # holds the report tag. The scope is bound, never spliced in.
    scope = AnalysisScope(analysis="long_read_wgs", held=frozenset({"long_read_wgs", "short_read_wgs"}))
    rows = [
        # Reported in the short-read analysis only: not the long-read analysis's.
        {**_review_row("1-100-A-G", tags=["report"]), "analysis": "short_read_wgs"},
        # Reported in the long-read analysis.
        {**_review_row("1-200-A-G", tags=["report"]), "analysis": "long_read_wgs"},
        # Reported in a shared review the long-read analysis has none of its own of.
        {**_review_row("1-300-A-G", tags=["report"]), "analysis": ""},
        # Reported in a shared review the long-read analysis's own review, untagged, replaces.
        {**_review_row("1-400-A-G", tags=["report"]), "analysis": ""},
        {**_review_row("1-400-A-G", tags=["review"]), "analysis": "long_read_wgs"},
        # Reported in both, with its own classification in each: the long-read one is frozen.
        {**_review_row("1-500-A-G", tags=["report"]), "analysis": "short_read_wgs", "classification": "VUS"},
        {**_review_row("1-500-A-G", tags=["report"]), "analysis": "long_read_wgs", "classification": "Pathogenic"},
    ]
    session = _ReviewRowsSession(rows)
    reported = json_of(rss.reported_variants(_read_once(session, scope).small))
    assert [(entry["variant_id"], entry["classification"]) for entry in reported] == [
        ("1-200-A-G", None),
        ("1-300-A-G", None),
        ("1-500-A-G", "Pathogenic"),
    ]
    # The small-variant reviews, then the SV reviews, each read once.
    (sql, params), _structural_read = session.executed
    assert "FROM small_variant_reviews" in sql and "FROM structural_variant_reviews" in _structural_read[0]
    where = " ".join(sql.split()).split("WHERE", 1)[1]
    assert "analysis = CAST(:review_scope_analysis AS text)" in where
    assert params == {
        "family_uuid": "u1",
        "review_scope_analysis": "long_read_wgs",
        "review_scope_held": ["long_read_wgs", "short_read_wgs"],
    }
    # A sign-out of a family that holds no analysis reads every review, with no scope bound.
    session = _ReviewRowsSession([{**_review_row("1-100-A-G", tags=["report"]), "analysis": ""}])
    assert [entry["variant_id"] for entry in json_of(rss.reported_variants(_read_once(session, AnalysisScope()).small))] == [
        "1-100-A-G"
    ]
    assert session.executed[0][1] == {"family_uuid": "u1"}


def test_the_reported_svs_are_the_analysis_s_own_reviews_and_the_shared_ones() -> None:
    scope = AnalysisScope(analysis="long_read_wgs", held=frozenset({"long_read_wgs", "short_read_wgs"}))

    def _sv(variant_id: str, analysis: str, tags: list[str]) -> dict:
        return {
            "variant_id": variant_id,
            "analysis": analysis,
            "classification": None,
            "cnv_class": None,
            "cnv_point_total": None,
            "cnv_acmg": None,
            "tags": tags,
            "note": None,
            "cnv_evidence_snapshot": None,
            "classified_for": None,
            "classified_by": None,
            "classified_at": None,
        }

    rows = [
        _sv("1-100-900-DEL", "short_read_wgs", ["report"]),
        _sv("1-200-900-DUP", "long_read_wgs", ["report"]),
        _sv("1-300-900-DEL", "", ["report"]),
        _sv("1-400-900-DEL", "", ["report"]),
        _sv("1-400-900-DEL", "long_read_wgs", []),
    ]
    reported = json_of(rss.reported_structural_variants(_read_once(_ReviewRowsSession(rows), scope).structural))
    assert [entry["variant_id"] for entry in reported] == ["1-200-900-DUP", "1-300-900-DEL"]


def test_a_variant_reported_through_its_pair_is_frozen_with_the_pair_review() -> None:
    rows = [
        # Tagged on its own review: frozen with no pair key.
        _review_row("1-100-A-G", tags=["report"]),
        # Tagged on its pair review only (the API sets such a tag): frozen with the pair review
        # that reports it, so the record says why a variant whose own tags lack it is reported.
        _review_row("1-3001-A-G", pair_tags=["report"], partner="1-10000-A-G"),
        _review_row("1-10000-A-G", tags=["review"], pair_tags=["report"], partner="1-3001-A-G"),
        # Tagged on its own review, in a pair that is not reported: no pair key.
        _review_row("1-200-A-G", tags=["report"], pair_tags=["review"], partner="1-201-A-G"),
    ]
    reported = _reported_small(rows, AnalysisScope())

    by_id = {entry["variant_id"]: entry for entry in reported}
    # In variant ID order: the record's order, the same on every read.
    assert list(by_id) == ["1-100-A-G", "1-10000-A-G", "1-200-A-G", "1-3001-A-G"]
    # A variant reported by its own tag keeps exactly the keys it was frozen with: the record of
    # a family without a reported pair holds no pair key. Its classification text is frozen as
    # stored.
    assert by_id["1-100-A-G"] == {
        "variant_id": "1-100-A-G",
        "classification": None,
        "acmg_class": None,
        "acmg": None,
        "tags": ["report"],
        "note": None,
        "evidence_snapshot": None,
        "compound_het": None,
        "class_shown": None,
        "classified_for": None,
        "classified_by": None,
        "classified_at": None,
    }
    assert by_id["1-200-A-G"]["compound_het"] is None
    assert by_id["1-3001-A-G"]["tags"] == []
    assert by_id["1-3001-A-G"]["compound_het"] == {
        "partner_variant_ids": ["1-10000-A-G"],
        "gene": "GENE_RECESS",
        "classification": "likely_pathogenic_pair",
        "tags": ["report"],
        "note": "In trans in the index.",
        "phase_status": "unknown",
    }
    assert by_id["1-10000-A-G"]["tags"] == ["review"]
    assert by_id["1-10000-A-G"]["compound_het"]["partner_variant_ids"] == ["1-3001-A-G"]


def test_a_variant_its_pair_reports_without_frozen_evidence_gates_like_any_other(monkeypatch) -> None:
    # A reported variant whose classification froze no evidence cannot be drift-verified, so the
    # drift gate asks for an acknowledgement: a variant its pair reports as well.
    _patch_common(monkeypatch, drifted_count=0)

    def _pair_reported(_reviews):
        return built(list[SnapshotReportedVariant], [
            {
                "variant_id": "1-3001-A-G",
                "classification": None,
                "acmg_class": None,
                "acmg": None,
                "tags": [],
                "note": None,
                "evidence_snapshot": None,
                "compound_het": {
                    "partner_variant_ids": ["1-10000-A-G"],
                    "gene": None,
                    "classification": None,
                    "tags": ["report"],
                    "note": None,
                    "phase_status": None,
                },
                "class_shown": None,
                "classified_for": None,
                "classified_by": None,
                "classified_at": None,
            }
        ])

    monkeypatch.setattr(rss, "reported_variants", _pair_reported)
    snapshot = json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))
    assert [entry["variant_id"] for entry in snapshot["reported_variants"]] == ["1-3001-A-G"]
    assert snapshot["drift"]["drifted"] == [no_snapshot_drift("1-3001-A-G")]


# --- The class each reported variant's review showed -------------------------------
#
# The owner's decision of 2026-11-10: the signed record freezes the class a reported variant's
# review shows, by the family page's one rule (review_class_label), beside its classification
# text; the live report and the signed version show that class, with the ACMG (or CNV) score
# beside it when the two differ.

# The shared cases of the one rule (smallVariantTags.ts and review_pg_utils.py read them alike).
_REVIEW_CLASS_CASES = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "frontend/src/pages/families/__tests__/fixtures/review-class-cases.json"
    ).read_text(encoding="utf-8")
)["cases"]

# The real builders of the reported entries, kept before a test stands a stub in for them.
_REPORTED_VARIANTS = rss.reported_variants
_REPORTED_STRUCTURAL_VARIANTS = rss.reported_structural_variants

# An ACMG classification of class 4 (PVS1 alone scores 8 points).
_ACMG_CLASS_4 = {
    "criteria": [{"code": "PVS1", "strength": "very_strong", "accepted": True, "evidence": None, "auto_suggested": False, "note": None, "pmids": []}],
    "point_total": 8,
    "classification": "Likely pathogenic - class 4",
    "vus_tier": None,
}


def _classified_row(variant_id: str, classification: str | None, tags: list[str], acmg=None) -> dict:
    row = _review_row(variant_id, tags=tags)
    row.update(classification=classification, acmg=acmg, acmg_class="acmg_class_4" if acmg else None)
    return row


# The owner's four small-variant cases, as the review stores each, and the class it shows.
_OWNER_SMALL_CASES = [
    # ACMG class 4, then the review dialog picks class 3: the text and the class tag it writes.
    (_classified_row("1-100-A-G", "VUS - class 3", ["acmg_class_3", "report"], _ACMG_CLASS_4), "VUS - class 3"),
    # A class tag alone.
    (_classified_row("1-200-A-G", None, ["acmg_class_4", "report"]), "Likely pathogenic - class 4"),
    # A class word in the text before a class tag.
    (_classified_row("1-300-A-G", "VUS", ["acmg_class_4", "report"]), "VUS - class 3"),
    # A class word alone.
    (_classified_row("1-400-A-G", "Pathogenic", ["report"]), "Pathogenic - class 5"),
    # Neither: no class.
    (_classified_row("1-500-A-G", None, ["report"]), None),
]

# The SV cases: a class tag alone; a ClinGen CNV scoring with the text the CNV dialog writes; the
# same scoring with its text cleared since, which shows no class.
_CNV_CLASS_5 = {"kind": "loss", "criteria": [], "point_total": 1.0, "classification": "Pathogenic - class 5"}
_OWNER_SV_CASES = [
    (
        {
            "variant_id": "1-1000-5000-DEL---",
            "classification": None,
            "cnv_class": None,
            "cnv_acmg": None,
            "tags": ["acmg_class_4", "report"],
        },
        "Likely pathogenic - class 4",
    ),
    (
        {
            "variant_id": "1-7000-12000-DEL---",
            "classification": "Pathogenic - class 5",
            "cnv_class": "cnv_class_5",
            "cnv_acmg": _CNV_CLASS_5,
            "tags": ["report"],
            # Frozen with the scoring, so the SV/CNV drift lists it not.
            "evidence_snapshot": structural_evidence_snapshot(source="needlr"),
        },
        "Pathogenic - class 5",
    ),
    (
        {
            "variant_id": "1-9000-15000-DEL---",
            "classification": None,
            "cnv_class": "cnv_class_5",
            "cnv_acmg": _CNV_CLASS_5,
            "tags": ["report"],
        },
        None,
    ),
]


def _sv_review_row(
    variant_id: str,
    classification: str | None = None,
    cnv_class: str | None = None,
    cnv_point_total: float | None = None,
    cnv_acmg: dict | None = None,
    tags: list[str] | None = None,
    note: str | None = None,
    evidence_snapshot: dict | None = None,
) -> dict:
    """An SV review's row as Postgres returns it, shared by every analysis."""
    return {
        "variant_id": variant_id,
        "analysis": "",
        "classification": classification,
        "cnv_class": cnv_class,
        "cnv_point_total": cnv_point_total,
        "cnv_acmg": cnv_acmg,
        "tags": list(tags or []),
        "note": note,
        "cnv_evidence_snapshot": evidence_snapshot,
        "classified_for": None,
        "classified_by": None,
        "classified_at": None,
    }


def _patch_reported(monkeypatch, *, rows: list[dict], structural: list[dict] | None = None) -> None:
    """The reported reviews and SVs read from ``rows`` and ``structural`` by the real readers, as
    Postgres returns them; every other section held constant (``_patch_check``)."""
    _patch_check(monkeypatch, reviews=[])

    async def _read(session, context, finding_kinds):
        sv_rows = [_sv_review_row(**item) for item in copy.deepcopy(structural or [])]

        async def _scoped(table: str, table_rows: list[dict]) -> list[dict]:
            return await read_scoped_reviews(
                _ReviewRowsSession(table_rows), table=table, columns="*", family_uuid="u1", scope=context.scope
            )

        return SignoutReviews(
            small=await _scoped("small_variant_reviews", copy.deepcopy(rows)),
            structural=await _scoped("structural_variant_reviews", sv_rows),
            findings={kind: {} for kind in finding_kinds},
        )

    monkeypatch.setattr(rss, "read_signout_reviews", _read)
    monkeypatch.setattr(rss, "reported_variants", _REPORTED_VARIANTS)
    monkeypatch.setattr(rss, "reported_structural_variants", _REPORTED_STRUCTURAL_VARIANTS)


def _snapshot_now() -> dict:
    return json_of(asyncio.run(rss.build_report_snapshot(_Session(), family_id="FAM1", user=_user())))


def _checked_with_latest(signed: dict) -> dict:
    return asyncio.run(
        check.compare_report_with_latest_signout(_CheckSession(_signed_row(signed)), family_id="FAM1", user=_user())
    )


def test_the_record_freezes_the_class_each_reported_review_shows_with_its_text(monkeypatch) -> None:
    _patch_reported(
        monkeypatch,
        rows=[row for row, _shown in _OWNER_SMALL_CASES],
        structural=[entry for entry, _shown in _OWNER_SV_CASES],
    )
    snapshot = _snapshot_now()

    small = {entry["variant_id"]: entry for entry in snapshot["reported_variants"]}
    for row, shown in _OWNER_SMALL_CASES:
        entry = small[row["variant_id"]]
        assert entry.get("class_shown") == shown, row
        # The text the class was read from, as stored; the ACMG record as frozen.
        assert entry.get("classification") == row["classification"]
        assert entry["acmg"] == row["acmg"]
    # The ACMG score the dialog's class overrode stays in the record, beside the class shown.
    assert small["1-100-A-G"]["acmg"]["classification"] == "Likely pathogenic - class 4"
    assert small["1-100-A-G"]["class_shown"] == "VUS - class 3"

    structural = {entry["variant_id"]: entry for entry in snapshot["reported_structural_variants"]}
    for entry, shown in _OWNER_SV_CASES:
        assert structural[entry["variant_id"]].get("class_shown") == shown, entry
        assert structural[entry["variant_id"]]["cnv_acmg"] == entry["cnv_acmg"]
    # The CNV scoring is never the class shown: with its text cleared, the SV shows no class.
    assert "class_shown" in structural["1-9000-15000-DEL---"]
    assert structural["1-9000-15000-DEL---"]["class_shown"] is None


@pytest.mark.parametrize("case", _REVIEW_CLASS_CASES, ids=lambda case: case["why"])
def test_the_class_frozen_is_the_one_rule_of_the_family_page_worked_out_at_sign_out(monkeypatch, case) -> None:
    # The server reads the class from the review as stored, over the shared cases of the rule:
    # no request field carries a class shown, so none from the client can be frozen.
    assert "class_shown" not in ReportSignoutRequest.model_fields
    _patch_reported(
        monkeypatch,
        # Tagged for the report besides, which shows no class.
        rows=[_classified_row("1-100-A-G", case["classification"], [*case["tags"], "report"])],
        structural=[
            {"variant_id": "1-1000-5000-DEL---", "classification": case["classification"], "tags": [*case["tags"], "report"]}
        ],
    )
    snapshot = _snapshot_now()
    [small] = snapshot["reported_variants"]
    [structural] = snapshot["reported_structural_variants"]
    assert "class_shown" in small and "class_shown" in structural
    assert (small["class_shown"] or "") == case["shown"]
    assert (structural["class_shown"] or "") == case["shown"]


def test_the_class_shown_is_bound_into_the_content_hash(monkeypatch) -> None:
    _patch_reported(monkeypatch, rows=[_classified_row("1-300-A-G", "VUS", ["acmg_class_4", "report"])])
    as_vus = _snapshot_now()
    # Only the text differs: another class shown, another hash.
    _patch_reported(monkeypatch, rows=[_classified_row("1-300-A-G", "Likely benign", ["acmg_class_4", "report"])])
    as_likely_benign = _snapshot_now()
    assert as_likely_benign["reported_variants"][0].get("class_shown") == "Likely benign - class 2"
    assert rss.canonical_hash(as_vus) != rss.canonical_hash(as_likely_benign)


def test_signout_check_reads_a_class_changed_by_its_text_alone_as_a_change(monkeypatch) -> None:
    # Signed as "VUS" beside the tag of class 4 (class 3 shown); the analyst then writes
    # "Likely benign", the tags left as they were. The record froze the text, so the check reads
    # the report as changed, as the page shows another class.
    _patch_reported(monkeypatch, rows=[_classified_row("1-300-A-G", "VUS", ["acmg_class_4", "report"])])
    signed = _snapshot_now()
    assert _checked_with_latest(signed)["matches"] is True

    _patch_reported(monkeypatch, rows=[_classified_row("1-300-A-G", "Likely benign", ["acmg_class_4", "report"])])
    out = _checked_with_latest(signed)
    assert out["matches"] is False
    assert out["changed_sections"] == ["reported_variants"]


def test_signout_check_reads_an_svs_class_changed_since_as_a_change(monkeypatch) -> None:
    # The CNV-scored SV's text cleared after sign-out: it shows no class now.
    scored = _OWNER_SV_CASES[1][0]
    _patch_reported(monkeypatch, rows=[], structural=[scored])
    signed = _snapshot_now()
    _patch_reported(monkeypatch, rows=[], structural=[{**scored, "classification": None}])
    out = _checked_with_latest(signed)
    assert out["matches"] is False
    assert out["changed_sections"] == ["reported_structural_variants"]


# --- One read of the reviews -------------------------------------------------------


class _ReviewsSavedDuringSignOut(FirstSignoutSession):
    """A first sign-out's session whose review tables answer ``before`` until :meth:`save`, and
    ``after`` from then on: an analyst's save, committed while the sign-out runs, that every
    later read of the tables would see. It records each review table it is asked to read."""

    def __init__(self, before: dict[str, list[dict]], after: dict[str, list[dict]]) -> None:
        super().__init__()
        self._tables = before
        self._after = after
        self.reads: list[str] = []

    def save(self) -> None:
        self._tables = self._after
        self.reads.append("saved")

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        sql = " ".join(str(args[0]).split())
        for table, rows in self._tables.items():
            if f"FROM {table} " in sql:
                self.reads.append(table)
                return MappingRows(copy.deepcopy(rows))
        return await super().execute(*args, **kwargs)


def _repeat_review_row(classification: str, tags: list[str]) -> dict:
    """A repeat_expansion_reviews row as Postgres returns it."""
    return {
        "id": "r1",
        "key": "HTT",
        "classification": classification,
        "tags": tags,
        "tag_metadata": {},
        "note": None,
        "note_updated_by": None,
        "note_updated_at": None,
        "evidence_snapshot": None,
        "updated_by": "analyst",
        "updated_at": "2026-12-01T10:00:00+00:00",
    }


def test_the_drift_gate_checks_the_reviews_the_record_freezes(monkeypatch) -> None:
    # The owner's decision of 2026-12-07: a sign-out reads every review it freezes once, before
    # its drift gate is evaluated, and the gate and every section of the record use those rows.
    # A save committed while the gate is evaluated (a reclassification, a variant tagged for the
    # report, a repeat review reclassified) is in neither the gate nor the record.
    before = {
        "small_variant_reviews": [
            {**_review_row("1-100-A-G", tags=["report"]), "classification": "VUS - class 3"},
        ],
        "structural_variant_reviews": [_sv_review_row("1-1000-5000-DEL---", classification="VUS", tags=["report"])],
        "repeat_expansion_reviews": [_repeat_review_row("intermediate", ["report"])],
        "paraphase_reviews": [],
    }
    after = {
        "small_variant_reviews": [
            {**_review_row("1-100-A-G", tags=["report"]), "classification": "Pathogenic - class 5"},
            _review_row("1-200-A-G", tags=["report"]),
        ],
        "structural_variant_reviews": [
            _sv_review_row("1-1000-5000-DEL---", classification="Pathogenic", tags=["report"]),
            _sv_review_row("2-1000-5000-DUP---", tags=["report"]),
        ],
        "repeat_expansion_reviews": [_repeat_review_row("pathogenic_expansion", ["report"])],
        "paraphase_reviews": [],
    }
    session = _ReviewsSavedDuringSignOut(before, after)
    _patch_common(monkeypatch, drifted_count=0)
    monkeypatch.setattr(rss, "reported_variants", _REPORTED_VARIANTS)
    monkeypatch.setattr(rss, "reported_structural_variants", _REPORTED_STRUCTURAL_VARIANTS)
    seen: dict = {}

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return types.SimpleNamespace(
            family_uuid="u1", family_id="FAM1", assembly_name="GRCh38", assembly_id="a1", sample_rows=[]
        )

    async def _kinds(session, context, scope):
        return FINDING_KINDS

    async def _drift(session_, context, *, small_reviews, structural_reviews):
        seen["gate"] = ([row["variant_id"] for row in small_reviews], [row["variant_id"] for row in structural_reviews])
        seen["gate_classification"] = small_reviews[0]["classification"]
        # The analyst's save, committed while the gate is evaluated.
        session.save()
        return {"checked": 0, "drifted_count": 0, "drifted": [], "structural": _NO_STRUCTURAL_DRIFT}

    async def _sections(session, **_kwargs):
        return built(RecordSections, copy.deepcopy(_RECORD_SECTIONS))

    monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(sq, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(rss, "finding_kinds_held", _kinds)
    monkeypatch.setattr(rss, "classification_drift", _drift)
    monkeypatch.setattr(rss, "build_record_sections", _sections)

    snapshot = json_of(asyncio.run(rss.build_report_snapshot(session, family_id="FAM1", user=_user())))

    # Each review table read once, every one before the gate.
    assert session.reads == [
        "small_variant_reviews",
        "structural_variant_reviews",
        "repeat_expansion_reviews",
        "paraphase_reviews",
        "saved",
    ]
    # The record freezes the rows the gate checked: the reported variants and SVs, and the
    # repeat review, as they stood before the save.
    assert seen["gate"] == (["1-100-A-G"], ["1-1000-5000-DEL---"])
    assert seen["gate_classification"] == "VUS - class 3"
    assert [(entry["variant_id"], entry["classification"]) for entry in snapshot["reported_variants"]] == [
        ("1-100-A-G", "VUS - class 3")
    ]
    assert [(entry["variant_id"], entry["classification"]) for entry in snapshot["reported_structural_variants"]] == [
        ("1-1000-5000-DEL---", "VUS")
    ]
    assert [(entry["key"], entry["classification"]) for entry in snapshot["repeat_expansion_reviews"]] == [
        ("HTT", "intermediate")
    ]
    # The reported variants whose classification froze no evidence are the drift gate's
    # "no_snapshot" entries: the same variants.
    assert [entry["variant_id"] for entry in snapshot["drift"]["drifted"]] == ["1-100-A-G"]
    assert [entry["variant_id"] for entry in snapshot["structural_drift"]["drifted"]] == ["1-1000-5000-DEL---"]
