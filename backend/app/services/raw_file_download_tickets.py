"""Single-use download tickets for a raw import file (Admin → Data → Families).

A source file (a WGS VCF, a BED track) can be many gigabytes, so the browser saves it
natively, streaming it to disk, by a navigation; a navigation cannot carry the bearer header.
An admin's authenticated request therefore mints a ticket for one file, and the download URL
carries it as its ``token`` query value, which the request log and the audit row mask
(``core/coga_logging.redact_query_tokens``, ``middleware/request_logging``). A ticket is:

* random (``secrets.token_urlsafe``, 256 bits) and kept only as its SHA-256
  (``raw_file_download_tickets``);
* bound to the admin who minted it and to that one file;
* valid for ``TICKET_TTL_SECONDS`` and consumed on its first use, in one statement
  (``DELETE … RETURNING``), so of two requests with it one finds it;
* redeemed only for an account that is still active, still an admin and has not signed out
  since it was minted.

A ticket that is unknown, used, expired, for another file or of an account that may no longer
download answers exactly like an unknown file.
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import secrets

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import canonical_uuid
from .access_control import CurrentUser, is_admin_user
from .metadata_service import get_current_user_by_id

# The URL is handed straight to a browser navigation: it must outlive only the click.
TICKET_TTL_SECONDS = 60


def _unknown_file() -> HTTPException:
    """The answer to any ticket that does not admit its request: the unknown file's."""
    return HTTPException(status_code=404, detail="File not found")


def _ticket_hash(ticket: str) -> str:
    return hashlib.sha256(ticket.encode("utf-8")).hexdigest()


async def mint_download_ticket(
    session: AsyncSession, *, user: CurrentUser, file_id: str
) -> tuple[str, datetime]:
    """A new ticket for ``user`` to download the raw import file ``file_id`` (a canonical UUID
    read from its record), and when it expires. Removes the expired tickets and commits."""
    ticket = secrets.token_urlsafe(32)
    await session.execute(text("DELETE FROM raw_file_download_tickets WHERE expires_at <= now()"))
    result = await session.execute(
        text(
            """
            INSERT INTO raw_file_download_tickets (
                ticket_hash, user_id, raw_import_file_id, created_at, expires_at
            )
            VALUES (:ticket_hash, CAST(:user_id AS uuid), CAST(:file_id AS uuid),
                    now(), now() + make_interval(secs => :ttl))
            RETURNING expires_at
            """
        ),
        {
            "ticket_hash": _ticket_hash(ticket),
            "user_id": user.id,
            "file_id": file_id,
            "ttl": TICKET_TTL_SECONDS,
        },
    )
    expires_at: datetime = result.scalar_one()
    await session.commit()
    return ticket, expires_at


async def redeem_download_ticket(session: AsyncSession, *, ticket: str, file_id: str) -> CurrentUser:
    """The admin a live ticket for ``file_id`` was minted for, the ticket consumed and committed;
    404 as for an unknown file otherwise."""
    file_uuid = canonical_uuid(file_id)
    if file_uuid is None:
        raise _unknown_file()
    result = await session.execute(
        text(
            """
            DELETE FROM raw_file_download_tickets
            WHERE ticket_hash = :ticket_hash
              AND raw_import_file_id = CAST(:file_id AS uuid)
              AND expires_at > now()
            RETURNING user_id::text AS user_id, created_at
            """
        ),
        {"ticket_hash": _ticket_hash(ticket), "file_id": file_uuid},
    )
    row = result.mappings().first()
    await session.commit()
    if row is None:
        raise _unknown_file()
    user = await get_current_user_by_id(session, row["user_id"])
    if user is None or not _may_download(user, minted_at=row["created_at"]):
        raise _unknown_file()
    return user


def _may_download(user: CurrentUser, *, minted_at: datetime) -> bool:
    """Whether the ticket's account may still download: active, an admin, and not signed out
    since the ticket was minted."""
    signed_out = user.sessions_ended_at is not None and user.sessions_ended_at >= minted_at
    return user.is_active and is_admin_user(user) and not signed_out
