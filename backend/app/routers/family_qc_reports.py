"""Access to a family package's rendered sequencing-QC report (NanoPlot / MultiQC).

The report is a large HTML document produced by the analysis pipeline. It is treated
as **untrusted content**: it carries inline scripts and references external CDNs, so it
is never inlined into the application and never served from the application's own
origin without isolation. Two things enforce that:

* the response carries ``Content-Security-Policy: sandbox``, which loads the document
  into an opaque origin — it cannot read the application origin's storage (where the
  session token lives) or call the API as the user;
* the served path is never client-supplied. It comes from the path the import of the
  analysis recorded on the sample and is re-checked for containment inside the package
  folder that analysis's import read, below the authorized import roots, so this endpoint
  cannot be turned into an arbitrary file read, nor into a read of another family's report
  or of another analysis's.

Access is a two-step flow because the SPA authenticates with a bearer token, which a
plain ``<a href>`` navigation cannot carry: the client asks for a link, gets a
short-lived URL scoped to exactly this one report, and opens that.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlencode

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import LOCAL_TOKEN_ALGORITHM, settings
from ..core.family_folders import path_in_family_folder
from ..core.postgres import get_postgres_session
from ..core.url_path import url_path
from ..dependencies import get_current_user
from ..schemas import FamilyQcReportLinkOut
from ..services.access_control import CurrentUser
from ..services.family_analysis_types import ANALYSIS_KEY_MAX_LENGTH
from ..services.family_package_records import analysis_folder
from ..services.family_package_source import local_family_package_folder
from ..services.member_file_access import accessible_member_files
from ..services.metadata_service import get_current_user_by_id
from ..services.stored_values import dict_or_empty


router = APIRouter(prefix="/families", tags=["families"])

# The link is handed straight to a browser navigation, so it must outlive only the
# click that follows it.
QC_REPORT_LINK_TTL = timedelta(minutes=5)

_QC_REPORT_TOKEN_PURPOSE = "qc_report"


def _qc_report_token(family_id: str, sample_id: str, analysis: str, *, user_id: str) -> str:
    """Sign a token that authorises exactly one report fetch for ``user_id``: the sample's
    report of ``analysis``.

    ``purpose`` pins it to this endpoint so a token minted here can never be replayed
    against the ordinary bearer-authenticated API, and ``sub``/``iat`` bind the fetch to
    an active, non-logged-out account for audit attribution.
    """
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "purpose": _QC_REPORT_TOKEN_PURPOSE,
            "sub": user_id,
            "iat": now.timestamp(),
            "family_id": family_id,
            "sample_id": sample_id,
            "analysis": analysis,
            "exp": now + QC_REPORT_LINK_TTL,
        },
        settings.secret_key,
        algorithm=LOCAL_TOKEN_ALGORITHM,
    )


def _verify_qc_report_token(token: str, family_id: str, sample_id: str, analysis: str) -> tuple[str, float]:
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[LOCAL_TOKEN_ALGORITHM],
            options={"verify_iat": False},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=403, detail="QC report link is invalid or expired") from exc
    user_id = payload.get("sub")
    issued_at = payload.get("iat")
    if (
        payload.get("purpose") != _QC_REPORT_TOKEN_PURPOSE
        or payload.get("family_id") != family_id
        or payload.get("sample_id") != sample_id
        or payload.get("analysis") != analysis
        or not isinstance(user_id, str)
        or not user_id
        or not isinstance(issued_at, (int, float))
        or isinstance(issued_at, bool)
    ):
        raise HTTPException(status_code=403, detail="QC report link is invalid or expired")
    return user_id, float(issued_at)


async def _load_qc_report_user(session: AsyncSession, user_id: str, issued_at: float) -> CurrentUser:
    user = await get_current_user_by_id(session, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=403, detail="QC report link is invalid or expired")
    ended = user.sessions_ended_at
    if ended is not None and issued_at < ended.timestamp():
        raise HTTPException(status_code=403, detail="QC report link is invalid or expired")
    return user


class _RecordedReport(NamedTuple):
    """The report path an analysis's import recorded on a sample, relative to the package, and
    that analysis's package folder (``family_package_records``; ``None`` when none is
    recorded). Both are data from the database, checked before use (``_resolve_report_file``)."""

    path: str
    package_folder: str | None = None


def _report_in(analysis_qc: object, package_folder: object) -> _RecordedReport:
    """The report path in the sample's sequencing QC of one analysis (``analysis_qc``), as
    stored (unstripped), with that analysis's package folder; 404 when no path is recorded."""
    report = dict_or_empty(analysis_qc).get("report")
    if not isinstance(report, str) or not report.strip():
        raise HTTPException(status_code=404, detail="No QC report is recorded for this sample")
    return _RecordedReport(report, package_folder if isinstance(package_folder, str) else None)


async def _recorded_report_path(
    session: AsyncSession,
    *,
    family_id: str,
    sample_id: str,
    analysis: str,
    user: CurrentUser,
) -> _RecordedReport:
    """The package-relative report path the import of ``analysis`` recorded on the sample,
    stripped, with that analysis's package folder.

    Read with the family's project-scoped RBAC and the check that the sample is an active
    member of it, in one statement (``accessible_member_files``).
    """
    files = await accessible_member_files(session, family_id, user, "sequencing_qc", [sample_id])
    sequencing_qc = dict_or_empty(files.require_member(sample_id))
    report = _report_in(sequencing_qc.get(analysis), analysis_folder(files.package_records, analysis))
    return _RecordedReport(report.path.strip(), report.package_folder)


def _resolve_report_file(relative_path: str, package_folder: object) -> Path:
    """The file the recorded relative path names in the package folder of the analysis whose
    import recorded it, ``package_folder``, when that lies below an import root
    (``local_family_package_folder``: a package on a mounted share or bucket is read where it
    lies); 404 otherwise.

    Nowhere else is looked: a report that is gone from its analysis's package is missing,
    never looked for in the family's folders, which could hold another analysis's report of
    the same name (the long-read package's ``qc/multiqc_report.html`` opened as the
    short-read analysis's).

    The path comes back from ``samples.metadata`` as data: an edited row can hold ``..``
    or an absolute path. It is joined to the folder and normalised as a string, and one
    that leaves the folder is dropped before anything is looked up by it. One that stays
    is kept only when its real path lies inside that folder too, so a symlink (a folder or
    file in it) leads neither into another package nor anywhere else
    (``core/family_folders.py``).
    """
    imported = local_family_package_folder(package_folder)
    if imported is not None:
        path = path_in_family_folder(imported, [imported], relative_path)
        if path is not None and os.path.isfile(path):
            return Path(path)
    raise HTTPException(status_code=404, detail="QC report file is no longer available")


# The analysis whose import recorded the report (samples.metadata.sequencing_qc): a sample
# sequenced short-read and then long-read has a report of each.
_ANALYSIS = Query(..., min_length=1, max_length=ANALYSIS_KEY_MAX_LENGTH)


@router.get("/{family_id}/qc-report/{sample_id}/link", response_model=FamilyQcReportLinkOut)
async def get_family_qc_report_link(
    family_id: str,
    sample_id: str,
    analysis: str = _ANALYSIS,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyQcReportLinkOut:
    """Short-lived URL for the sample's QC report of ``analysis``, for the client to open in a
    new tab."""
    report = await _recorded_report_path(
        session, family_id=family_id, sample_id=sample_id, analysis=analysis, user=user
    )
    relative_path = report.path
    expires_at = datetime.now(timezone.utc) + QC_REPORT_LINK_TTL
    # Confirm the file is there before handing out a link that would 404 on click; the file
    # system is read in a worker thread.
    await asyncio.to_thread(_resolve_report_file, relative_path, report.package_folder)
    token = _qc_report_token(family_id, sample_id, analysis, user_id=str(user.id))
    # Each ID one encoded segment: an ID may hold `?`, `#`, `%` or `..`.
    path = url_path("families", family_id, "qc-report", sample_id)
    return FamilyQcReportLinkOut(
        url=f"{path}?{urlencode({'analysis': analysis, 'token': token})}",
        expires_at=expires_at,
        filename=Path(relative_path).name,
    )


@router.get("/{family_id}/qc-report/{sample_id}")
async def get_family_qc_report(
    request: Request,
    family_id: str,
    sample_id: str,
    token: str = Query(...),
    analysis: str = _ANALYSIS,
    session: AsyncSession = Depends(get_postgres_session),
):
    """Serve the QC report to a browser navigation carrying a user-bound link token.

    No bearer dependency: a top-level navigation cannot attach one. The link token identifies
    the signed-in account, whose active status, logout cutoff, project visibility, and active
    sample membership are re-verified before serving; ``request.state.current_user`` attributes
    the download in ``audit_log_events``.
    """
    user_id, issued_at = _verify_qc_report_token(token, family_id, sample_id, analysis)
    user = await _load_qc_report_user(session, user_id, issued_at)
    request.state.current_user = user
    report = await _recorded_report_path(
        session, family_id=family_id, sample_id=sample_id, analysis=analysis, user=user
    )
    relative_path = report.path
    path = await asyncio.to_thread(_resolve_report_file, relative_path, report.package_folder)
    return FileResponse(
        path,
        media_type="text/html",
        headers={
            # Opaque origin: the report's own scripts render, but they cannot reach the
            # application origin's storage or call the API as the signed-in user.
            "Content-Security-Policy": "sandbox allow-scripts allow-popups",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "private, no-store",
        },
    )
