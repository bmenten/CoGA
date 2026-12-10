import asyncio
import json
import logging
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import DBAPIError
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.coga_logging import JsonLogFormatter
from app.core.config import settings
from app.middleware import request_logging as rl
from app.middleware.request_logging import (
    _derive_db_update,
    _parse_request_body,
    _query_string_for_logging,
    _request_url_for_logging,
    _sanitize_for_logging,
)
from app.services import audit_log_pg, event_pipeline
from app.services.audit_log_pg import AUDIT_PIPELINE_NAME, log_model_update
from app.services.event_pipeline import dropped_event_count


def _build_request(method: str, path: str, *, path_params: dict | None = None) -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "scheme": "http",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
        "http_version": "1.1",
        "path_params": path_params or {},
    }
    return Request(scope)


def test_log_model_update_sorts_fields() -> None:
    update = log_model_update(
        entity="projects",
        entity_id="a1b2",
        update_type="update",
        update_fields=["description", "name"],
    )
    assert update == {
        "dbEntity": "projects",
        "entityId": "a1b2",
        "updateType": "update",
        "updateFields": ["description", "name"],
    }


def test_the_request_audit_and_the_ui_events_mask_one_list_of_keys() -> None:
    # Both read the one list of secret-looking keys in coga_logging, so neither can
    # come to mask less than the other.
    from app.core import coga_logging
    from app.routers import ui_events

    assert not hasattr(rl, "_SENSITIVE_PREFIXES") and not hasattr(ui_events, "_SENSITIVE_PREFIXES")
    for key in ("Password", "secret_value", "TOKEN", "ticket", "authorization", "api_key_id", "access_key"):
        assert coga_logging.is_sensitive_key(key)
        assert _sanitize_for_logging({key: "value"}) == {key: "***"}
        assert ui_events._sanitize_detail({key: "value"}) == {key: "***"}
    assert not coga_logging.is_sensitive_key("family_id")
    assert _sanitize_for_logging({"family_id": "F1"}) == {"family_id": "F1"}


def test_sanitize_for_logging_masks_sensitive_keys_recursively() -> None:
    payload = {
        "email": "a@example.com",
        "password": "abc",
        "profile": {"api_key": "secret", "tokenValue": "123", "first_name": "A"},
        "nested": [{"authorizationHeader": "x"}, {"ok": "yes"}],
    }
    sanitized = _sanitize_for_logging(payload)
    assert sanitized["password"] == "***"
    assert sanitized["profile"]["api_key"] == "***"
    assert sanitized["profile"]["tokenValue"] == "***"
    assert sanitized["profile"]["first_name"] == "A"
    assert sanitized["nested"][0]["authorizationHeader"] == "***"


def _request_with_content_type(content_type: str) -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/auth/token",
        "scheme": "http",
        "query_string": b"",
        "headers": [(b"content-type", content_type.encode())],
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
        "http_version": "1.1",
        "path_params": {},
    }
    return Request(scope)


def test_parse_request_body_masks_form_urlencoded_password() -> None:
    # The OAuth2 password flow posts application/x-www-form-urlencoded,
    # which never parses as JSON. The parsed body must mask the password and must
    # not contain the plaintext anywhere before it is persisted to the audit DB.
    request = _request_with_content_type("application/x-www-form-urlencoded")
    body = b"grant_type=password&username=viewer%40example.com&password=hunter2"

    parsed = _parse_request_body(request, body)

    assert parsed == {
        "grant_type": "password",
        "username": "viewer@example.com",
        "password": "***",
    }
    assert "hunter2" not in json.dumps(parsed)


def test_parse_request_body_handles_mixed_case_content_type() -> None:
    form_req = _request_with_content_type("Application/X-WWW-Form-Urlencoded; Charset=UTF-8")
    assert _parse_request_body(form_req, b"username=u&password=hunter2") == {
        "username": "u",
        "password": "***",
    }
    upload_req = _request_with_content_type("Multipart/Form-Data; boundary=x")
    assert _parse_request_body(upload_req, b"12345") == {
        "_content_type": "Multipart/Form-Data; boundary=x",
        "_bytes": 5,
    }


def test_parse_request_body_drops_unparseable_body() -> None:
    # A non-JSON, non-form body must not be persisted verbatim (it could carry
    # secrets we cannot key-mask); it degrades to a safe placeholder.
    request = _request_with_content_type("text/plain")
    body = b"password=hunter2 leaked as raw text"

    parsed = _parse_request_body(request, body)

    assert parsed == {
        "_captured": False,
        "_reason": "unparsed_body",
        "_content_type": "text/plain",
        "_bytes": len(body),
    }
    assert "hunter2" not in json.dumps(parsed)


def test_parse_request_body_still_masks_json_bodies() -> None:
    request = _request_with_content_type("application/json")
    body = json.dumps({"email": "a@example.com", "password": "hunter2"}).encode()

    parsed = _parse_request_body(request, body)

    assert parsed == {"email": "a@example.com", "password": "***"}


def test_derive_db_update_for_patch_request() -> None:
    request = _build_request(
        "PATCH",
        "/families/demo_family/small-variant-tags/review",
        path_params={"family_id": "demo_family", "tag_key": "review"},
    )
    update = _derive_db_update(request, {"label": "Needs review", "color": "#112233"})
    assert update is not None
    assert update["dbEntity"] == "families"
    assert update["entityId"] == "demo_family"
    assert update["updateType"] == "update"
    assert update["updateFields"] == ["color", "label"]


def test_derive_db_update_strips_api_mount_prefix() -> None:
    # Deployed routes are mounted under ``/api`` — the derived entity must be the real
    # collection ("families"), not the "api" mount segment.
    request = _build_request(
        "POST",
        "/api/families/demo_family/notes",
        path_params={"family_id": "demo_family"},
    )
    update = _derive_db_update(request, {"text": "hi"})
    assert update is not None
    assert update["dbEntity"] == "families"
    assert update["entityId"] == "demo_family"
    assert update["updateType"] == "create"


def test_derive_db_update_ignores_bare_api_prefix() -> None:
    # A request to the mount root alone has no entity once the prefix is stripped.
    request = _build_request("DELETE", "/api")
    assert _derive_db_update(request, None) is None


class _ProjectChange(BaseModel):
    name: str | None = None
    description: str | None = None


class _SampleChange(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    sample: str | None = Field(default=None, alias="sampleId")
    status: str | None = Field(default=None, alias="clinicalStatus")


class _AliasOnly(BaseModel):
    sample: str | None = Field(default=None, alias="sampleId")


class _TakesExtraKeys(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str | None = None


def _audited_update_fields(monkeypatch, method: str, path: str, body: dict) -> list[str] | None:
    """The ``updateFields`` the request's audit row lists, through an app with the middleware,
    so that the route is matched as the API matches it."""
    captured: list = []

    async def _fake_write(payload):
        captured.append(payload)

    monkeypatch.setattr(rl, "write_audit_log_event", _fake_write)
    app = FastAPI()
    app.middleware("http")(rl.log_request_response)

    @app.put("/api/projects/{project_id}")
    async def change(project_id: str, payload: _ProjectChange) -> dict:
        return {}

    @app.put("/api/projects/{project_id}/optional")
    async def change_optionally(project_id: str, payload: _ProjectChange | None = None) -> dict:
        return {}

    @app.post("/api/projects/{project_id}/both")
    async def change_both(project_id: str, project: _ProjectChange, sample: _SampleChange) -> dict:
        return {}

    @app.patch("/api/samples/{sample_id}")
    async def change_sample(sample_id: str, payload: _SampleChange) -> dict:
        return {}

    @app.patch("/api/samples/{sample_id}/alias-only")
    async def change_sample_by_alias(sample_id: str, payload: _AliasOnly) -> dict:
        return {}

    @app.patch("/api/projects/{project_id}/open")
    async def change_openly(project_id: str, payload: _TakesExtraKeys) -> dict:
        return {}

    @app.post("/api/projects/{project_id}/mapping")
    async def change_by_mapping(project_id: str, payload: dict) -> dict:
        return {}

    @app.post("/api/projects/{project_id}/raw")
    async def change_by_request(project_id: str, request: Request) -> dict:
        return {}

    with TestClient(app) as client:
        response = client.request(method, path, json=body)
    assert response.status_code == 200, response.text
    (row,) = captured
    # The body is recorded whole, the keys the model ignores included.
    assert row.request_body == body
    return row.db_update.get("updateFields")


@pytest.mark.parametrize(
    ("method", "path", "body", "listed"),
    [
        # "note" is not listed: a key ProjectChange ignores, which changes nothing.
        ("PUT", "/api/projects/p1", {"name": "n", "note": "x"}, ["name"]),
        ("PUT", "/api/projects/p1/optional", {"description": "d", "note": "x"}, ["description"]),
        # Several body models: the body's keys are the parameters'.
        ("POST", "/api/projects/p1/both", {"project": {}, "sample": {}, "note": "x"}, ["project", "sample"]),
        # A model that reads fields by name and by alias; one that reads the alias only.
        (
            "PATCH",
            "/api/samples/S1",
            {"sampleId": "S1", "status": "affected", "note": "x"},
            ["sampleId", "status"],
        ),
        ("PATCH", "/api/samples/S1/alias-only", {"sampleId": "S1", "sample": "S2"}, ["sampleId"]),
        # Every key is read: a model that takes extra keys, a dict, the request itself.
        ("PATCH", "/api/projects/p1/open", {"name": "n", "note": "x"}, ["name", "note"]),
        ("POST", "/api/projects/p1/mapping", {"a": 1, "b": 2}, ["a", "b"]),
        ("POST", "/api/projects/p1/raw", {"a": 1, "b": 2}, ["a", "b"]),
        # Only keys the model ignores: the request changes no field.
        ("PUT", "/api/projects/p1", {"note": "x"}, None),
    ],
    ids=["model", "optional-model", "two-models", "by-name-and-alias", "alias-only", "extra-allowed", "dict", "request", "ignored-only"],
)
def test_the_audit_lists_only_the_body_fields_the_route_reads(monkeypatch, method, path, body, listed) -> None:
    assert _audited_update_fields(monkeypatch, method, path, body) == listed


def _get_with_query(query_string: bytes) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/families/demo_family",
            "scheme": "http",
            "query_string": query_string,
            "headers": [],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
            "http_version": "1.1",
        }
    )


def test_query_string_for_logging_omits_values_by_default(monkeypatch) -> None:
    monkeypatch.setattr(settings, "audit_log_query_string_mode", "none")
    request = _get_with_query(b"family_id=F1&start=1&end=2")

    assert _query_string_for_logging(request) is None
    assert _request_url_for_logging(request, _query_string_for_logging(request)) == "/families/demo_family"


def test_query_string_for_logging_can_keep_keys_only(monkeypatch) -> None:
    monkeypatch.setattr(settings, "audit_log_query_string_mode", "keys")
    request = _get_with_query(b"family_id=F1&start=1&end=2")

    assert _query_string_for_logging(request) == "end&family_id&start"


def test_query_string_for_logging_sanitizes_sensitive_values(monkeypatch) -> None:
    monkeypatch.setattr(settings, "audit_log_query_string_mode", "sanitized")
    request = _get_with_query(b"family_id=F1&sample=S1&start=1")

    assert _query_string_for_logging(request) == "family_id=%2A%2A%2A&sample=%2A%2A%2A&start=1"
    # A secret-like key is masked as in a body, and a long value is cut short.
    secrets_and_notes = _get_with_query(b"Password=hunter2&api_key=k1&note=" + b"x" * 200)
    assert _query_string_for_logging(secrets_and_notes) == (
        "Password=%2A%2A%2A&api_key=%2A%2A%2A&note=" + "x" * 125 + "..."
    )
    # A query string of separators alone records none.
    assert _query_string_for_logging(_get_with_query(b"&&")) is None


def test_a_ui_event_batch_is_audited_as_a_count_and_its_events_are_not_copied() -> None:
    # The events are stored, masked, in ui_events: the audit row of the request holds how many
    # there were and how big the body was, never their content, however large the batch.
    events = [{"event_type": "click", "label": "secret-label", "path": "/families/PROBAND"}] * 400
    body = json.dumps({"events": events}).encode()
    assert len(body) > 25_000
    request = _request_with_content_type("application/json")
    request.scope["path"] = "/api/ui-events"
    parsed = _parse_request_body(request, body)
    assert parsed == {"_stored_by_route": True, "events": 400, "_bytes": len(body)}
    assert "secret-label" not in json.dumps(parsed)


def test_an_unreadable_ui_event_body_stays_a_fail_closed_placeholder() -> None:
    request = _request_with_content_type("application/json")
    request.scope["path"] = "/api/ui-events"
    parsed = _parse_request_body(request, b"not json")
    assert parsed["_captured"] is False


def test_another_route_with_an_events_list_is_recorded_as_before() -> None:
    parsed = _parse_request_body(_request_with_content_type("application/json"), b'{"events": [1]}')
    assert parsed == {"events": [1]}


@pytest.mark.parametrize(
    ("content_type", "body", "recorded"),
    [
        (
            "multipart/form-data; boundary=x",
            b"--x\r\nContent-Disposition: form-data; name=file\r\n\r\nPROBAND\t1\t100\r\n--x--",
            {"_content_type": "multipart/form-data; boundary=x"},
        ),
        ("application/octet-stream", b"\x00\x01BAM", {"_content_type": "application/octet-stream"}),
        ("application/json", b'{"note": "' + b"x" * 25_000 + b'"}', {"_truncated": True}),
    ],
    ids=["an-upload", "a-binary-payload", "an-oversized-body"],
)
def test_an_upload_or_an_oversized_body_is_recorded_by_its_size_only(content_type, body, recorded) -> None:
    # An upload's file and an oversized body never reach the audit row: only how big they were.
    parsed = _parse_request_body(_request_with_content_type(content_type), body)
    assert parsed == {**recorded, "_bytes": len(body)}


@pytest.mark.parametrize(
    ("headers", "recorded"),
    [
        ([(b"content-type", b"multipart/form-data; boundary=x"), (b"content-length", b"10")], {"_captured": False, "_reason": "stream_or_large_body"}),
        ([(b"content-type", b"Multipart/Form-Data; boundary=x"), (b"content-length", b"10")], {"_captured": False, "_reason": "stream_or_large_body"}),
        ([(b"content-type", b"application/json"), (b"content-length", b"100001")], {"_captured": False, "_reason": "stream_or_large_body"}),
        ([(b"content-type", b"application/json"), (b"transfer-encoding", b"chunked")], {"_captured": False, "_reason": "stream_or_large_body"}),
        ([(b"content-type", b"application/json"), (b"content-length", b"not-a-number")], {"_captured": False, "_reason": "stream_or_large_body"}),
    ],
    ids=["an-upload", "mixed-case-upload", "a-body-announced-too-large", "chunked-body", "an-unreadable-length"],
)
def test_the_middleware_reads_no_upload_and_no_body_announced_too_large(monkeypatch, headers, recorded) -> None:
    captured: list = []

    async def _fake_write(payload):
        captured.append(payload)

    async def call_next(_request):
        return JSONResponse({"ok": True})

    monkeypatch.setattr(rl, "write_audit_log_event", _fake_write)
    request = _json_post("/api/families/F1/notes", b'{"note": "PROBAND"}')
    request.scope["headers"] = headers

    asyncio.run(rl.log_request_response(request, call_next))

    assert captured[-1].request_body == recorded


def test_referer_query_secrets_and_invalid_response_content_length(monkeypatch) -> None:
    captured: list = []

    async def _fake_write(payload):
        captured.append(payload)

    async def call_next(_request):
        return JSONResponse({"ok": True}, headers={"content-length": "invalid"})

    monkeypatch.setattr(rl, "write_audit_log_event", _fake_write)
    monkeypatch.setattr(settings, "audit_log_query_string_mode", "sanitized")
    request = _build_request("GET", "/api/families/F1")
    request.scope["headers"] = [
        (b"referer", b"https://coga.example/api/families/F1/qc-report/S1?token=secret-jwt&family_id=FAM1&tab=qc")
    ]

    response = asyncio.run(rl.log_request_response(request, call_next))

    assert response.status_code == 200
    assert captured[-1].referer is not None
    assert "secret-jwt" not in captured[-1].referer
    assert "FAM1" not in captured[-1].referer
    assert "tab=qc" in captured[-1].referer


def test_request_body_excluded_from_stdout_log_but_kept_in_audit(monkeypatch) -> None:
    # The clinical request body must NOT reach the stdout application log, but
    # must still be persisted to the access-controlled audit DB.
    captured_audit: list = []

    async def _fake_write(payload):
        captured_audit.append(payload)

    monkeypatch.setattr(rl, "write_audit_log_event", _fake_write)

    class _Capture(logging.Handler):
        def __init__(self) -> None:
            super().__init__()
            self.lines: list[dict] = []
            self.setFormatter(JsonLogFormatter())

        def emit(self, record: logging.LogRecord) -> None:
            self.lines.append(json.loads(self.format(record)))

    handler = _Capture()
    rl.logger._logger.addHandler(handler)
    previous_level = rl.logger._logger.level
    rl.logger._logger.setLevel(logging.INFO)
    try:
        body = json.dumps({"patient_name": "Jane Doe", "hpo": ["HP:0001250"]}).encode()
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/families/F1/notes",
            "scheme": "http",
            "query_string": b"",
            "http_version": "1.1",
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
            "path_params": {"family_id": "F1"},
        }
        sent = {"done": False}

        async def receive():
            if not sent["done"]:
                sent["done"] = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        async def call_next(_request):
            return JSONResponse({"ok": True})

        asyncio.run(rl.log_request_response(Request(scope, receive), call_next))
    finally:
        rl.logger._logger.removeHandler(handler)
        rl.logger._logger.setLevel(previous_level)

    assert handler.lines, "expected a stdout log line"
    line = handler.lines[-1]
    # The clinical body and its values must be absent from the stdout log payload.
    assert "requestBody" not in line
    assert "Jane Doe" not in json.dumps(line)
    # Non-PHI request metadata is still logged.
    assert "httpRequest" in line

    # The audit DB still receives the full request body.
    assert captured_audit, "expected an audit-log payload"
    assert captured_audit[-1].request_body == {
        "patient_name": "Jane Doe",
        "hpo": ["HP:0001250"],
    }


def _json_post(path: str, body: bytes) -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "scheme": "http",
        "query_string": b"",
        "http_version": "1.1",
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
        ],
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
        "path_params": {},
    }
    sent = {"done": False}

    async def receive():
        if not sent["done"]:
            sent["done"] = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    return Request(scope, receive)


def _insert_error_quoting_the_row() -> DBAPIError:
    # The error of a failed INSERT quotes its statement and the row it could not write
    # (SQLAlchemy appends the parameters, the request body among them).
    class _AsyncpgError(Exception):
        pass

    class _AdaptedError(Exception):
        sqlstate = "22P05"

    orig = _AdaptedError("unsupported Unicode escape sequence")
    orig.__cause__ = _AsyncpgError("unsupported Unicode escape sequence")
    failure = DBAPIError(
        "INSERT INTO audit_log_events ...", {"request_body": '{"patient_name": "Jane Doe"}'}, orig
    )
    assert "INSERT INTO" in str(failure) and "[parameters:" in str(failure)
    return failure


def _post_a_note(monkeypatch, caplog) -> tuple[int, list[str]]:
    async def call_next(_request):
        return JSONResponse({"ok": True})

    monkeypatch.setattr(event_pipeline, "_dropped_counts", {})
    caplog.set_level(logging.WARNING)
    body = json.dumps({"patient_name": "Jane Doe"}).encode()
    response = asyncio.run(rl.log_request_response(_json_post("/api/families/F1/notes", body), call_next))
    return response.status_code, [record.getMessage() for record in caplog.records]


def _assert_lost_row_recorded(messages: list[str], reason: str) -> None:
    # Counted for the alert on coga_audit_events_not_persisted_total, and logged once with its
    # payload, from which the row can be restored (TF-13 S-5). The error is named by its kind,
    # never by its text, which quotes the statement and the row.
    assert dropped_event_count(AUDIT_PIPELINE_NAME) == 1
    lost = [message for message in messages if "event not persisted" in message]
    assert len(lost) == 1, messages
    assert lost[0].startswith(
        f"Audit pipeline audit_log: event not persisted ({reason}: "
        "DBAPIError (_AsyncpgError, SQLSTATE 22P05)); dropped_total=1 "
        "payload=AuditLogEventPayload(method='POST', path='/api/families/F1/notes', status_code=200,"
    )
    assert "request_body={'patient_name': 'Jane Doe'}" in lost[0]
    assert not [m for m in messages if "INSERT INTO" in m or "[parameters:" in m]


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_a_failed_synchronous_audit_write_is_counted_and_logged_with_its_row(
    mode, monkeypatch, caplog
) -> None:
    # AUDIT_LOG_MODE=sync writes the row as its request ends, and so does async while no
    # worker runs (before the lifespan starts it, after shutdown, under an in-process
    # client). A failed write there is recorded as one the worker could not store: counted,
    # and logged with its row.
    failure = _insert_error_quoting_the_row()

    async def _failing_batch(_payloads):
        raise failure

    monkeypatch.setattr(settings, "audit_log_mode", mode)
    monkeypatch.setattr(audit_log_pg, "_audit_log_queue", None)
    monkeypatch.setattr(audit_log_pg, "_write_audit_log_batch", _failing_batch)

    status, messages = _post_a_note(monkeypatch, caplog)

    assert status == 200  # a lost audit row never fails the request
    _assert_lost_row_recorded(messages, "synchronous write failed")


def test_an_audit_write_that_raises_is_recorded_and_never_fails_the_request(
    monkeypatch, caplog
) -> None:
    # write_audit_log_event records a failed write itself. Should it raise all the same, the
    # middleware's guard records the lost row the same way.
    failure = _insert_error_quoting_the_row()

    async def _raising_write(_payload):
        raise failure

    monkeypatch.setattr(rl, "write_audit_log_event", _raising_write)

    status, messages = _post_a_note(monkeypatch, caplog)

    assert status == 200
    _assert_lost_row_recorded(messages, "audit write raised")


def test_an_unhandled_error_is_logged_by_kind_and_frames_not_by_its_text(monkeypatch, caplog) -> None:
    # A failed statement's text quotes its SQL and parameters, here a value from the request
    # body. The 500 line names the error, its route and its frames, never that text, and only
    # the audit row keeps the text.
    class _AsyncpgError(Exception):
        pass

    class _AdaptedError(Exception):
        sqlstate = "22021"

    orig = _AdaptedError('invalid byte sequence for encoding "UTF8": 0x00')
    orig.__cause__ = _AsyncpgError('invalid byte sequence for encoding "UTF8": 0x00')
    failure = DBAPIError("UPDATE notes SET text = $1 WHERE family_id = $2", ("Jane Doe", "F1"), orig)
    captured_audit: list = []

    async def _fake_write(payload):
        captured_audit.append(payload)

    async def call_next(request):
        request.scope["route"] = types.SimpleNamespace(path="/api/families/{family_id}/notes")
        raise failure

    monkeypatch.setattr(rl, "write_audit_log_event", _fake_write)
    caplog.set_level(logging.INFO, logger=rl.logger._logger.name)
    body = json.dumps({"text": "Jane Doe"}).encode()

    with pytest.raises(DBAPIError):
        asyncio.run(rl.log_request_response(_json_post("/api/families/F1/notes", body), call_next))

    errors = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1
    line = json.loads(JsonLogFormatter().format(errors[0]))
    assert line["message"] == "Unhandled server error: DBAPIError (_AsyncpgError, SQLSTATE 22021)"
    assert line["httpRequest"]["status"] == 500
    assert line["detail"]["route"] == "/api/families/{family_id}/notes"
    assert line["traceback"].startswith("Traceback (most recent call last):\n")
    assert ", in call_next\n" in line["traceback"]
    assert line["traceback"].endswith("\nDBAPIError (_AsyncpgError, SQLSTATE 22021)")
    assert "Jane Doe" not in json.dumps(line)
    # The access-controlled audit row keeps the error's full text, the body beside it.
    assert captured_audit[-1].status_code == 500
    assert captured_audit[-1].error == str(failure)
    assert "Jane Doe" in captured_audit[-1].error


def test_a_server_error_response_is_logged_with_its_route(monkeypatch, caplog) -> None:
    # A route that answers 5xx itself raised nothing: the line names the route, no traceback.
    async def _fake_write(_payload):
        return None

    async def call_next(request):
        request.scope["route"] = types.SimpleNamespace(path="/api/monarch/semsim")
        return JSONResponse({"detail": "Monarch is unavailable"}, status_code=503)

    monkeypatch.setattr(rl, "write_audit_log_event", _fake_write)
    caplog.set_level(logging.INFO, logger=rl.logger._logger.name)

    response = asyncio.run(rl.log_request_response(_build_request("GET", "/api/monarch/semsim"), call_next))

    assert response.status_code == 503
    errors = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1
    line = json.loads(JsonLogFormatter().format(errors[0]))
    assert line["message"] == "Unhandled server error"
    assert line["detail"]["route"] == "/api/monarch/semsim"
    assert "traceback" not in line


def test_a_row_that_cannot_be_built_is_still_counted(monkeypatch, caplog) -> None:
    # The row carries the text of the exception that failed the request. If that text cannot
    # be read, the row is lost before any write: the guard counts it all the same, and the
    # request's own exception still propagates.
    class _Unprintable(Exception):
        def __str__(self) -> str:
            raise RuntimeError("no text")

    written: list = []

    async def _write(payload):
        written.append(payload)

    async def call_next(_request):
        raise _Unprintable()

    monkeypatch.setattr(rl, "write_audit_log_event", _write)
    monkeypatch.setattr(event_pipeline, "_dropped_counts", {})
    caplog.set_level(logging.WARNING)

    with pytest.raises(_Unprintable):
        asyncio.run(rl.log_request_response(_json_post("/api/families/F1/notes", b"{}"), call_next))

    assert written == []
    assert dropped_event_count(AUDIT_PIPELINE_NAME) == 1
    assert [r.getMessage() for r in caplog.records if "event not persisted" in r.getMessage()] == [
        "Audit pipeline audit_log: event not persisted (audit write raised: RuntimeError); "
        "dropped_total=1 payload=None"
    ]
