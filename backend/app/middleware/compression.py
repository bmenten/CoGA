"""gzip for the API's JSON answers, and for nothing else.

Only a response the route built whole is compressed: one body in one message, with a
``Content-Length``, a JSON or text type, and at least ``MIN_COMPRESS_BYTES``. Everything
that streams (CSV exports, ``StreamingResponse``) or is served from a file
(``FileResponse``: CRAM, signal tracks, QC reports, the admin download) is left as it is,
so its ``Content-Length``, ``Accept-Ranges`` and ``Range`` behaviour stay byte-identical.
A response that already has a ``Content-Encoding`` is never encoded again.

It is a plain ASGI middleware, innermost of the stack: the CORS, audit, security-header and
client-address layers above it see only headers, which it leaves alone but for
``Content-Length``, ``Vary`` and a strong ``ETag`` (made weak).
"""

from __future__ import annotations

import gzip

import anyio
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MIN_COMPRESS_BYTES = 1024
# Level 5: close to level 9's size on JSON for a fraction of its CPU.
GZIP_LEVEL = 5
_COMPRESSIBLE_PREFIXES = ("text/", "application/json", "application/problem+json")
# Bodies above this are compressed in a worker thread, so the event loop is not held.
_THREAD_THRESHOLD_BYTES = 256 * 1024


def _accepts_gzip(headers: Headers) -> bool:
    for part in headers.get("accept-encoding", "").split(","):
        coding, _, params = part.partition(";")
        if coding.strip().lower() not in ("gzip", "*"):
            continue
        quality = params.strip().lower()
        return quality not in ("q=0", "q=0.0", "q=0.00", "q=0.000")
    return False


def _is_whole_compressible(headers: Headers) -> bool:
    """Whether a response's headers describe a whole JSON/text body of known length."""
    return (
        "content-length" in headers
        and "accept-ranges" not in headers
        and "content-disposition" not in headers
        and "content-encoding" not in headers
        and headers.get("content-type", "").lower().startswith(_COMPRESSIBLE_PREFIXES)
    )


class GzipJsonMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] == "HEAD"
            or "range" in Headers(scope=scope)
            or not _accepts_gzip(Headers(scope=scope))
        ):
            await self.app(scope, receive, send)
            return

        start: Message | None = None

        async def send_wrapper(message: Message) -> None:
            nonlocal start
            if message["type"] == "http.response.start":
                headers = Headers(raw=message["headers"])
                if message["status"] == 200 and _is_whole_compressible(headers):
                    start = message  # held until the body shows whether it is compressed
                    return
                await send(message)
                return
            if start is None or message["type"] != "http.response.body":
                await send(message)
                return

            held, start = start, None
            if message.get("more_body"):
                # Not one message after all: send both untouched.
                await send(held)
                await send(message)
                return
            encoded = await _encode(held, message)
            await send(held)
            await send(encoded)

        await self.app(scope, receive, send_wrapper)


async def _encode(held: Message, body_message: Message) -> Message:
    body: bytes = body_message.get("body", b"")
    headers = MutableHeaders(raw=held["headers"])
    headers.add_vary_header("Accept-Encoding")
    if len(body) < MIN_COMPRESS_BYTES:
        return body_message
    if len(body) >= _THREAD_THRESHOLD_BYTES:
        packed = await anyio.to_thread.run_sync(_gzip, body)
    else:
        packed = _gzip(body)
    headers["content-encoding"] = "gzip"
    headers["content-length"] = str(len(packed))
    etag = headers.get("etag")
    if etag and not etag.startswith("W/"):
        headers["etag"] = f"W/{etag}"
    return {"type": "http.response.body", "body": packed, "more_body": False}


def _gzip(body: bytes) -> bytes:
    return gzip.compress(body, compresslevel=GZIP_LEVEL)


__all__ = ["GzipJsonMiddleware", "MIN_COMPRESS_BYTES"]
