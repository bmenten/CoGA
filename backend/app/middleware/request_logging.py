from __future__ import annotations

import json
import time
from types import UnionType
from typing import Any, Union, get_args, get_origin
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Request, Response
from pydantic import BaseModel

from ..core.coga_logging import CoGALogger, describe_error, describe_traceback, is_sensitive_key
from ..core.config import API_PATH_PREFIX, settings
from ..services.audit_log_pg import (
    AUDIT_PIPELINE_NAME,
    AuditLogEventPayload,
    log_model_update,
    write_audit_log_event,
)
from ..services.event_pipeline import record_unpersisted
from ..services.operational_metrics import record_request

logger = CoGALogger(__name__)

_SENSITIVE_QUERY_KEYS = (
    "family",
    "sample",
    "subject",
    "participant",
    "patient",
    "pedigree",
    "project",
    "token",
    "ticket",
    "auth",
)
_MAX_REQUEST_BODY_BYTES = 25_000
# Methods whose request body is recorded (and whose audit row carries a db_update).
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Bodies never read into the audit row: uploads and binary payloads, recorded by size only.
_UNCAPTURED_CONTENT_TYPES = ("multipart/form-data", "application/octet-stream", "application/pdf")
# Routes whose body is stored by the route itself, so the audit row records its size and the
# count of the list it carries (the key named here) and not the body. The UI-event log
# (``ui_events``, paths masked, detail sanitised) is the record of the events.
_COUNTED_BODY_LISTS = {f"{API_PATH_PREFIX}/ui-events": "events"}


def _sanitize_for_logging(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if is_sensitive_key(key_text):
                sanitized[key_text] = "***"
            else:
                sanitized[key_text] = _sanitize_for_logging(item)
        return sanitized
    if isinstance(value, list):
        return [_sanitize_for_logging(item) for item in value]
    return value


def _sanitize_query_param(key: str, value: str) -> str:
    lowered = key.lower()
    if is_sensitive_key(key):
        return "***"
    if any(token in lowered for token in _SENSITIVE_QUERY_KEYS):
        return "***"
    if len(value) > 128:
        return value[:125] + "..."
    return value


def _sanitize_query_string(raw_query: str) -> str | None:
    if not raw_query:
        return None

    mode = settings.audit_log_query_string_mode
    if mode == "none":
        return None

    query_items = parse_qsl(raw_query, keep_blank_values=True)
    if not query_items:
        return None

    if mode == "keys":
        keys = sorted({key for key, _value in query_items if key})
        return "&".join(keys) or None

    sanitized_items = [
        (key, _sanitize_query_param(key, value))
        for key, value in query_items
    ]
    return urlencode(sanitized_items) or None


def _query_string_for_logging(request: Request) -> str | None:
    return _sanitize_query_string(request.url.query)


def _sanitize_referer(raw_referer: str | None) -> str | None:
    if not raw_referer:
        return None
    parts = urlsplit(raw_referer)
    if not parts.query:
        return raw_referer
    sanitized_query = _sanitize_query_string(parts.query) or ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path, sanitized_query, ""))


def _request_url_for_logging(request: Request, query_string: str | None) -> str:
    # ``query_string`` is the already-sanitized one (``_query_string_for_logging``).
    if not query_string:
        return request.url.path
    return f"{request.url.path}?{query_string}"


def _parse_request_body(request: Request, body_bytes: bytes) -> Any | None:
    if not body_bytes:
        return None

    content_type = request.headers.get("content-type", "")
    lowered_content_type = content_type.lower()
    if any(marker in lowered_content_type for marker in _UNCAPTURED_CONTENT_TYPES):
        return {"_content_type": content_type, "_bytes": len(body_bytes)}

    counted_list = _COUNTED_BODY_LISTS.get(request.url.path)
    if counted_list is not None:
        try:
            parsed_body = json.loads(body_bytes.decode("utf-8"))
            items = parsed_body[counted_list] if isinstance(parsed_body, dict) else None
        except Exception:  # noqa: BLE001 - an unreadable body falls through to the fail-closed paths below
            items = None
        if isinstance(items, list):
            return {"_stored_by_route": True, counted_list: len(items), "_bytes": len(body_bytes)}

    if len(body_bytes) > _MAX_REQUEST_BODY_BYTES:
        return {"_truncated": True, "_bytes": len(body_bytes)}

    # Form-encoded bodies (e.g. the OAuth2 password flow at ``/api/auth/token``) never
    # parse as JSON. Without explicit handling they fall through to the raw decode below
    # and persist ``username=...&password=<PLAINTEXT>`` verbatim to the audit DB. Parse
    # them and run through the same sensitive-key mask applied to JSON bodies.
    if "application/x-www-form-urlencoded" in lowered_content_type:
        try:
            form_items = parse_qsl(body_bytes.decode("utf-8"), keep_blank_values=True)
        except Exception:  # noqa: BLE001 - an unparseable form body is recorded as a placeholder
            return {"_captured": False, "_reason": "unparsed_body", "_bytes": len(body_bytes)}
        return _sanitize_for_logging({key: value for key, value in form_items})

    try:
        parsed = json.loads(body_bytes.decode("utf-8"))
    except Exception:  # noqa: BLE001 - fail closed: record a placeholder, never the raw bytes
        # Unknown/unparseable body: do not persist raw bytes, which may carry
        # credentials or other secrets we cannot key-mask. Record a placeholder
        # instead so the audit trail stays useful without leaking (fail closed).
        return {
            "_captured": False,
            "_reason": "unparsed_body",
            "_content_type": content_type or None,
            "_bytes": len(body_bytes),
        }
    return _sanitize_for_logging(parsed)


def _should_capture_body(request: Request) -> bool:
    if request.method.upper() not in _MUTATING_METHODS:
        return False
    content_type = request.headers.get("content-type", "").lower()
    if any(marker in content_type for marker in _UNCAPTURED_CONTENT_TYPES):
        return False
    if "transfer-encoding" in request.headers:
        return False
    raw_length = request.headers.get("content-length")
    if raw_length is None:
        return False
    try:
        content_length = int(raw_length)
    except ValueError:
        return False
    return 0 <= content_length <= _MAX_REQUEST_BODY_BYTES * 4


def _has_uncaptured_mutating_body(request: Request) -> bool:
    if request.method.upper() not in _MUTATING_METHODS:
        return False
    return (
        "transfer-encoding" in request.headers
        or "content-type" in request.headers
        or "content-length" in request.headers
    )


def _get_request_user(request: Request) -> dict[str, str | None] | None:
    user = getattr(request.state, "current_user", None)
    if user is None:
        return None
    return {
        "id": str(getattr(user, "id", "")) or None,
        "email": str(getattr(user, "email", "")) or None,
        "role": str(getattr(user, "role", "")) or None,
    }


def _body_model(route: Any) -> type[BaseModel] | None:
    """The Pydantic model the matched route reads its JSON body into: its one body parameter's
    model (an optional one's too), or the model FastAPI builds for several body parameters or
    an embedded one, whose fields are the parameters. None for a route without such a model:
    one that reads a dict, a scalar or the request itself, and for no matched route."""
    body_field = getattr(route, "body_field", None)
    annotation = getattr(getattr(body_field, "field_info", None), "annotation", None)
    if get_origin(annotation) in (Union, UnionType):
        members = [member for member in get_args(annotation) if member is not type(None)]
        annotation = members[0] if len(members) == 1 else None
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None


def _body_keys_read(route: Any) -> frozenset[str] | None:
    """The top-level body keys the matched route's model reads: each field's alias, and its
    name where the model reads fields by name too. None where every key may be read: no model
    is known (``_body_model``), the model takes extra keys, or it names a field by an alias
    path or a choice of aliases."""
    model = _body_model(route)
    if model is None:
        return None
    config = model.model_config
    if config.get("extra") == "allow":
        return None
    by_name = bool(config.get("validate_by_name") or config.get("populate_by_name"))
    by_alias = config.get("validate_by_alias", True)
    keys: set[str] = set()
    for name, field in model.model_fields.items():
        alias = field.validation_alias if field.validation_alias is not None else field.alias
        if alias is None:
            keys.add(name)
            continue
        if not isinstance(alias, str):
            return None
        if by_alias:
            keys.add(alias)
        if by_name:
            keys.add(name)
    return frozenset(keys)


def _derive_db_update(
    request: Request,
    request_body: Any | None,
) -> dict[str, Any] | None:
    method = request.method.upper()
    if method not in _MUTATING_METHODS:
        return None

    update_type = {
        "POST": "create",
        "PUT": "update",
        "PATCH": "update",
        "DELETE": "delete",
    }[method]

    path_parts = [part for part in request.url.path.split("/") if part]
    # Every router is mounted under the API prefix (e.g. ``/api/families/...``), so the
    # first raw segment is the mount ("api"), not the entity. Drop it so the audit trail
    # records the real collection ("families") instead of "api" for every mutation.
    prefix_parts = [part for part in API_PATH_PREFIX.split("/") if part]
    if path_parts[: len(prefix_parts)] == prefix_parts:
        path_parts = path_parts[len(prefix_parts) :]
    if not path_parts:
        return None
    entity = path_parts[0]

    path_params = request.path_params or {}
    entity_id = None
    if path_params:
        first_key = next(iter(path_params.keys()))
        entity_id = str(path_params[first_key])

    update_fields: list[str] | None = None
    if isinstance(request_body, dict):
        # The fields the request changes are those its body model reads: a key the model
        # ignores changed nothing, so it is not listed. The body itself is recorded
        # whole, the ignored keys included.
        read = _body_keys_read(request.scope.get("route"))
        update_fields = [
            key
            for key in request_body.keys()
            if not str(key).startswith("_") and (read is None or str(key) in read)
        ]

    return log_model_update(
        entity=entity,
        entity_id=entity_id,
        update_type=update_type,
        update_fields=update_fields,
    )


async def log_request_response(request: Request, call_next) -> Response:
    start = time.perf_counter()
    request_body = None
    raw_body = b""
    if _should_capture_body(request):
        try:
            raw_body = await request.body()
        except Exception:  # noqa: BLE001 - a body that cannot be read is recorded as empty
            raw_body = b""
        request_body = _parse_request_body(request, raw_body)
    elif _has_uncaptured_mutating_body(request):
        request_body = {"_captured": False, "_reason": "stream_or_large_body"}

    response: Response | None = None
    status_code = 500
    failure: Exception | None = None
    response_size: int | None = None

    try:
        response = await call_next(request)
        status_code = response.status_code
        raw_response_length = response.headers.get("content-length")
        if raw_response_length:
            try:
                response_size = int(raw_response_length)
            except ValueError:
                response_size = None
        else:
            response_size = 0
    except Exception as exc:
        failure = exc
        raise
    finally:
        elapsed = time.perf_counter() - start
        duration_ms = int(elapsed * 1000)
        user = _get_request_user(request)
        db_update = _derive_db_update(request, request_body)
        route = request.scope.get("route")
        route_path = getattr(route, "path", None)
        # Labelled by the route template, never the path: no identifier reaches a metric.
        record_request(request.method, route_path, status_code, elapsed)
        query_string = _query_string_for_logging(request)
        referer = _sanitize_referer(request.headers.get("referer"))

        http_request_json = {
            "requestMethod": request.method,
            "requestUrl": _request_url_for_logging(request, query_string),
            "status": status_code,
            "responseSize": response_size,
            "userAgent": request.headers.get("user-agent"),
            "remoteIp": request.client.host if request.client else None,
            "referer": referer,
            "protocol": request.scope.get("http_version"),
        }

        # NOTE: neither request_body (clinical PHI, up to 25KB) nor an exception's
        # text is emitted to the application log: a failed statement's text quotes
        # its SQL and parameters, values from the request or read for it. Both are
        # persisted only to the access-controlled audit DB (audit_log_events
        # .request_body and .error) via the write_audit_log_event call below. The one
        # exception is a row the audit DB cannot store: that row is logged at ERROR
        # with its payload, both included, so it can be restored
        # (event_pipeline.record_unpersisted, TF-13 S-5).
        detail: dict[str, Any] = {"durationMs": duration_ms}
        log_kwargs: dict[str, Any] = {"http_request_json": http_request_json, "detail": detail}
        if db_update:
            log_kwargs["db_update"] = db_update

        if failure is not None or status_code >= 500:
            if route_path:
                detail["route"] = route_path
            message = "Unhandled server error"
            if failure is not None:
                # Named by its kind (exception type, SQLSTATE or ClickHouse code), with
                # the frames of every exception in its chain but none of their messages.
                message += f": {describe_error(failure)}"
                log_kwargs["traceback"] = describe_traceback(failure)
            logger.error(message, user=user, **log_kwargs)
        elif status_code >= 400:
            logger.warning("Request returned warning status", user=user, **log_kwargs)
        else:
            logger.info("", user=user, **log_kwargs)

        request_meta: dict[str, Any] = {
            "headers": {
                "content-type": request.headers.get("content-type"),
                "accept": request.headers.get("accept"),
            }
        }
        record_hidden = getattr(request.state, "record_hidden", None)
        if record_hidden:
            # Answered as an unknown record; the audit keeps that it exists outside the user's
            # projects (main._answer_record_not_visible, REQ-SEC-001).
            request_meta["record_hidden"] = record_hidden
        account_change = getattr(request.state, "account_change", None)
        if account_change:
            # An account this request made (a first Microsoft sign-in) or changed (an
            # administrator's role or activation change): which, and each field from and to.
            request_meta["account_change"] = account_change
        if getattr(request.state, "emergency_sign_in", False):
            # The emergency administrator's password sign-in beside Microsoft sign-in, or a
            # request made with it.
            request_meta["emergency_sign_in"] = True
        audit_event: AuditLogEventPayload | None = None
        try:
            audit_event = AuditLogEventPayload(
                user_id=user.get("id") if user else None,
                user_email=user.get("email") if user else None,
                user_role=user.get("role") if user else None,
                method=request.method.upper(),
                route_path=route_path,
                path=request.url.path,
                query_string=query_string,
                status_code=status_code,
                duration_ms=duration_ms,
                remote_ip=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                referer=referer,
                protocol=request.scope.get("http_version"),
                request_body=request_body,
                request_meta=request_meta,
                db_update=db_update,
                error=str(failure) if failure is not None else None,
            )
            await write_audit_log_event(audit_event)
        except Exception as exc:  # noqa: BLE001 - a lost audit row never fails the request
            # write_audit_log_event records a failed write itself (TF-13 S-5). Should anything
            # else raise here, building the row included, the row is lost all the same and
            # recorded the same way: counted and logged with what was built of it, the error
            # by its kind, as its text may quote the row.
            record_unpersisted(
                AUDIT_PIPELINE_NAME, audit_event, f"audit write raised: {describe_error(exc)}"
            )

    assert response is not None
    return response
