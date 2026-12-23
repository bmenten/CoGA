"""Signed report queries, report-code lookup, serialization, and hash-chain verification."""

from __future__ import annotations

import logging
from typing import Any, Sequence

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import error_text
from ..schemas.signed_record import ReportSnapshot
from ..schemas.signed_record_qc import (
    SnapshotQcProfile,
    SnapshotQcThreshold,
    SnapshotSequencingQc,
    SnapshotSequencingQcAnalysis,
    SnapshotSequencingQcSample,
)
from .access_control import CurrentUser, RecordNotVisible
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .hash_chain import ChainVerification, canonical_hash, verify_chain
from .report_code import ReportCodeError, content_hash_prefix, parse_report_code, report_code
from .signout_gate_messages import _dataset_list, _signout_chain_payload, snapshot_gaps
from .signout_scope import SignoutScope
from .signout_submission_pg import family_submissions

logger = logging.getLogger(__name__)


async def _canonical_sequencing_qc(
    session: AsyncSession,
    context: FamilyMetadataContext,
    scope: SignoutScope,
) -> SnapshotSequencingQc:
    """The sequencing-QC verdicts and the cut-offs in force, for freezing: per analysis that
    recorded the family's QC (``samples.metadata.sequencing_qc``, keyed as the package records
    are), of the analysis signed out (``scope``: its own, and that of a package that named
    none), each judged against its analysis's cut-offs (``resolve_analysis_qc_thresholds``:
    its own profile, else the family's named one, else the default, metric by metric).

    Deterministic: analyses, profiles and metrics are sorted, and the values are the same
    numbers the workspace showed. Best-effort — a family imported without QC outputs simply
    has nothing here, and a QC display has never been allowed to break sign-out.
    """

    from .qc_threshold_service import evaluate_sequencing_qc, resolve_analysis_qc_thresholds

    recorded: dict[str, dict[str, Any]] = {}
    for row in context.sample_rows:
        # `sample_metadata`, not `metadata` — the context query aliases it, and reading
        # the wrong key yields an empty map with no error at all.
        metadata = row.get("sample_metadata") or {}
        by_analysis = metadata.get("sequencing_qc") if isinstance(metadata, dict) else None
        if row.get("sample_id") and isinstance(by_analysis, dict):
            recorded[str(row["sample_id"])] = by_analysis
    analyses = sorted(
        {str(analysis) for by_analysis in recorded.values() for analysis in by_analysis if scope.holds_record(analysis)}
    )
    frozen: dict[str, SnapshotSequencingQcAnalysis] = {}
    for analysis in analyses:
        try:
            resolved = await resolve_analysis_qc_thresholds(
                session, family_uuid=context.family_uuid, analysis=analysis
            )
        except Exception:  # see the docstring
            logger.exception("Could not resolve QC thresholds for the report snapshot")
            return SnapshotSequencingQc(analyses={}, unavailable="QC thresholds could not be resolved")
        thresholds = resolved["thresholds"]
        samples: dict[str, SnapshotSequencingQcSample] = {}
        for sample_id, by_analysis in recorded.items():
            metrics = by_analysis.get(analysis)
            evaluation = evaluate_sequencing_qc(metrics if isinstance(metrics, dict) else None, thresholds)
            if evaluation is not None:
                samples[sample_id] = SnapshotSequencingQcSample.model_validate(evaluation)
        frozen[analysis] = SnapshotSequencingQcAnalysis(
            profiles=[SnapshotQcProfile.model_validate(profile) for profile in resolved["profiles"]],
            thresholds={key: SnapshotQcThreshold.model_validate(thresholds[key]) for key in sorted(thresholds)},
            samples={key: samples[key] for key in sorted(samples)},
        )
    return SnapshotSequencingQc(analyses=frozen, unavailable=None)


def resolve_signout_analysis(held: Sequence[str], asked: str | None) -> str | None:
    """The analysis a sign-out (or its check) is of: ``asked``, which the family must hold
    (``held``); without one, the family's only analysis, or None for a family that holds none
    (its record covers the whole family). A family holding two or more must be asked which:
    422 otherwise, as for an analysis it does not hold."""
    if asked is not None:
        if asked not in held:
            raise HTTPException(
                status_code=422,
                detail="This family holds no such analysis to sign out"
                + (f"; it holds {', '.join(held)}." if held else "."),
            )
        return asked
    if len(held) > 1:
        raise HTTPException(
            status_code=422,
            detail=f"This family holds several analyses ({', '.join(held)}): name the one to sign out.",
        )
    return held[0] if held else None


# The 404 a report code gets when no record has it, and when its record is outside the
# caller's projects: the two must read the same.
_UNKNOWN_REPORT_CODE = "No signed record has this report code."
# A stored record altered past the record's shape: the signed view cannot render it, and the
# chain verification names it.
_UNREADABLE_RECORD = (
    "The stored record is not the signed record's JSON: it was altered after it was signed. "
    "The sign-out chain's verification names it."
)



# The highest version the family's ID has signed, in every family made under that ID, and
# in this family's own row (a row stored without the ID counts too).
_LAST_SIGNED_VERSION = text(
    "SELECT COALESCE(MAX(version), 0) FROM report_signouts "
    "WHERE family_identifier = :family_identifier "
    "OR family_id = CAST(:family_uuid AS uuid)"
)


async def _next_version(session: AsyncSession, family_identifier: str, family_uuid: str) -> int:
    """The version the family's next sign-out gets: one past every version its family ID
    has signed.

    A family ID's sign-outs are one hash chain, in version order, whichever family row
    signed them: a family deleted and made again under its ID signs on the chain of the
    one it replaced, so the chain's order never ties. A version and its report code name one
    signed record of the family ID for good: a family never deleted has only its own row's
    versions.
    """
    result = await session.execute(
        _LAST_SIGNED_VERSION,
        {"family_identifier": family_identifier, "family_uuid": family_uuid},
    )
    return int(result.scalar_one() or 0) + 1


_LATEST_SIGNOUT = text(
    """
    SELECT version, family_identifier, content_hash, signed_out_by, signed_out_at, snapshot
    FROM report_signouts
    WHERE family_id = CAST(:family_uuid AS uuid)
      AND snapshot ->> 'analysis_type' IS NOT DISTINCT FROM CAST(:analysis AS text)
    ORDER BY version DESC
    LIMIT 1
    """
)


async def latest_signout(session: AsyncSession, family_uuid: str, analysis: str | None) -> RowMapping | None:
    """The latest record of one of the family's analyses (None: a family that holds none): each is
    signed out on its own, in one series of versions per family. None when it has no record."""
    return (
        await session.execute(_LATEST_SIGNOUT, {"family_uuid": family_uuid, "analysis": analysis})
    ).mappings().first()


# The records a report code can belong to: its version, and a content hash starting with the
# hex its hash symbols spell. Few rows; the code itself is compared in Python.
_REPORT_CODE_CANDIDATES = text(
    """
    SELECT family_id::text AS family_uuid, family_identifier, version, content_hash,
           signed_out_at, signed_out_by, snapshot->>'analysis_type' AS analysis_type,
           NULLIF(snapshot->'outcome', 'null'::jsonb) AS outcome
    FROM report_signouts
    WHERE version = :version
      AND lower(left(content_hash, 3)) = :prefix
    """
)


async def _report_code_records(
    session: AsyncSession, *, version: int, hash_symbols: str, code: str
) -> list[dict[str, Any]]:
    """The signed records whose report code is ``code``: one, or none."""
    rows = (
        await session.execute(
            _REPORT_CODE_CANDIDATES,
            {"version": version, "prefix": content_hash_prefix(hash_symbols)},
        )
    ).mappings().all()
    return [
        dict(row)
        for row in rows
        if report_code(row.get("family_identifier"), row.get("version"), row.get("content_hash"))
        == code
    ]


async def _report_code_taken(session: AsyncSession, code: str) -> bool:
    """Whether a signed record already has the report code ``code``."""
    parsed = parse_report_code(code)
    return bool(
        await _report_code_records(
            session, version=parsed.version, hash_symbols=parsed.hash_part, code=parsed.code
        )
    )


def _serialize_signout(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": row["version"],
        "analysis_type": row.get("analysis_type"),
        "signed_out_by": row["signed_out_by"],
        "signed_out_at": row["signed_out_at"],
        "content_hash": row["content_hash"],
        # Made from the record's immutable fields; no column holds it (report_code.py).
        "report_code": report_code(
            row.get("family_identifier"), row.get("version"), row.get("content_hash")
        ),
        "outcome": row.get("outcome"),
        "amendment": row.get("amendment"),
        "software_version": row.get("software_version"),
        "git_sha": row.get("git_sha"),
        "qc_status": row.get("qc_status"),
        "qc_acknowledged": row.get("qc_acknowledged"),
        "qc_acknowledgement_reason": row.get("qc_acknowledgement_reason"),
        "drift_acknowledged": row.get("drift_acknowledged"),
        "drift_acknowledgement_reason": row.get("drift_acknowledgement_reason"),
        "import_incomplete_failed_datasets": _dataset_list(
            row.get("import_incomplete_failed_datasets")
        ),
        "import_incomplete_job_id": row.get("import_incomplete_job_id"),
        "import_incomplete_acknowledged": row.get("import_incomplete_acknowledged"),
        "import_incomplete_acknowledgement_reason": row.get(
            "import_incomplete_acknowledgement_reason"
        ),
        "unreviewed_findings_acknowledged": row.get("unreviewed_findings_acknowledged"),
        "unreviewed_findings_acknowledgement_reason": row.get(
            "unreviewed_findings_acknowledgement_reason"
        ),
        "verified": row.get("verified"),
        "snapshot": row.get("snapshot"),
    }



# The columns of a sign-out that both the list and one version's detail serve
# (_serialize_signout reads them by these names).
_SIGNOUT_SUMMARY_COLUMNS = """
    version, signed_out_by, signed_out_at, content_hash, family_identifier,
    snapshot->>'analysis_type' AS analysis_type,
    NULLIF(snapshot->'outcome', 'null'::jsonb) AS outcome,
    NULLIF(snapshot->'amendment', 'null'::jsonb) AS amendment,
    snapshot->'software'->>'version' AS software_version,
    snapshot->'software'->>'git_sha'  AS git_sha,
    snapshot->'sample_qc'->>'overall_status' AS qc_status,
    (snapshot->>'acknowledged_qc')::boolean   AS qc_acknowledged,
    snapshot->>'qc_acknowledgement_reason'    AS qc_acknowledgement_reason,
    (snapshot->>'acknowledged_drift')::boolean AS drift_acknowledged,
    snapshot->>'drift_acknowledgement_reason' AS drift_acknowledgement_reason,
    snapshot->'import_incomplete'->'failed_datasets'
        AS import_incomplete_failed_datasets,
    snapshot->'import_incomplete'->>'job_id' AS import_incomplete_job_id,
    (snapshot->>'acknowledged_import_incomplete')::boolean
        AS import_incomplete_acknowledged,
    snapshot->>'import_incomplete_acknowledgement_reason'
        AS import_incomplete_acknowledgement_reason,
    (snapshot->>'acknowledged_unreviewed_findings')::boolean
        AS unreviewed_findings_acknowledged,
    snapshot->>'unreviewed_findings_acknowledgement_reason'
        AS unreviewed_findings_acknowledgement_reason
"""


async def list_report_signouts(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
) -> dict[str, Any]:
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    rows = (
        await session.execute(
            text(
                f"""
                SELECT {_SIGNOUT_SUMMARY_COLUMNS}
                FROM report_signouts
                WHERE family_id = CAST(:family_uuid AS uuid)
                ORDER BY version DESC
                """
            ),
            {"family_uuid": context.family_uuid},
        )
    ).mappings().all()
    signouts = [_serialize_signout(dict(row)) for row in rows]
    # Each analysis is signed out on its own: its latest version, in the order of the analyses
    # (a record of no analysis first).
    latest_per_analysis: dict[str | None, dict[str, Any]] = {}
    for signout in signouts:
        latest_per_analysis.setdefault(signout.get("analysis_type"), signout)
    return {
        "family_id": context.family_id,
        "latest": signouts[0] if signouts else None,
        "latest_per_analysis": [
            latest_per_analysis[key] for key in sorted(latest_per_analysis, key=lambda key: (key is not None, key or ""))
        ],
        "signouts": signouts,
        "submissions": await family_submissions(session, context.family_uuid),
    }


async def get_report_signout(
    session: AsyncSession,
    *,
    family_id: str,
    version: int,
    user: CurrentUser,
    project_id: str | None = None,
) -> dict[str, Any]:
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    row = (
        await session.execute(
            text(
                f"""
                SELECT snapshot, {_SIGNOUT_SUMMARY_COLUMNS}
                FROM report_signouts
                WHERE family_id = CAST(:family_uuid AS uuid) AND version = :version
                """
            ),
            {"family_uuid": context.family_uuid, "version": version},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Sign-out version not found")
    record = dict(row)
    # Re-verify the stored content hash against the snapshot on read (tamper-evidence).
    # A mismatch means the immutable snapshot was altered out-of-band; surface it as a
    # non-fatal flag — the record must still be returned so an auditor can inspect it.
    recomputed = canonical_hash(record["snapshot"])
    record["verified"] = recomputed == record["content_hash"]
    if not record["verified"]:
        # Every field names the stored record, never the request: the version is the row's.
        logger.error(
            "report_signout content hash mismatch on read (possible tampering)",
            extra={
                "family_uuid": context.family_uuid,
                "signout_version": record["version"],
                "stored_content_hash": record["content_hash"],
                "recomputed_content_hash": recomputed,
            },
        )
    detail = _serialize_signout(record)
    # The record as stored is the model's JSON; the page renders a signed version from it
    # alone, so the detail says what that record lacks: for any version, not only the latest.
    # A record altered past that shape (its hash mismatch is logged above) cannot be rendered:
    # the read says so, with nothing of what it holds.
    try:
        snapshot = ReportSnapshot.model_validate(record["snapshot"])
    except ValidationError as exc:
        raise HTTPException(status_code=500, detail=_UNREADABLE_RECORD) from exc
    detail["snapshot"] = snapshot
    detail["not_captured"] = snapshot_gaps(snapshot)
    return detail


async def find_report_signout_by_code(
    session: AsyncSession, *, code: str, user: CurrentUser
) -> dict[str, Any]:
    """The signed record a report code names, for a user who may open its family.

    The EPD report refers to the signed record by its code; this finds it again. A string
    that is not a report code (a symbol mistyped, two swapped, a letter a code never holds)
    is refused with 422 and says so: that is read from the string alone. A well-formed code
    that no record has, and one whose record's family is outside the caller's projects or
    has been deleted, all get the same 404, so a code tells nobody whether a record exists
    outside their projects (REQ-SEC-001); the audit row names the hidden one.
    """
    try:
        parsed = parse_report_code(code)
    except ReportCodeError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "report_code_invalid", "message": error_text(exc)},
        ) from exc
    records = await _report_code_records(
        session, version=parsed.version, hash_symbols=parsed.hash_part, code=parsed.code
    )
    if not records:
        raise HTTPException(status_code=404, detail=_UNKNOWN_REPORT_CODE)
    record = records[0]
    family_identifier = record.get("family_identifier")
    if not record.get("family_uuid") or not family_identifier:
        # The family was deleted: its signed history stays, but nobody opens it through it.
        raise HTTPException(status_code=404, detail=_UNKNOWN_REPORT_CODE)
    try:
        context = await build_family_metadata_context(
            session, family_identifier=family_identifier, user=user
        )
    except RecordNotVisible as exc:
        raise RecordNotVisible(exc.kind, _UNKNOWN_REPORT_CODE) from exc
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        raise HTTPException(status_code=404, detail=_UNKNOWN_REPORT_CODE) from exc
    if context.family_uuid != record["family_uuid"]:
        # A family made since under the identifier of a deleted one does not own its record.
        raise HTTPException(status_code=404, detail=_UNKNOWN_REPORT_CODE)
    # The outcome of a version signed again since is no longer the analysis's.
    latest = await latest_signout(session, context.family_uuid, record["analysis_type"])
    return {
        "report_code": parsed.code,
        "family_id": context.family_id,
        "version": record["version"],
        "signed_out_at": record["signed_out_at"],
        "signed_out_by": record["signed_out_by"],
        "content_hash": record["content_hash"],
        "outcome": record["outcome"],
        "superseded_by": latest["version"] if latest and latest["version"] > record["version"] else None,
    }


async def verify_report_signout_chain(
    session: AsyncSession, family_identifier: str
) -> ChainVerification:
    """Re-walk a family's report-signout hash chain AND re-verify each row's content
    hash against its snapshot; report whether the signed-report history is intact.

    Partitioned on the immutable ``family_identifier`` so a family's signed history
    stays verifiable after the family row is deleted (the cascade nulls ``family_id``). A
    family made again under the ID signs on the same chain, its versions numbered on from
    the deleted family's (:func:`_next_version`), so the walk covers both, in version order.
    Every sign-out of the family ID is on it: one without a ``row_hash`` does not verify.
    """
    rows = [
        dict(row)
        for row in (
            await session.execute(
                text(
                    "SELECT version, version::text AS id, content_hash, signed_out_at, "
                    "signed_out_by, family_identifier, snapshot, row_hash, prev_hash "
                    "FROM report_signouts "
                    "WHERE family_identifier = :fident "
                    "ORDER BY version ASC"
                ),
                {"fident": family_identifier},
            )
        )
        .mappings()
        .all()
    ]
    result = verify_chain(rows, _signout_chain_payload)
    if not result.verified:
        return result
    for position, row in enumerate(rows, start=1):
        if canonical_hash(row["snapshot"]) != row["content_hash"]:
            return ChainVerification(
                False,
                position,
                str(row["version"]),
                "content_hash does not match snapshot (snapshot tampered)",
            )
    return result
