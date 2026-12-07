"""The raw-file download ticket stays out of the request log and the audit row.

The download URL carries its single-use ticket as its ``token`` query value
(``routers/raw_file_downloads.py``). uvicorn's access log writes the request line, and the
request middleware writes the query string into the log record and the audit row
(``AUDIT_LOG_QUERY_STRING_MODE``): each masks the ticket. The ticket's own rules (once, its
minter's, unknown when expired) are tested over the real API in
e2e/test_e2e_raw_file_download_tickets.py.
"""

from __future__ import annotations

import logging
from urllib.parse import unquote

import pytest
from starlette.requests import Request

from backend.app.core.coga_logging import RedactQueryTokenFilter
from backend.app.core.config import settings
from backend.app.middleware import request_logging
from backend.app.services import raw_file_download_tickets

TICKET = "synthetic-download-ticket-value"
PATH = "/api/admin/data/files/00000000-0000-4000-8000-000000000001/download"


def _request() -> Request:
    return Request(
        {"type": "http", "method": "GET", "path": PATH, "query_string": f"token={TICKET}".encode(), "headers": []}
    )


@pytest.mark.parametrize("mode", ["keys", "full", "none"])
def test_the_audit_and_log_record_mask_the_ticket(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setattr(settings, "audit_log_query_string_mode", mode)
    request = _request()
    query_string = request_logging._query_string_for_logging(request)
    url = request_logging._request_url_for_logging(request, query_string)
    for recorded in (query_string or "", url):
        assert TICKET not in unquote(recorded)


def test_the_access_log_masks_the_ticket() -> None:
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", f"{PATH}?token={TICKET}", "1.1", 200),
        None,
    )
    RedactQueryTokenFilter().filter(record)
    assert TICKET not in record.getMessage()


def test_a_ticket_is_kept_only_as_its_hash() -> None:
    stored = raw_file_download_tickets._ticket_hash(TICKET)
    assert TICKET not in stored and len(stored) == 64
