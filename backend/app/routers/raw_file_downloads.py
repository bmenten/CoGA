"""Download of a raw import file from Admin → Data → Families, as a native browser download.

Two steps, because the browser streams a multi-GB file to disk only on a navigation, and a
navigation cannot carry the bearer header: the admin's authenticated request mints a
single-use ticket for one file (``POST …/download-link``), and the browser opens the URL it
returns (``GET …/download?token=…``), which takes the ticket instead of the bearer header
(``services/raw_file_download_tickets.py``). Both requests are audited, the download with the
identity of the admin the ticket names; the ticket itself is masked in the log and the audit.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..core.url_path import url_path
from ..dependencies import get_current_admin_user
from ..schemas import RawImportFileDownloadLinkOut
from ..services.access_control import CurrentUser
from ..services.admin_service import get_raw_import_file_record
from ..services.raw_file_download_tickets import mint_download_ticket, redeem_download_ticket
from ..services.raw_import_files_pg import local_file_to_download

router = APIRouter(prefix="/admin/data/files", tags=["admin"])


async def _servable_file(session: AsyncSession, file_id: str) -> tuple[dict[str, Any], str]:
    """The file's record and the real path to serve it from. The recorded path is data: only a
    file inside the folders CoGA reads source files from is served (403 elsewhere, 410 gone)."""
    record = await get_raw_import_file_record(session, file_id=file_id)
    path = await asyncio.to_thread(local_file_to_download, record)
    return record, path


@router.post("/{file_id}/download-link", response_model=RawImportFileDownloadLinkOut)
async def get_raw_import_file_download_link(
    file_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> RawImportFileDownloadLinkOut:
    """A single-use URL, valid for a minute, that downloads the file for this admin."""
    # A file that cannot be served is refused now, not after the browser started a download.
    record, _path = await _servable_file(session, file_id)
    ticket, expires_at = await mint_download_ticket(session, user=user, file_id=record["id"])
    path = url_path("admin", "data", "files", record["id"], "download")
    return RawImportFileDownloadLinkOut(url=f"{path}?{urlencode({'token': ticket})}", expires_at=expires_at)


@router.get("/{file_id}/download")
async def download_raw_import_file(
    request: Request,
    file_id: str,
    token: str = Query(...),
    session: AsyncSession = Depends(get_postgres_session),
) -> FileResponse:
    """Stream the file to a browser navigation carrying a download ticket.

    No bearer dependency: the ticket is the authorisation, minted only for an admin by
    ``get_raw_import_file_download_link`` and redeemed only while that account is still an
    active admin."""
    user = await redeem_download_ticket(session, ticket=token, file_id=file_id)
    # The request's audit row names the admin the ticket was minted for.
    request.state.current_user = user
    record, path = await _servable_file(session, file_id)
    return FileResponse(
        path=path,
        filename=record["file_name"],
        media_type="application/octet-stream",
        headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"},
    )
