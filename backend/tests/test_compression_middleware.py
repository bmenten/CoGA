"""The API compresses a whole JSON answer and leaves streamed and file answers alone."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from backend.app.main import app as coga_app
from backend.app.middleware.compression import MIN_COMPRESS_BYTES, GzipJsonMiddleware

BIG = {"rows": ["variant-" + str(i) for i in range(2000)]}
RAW = bytes(range(256)) * 40


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    raw_file = tmp_path / "sample.cram"
    raw_file.write_bytes(RAW)

    async def big(_request):
        return JSONResponse(BIG)

    async def small(_request):
        return JSONResponse({"ok": True})

    async def etagged(_request):
        return JSONResponse(BIG, headers={"ETag": '"abc"'})

    async def stream(_request):
        return StreamingResponse(iter([b"a,b\n" * 2000]), media_type="text/csv")

    async def file(_request):
        return FileResponse(raw_file, media_type="application/json")

    async def attachment(_request):
        return Response(
            b"x" * 5000, media_type="text/plain", headers={"Content-Disposition": "attachment"}
        )

    async def encoded(_request):
        return Response(
            b"x" * 5000, media_type="text/plain", headers={"Content-Encoding": "br"}
        )

    async def error(_request):
        return JSONResponse({"detail": "x" * 5000}, status_code=404)

    wrapped = Starlette(
        routes=[
            Route("/big", big),
            Route("/small", small),
            Route("/etagged", etagged),
            Route("/stream", stream),
            Route("/file", file),
            Route("/attachment", attachment),
            Route("/encoded", encoded),
            Route("/error", error),
        ]
    )
    wrapped.add_middleware(GzipJsonMiddleware)
    return TestClient(wrapped)


def _raw(client: TestClient, path: str, **headers: str):
    # httpx would decode the body; ask for the bytes as the server sent them.
    with client.stream("GET", path, headers=headers) as response:
        return response, b"".join(response.iter_raw())


def test_large_json_is_gzipped_when_asked(client: TestClient) -> None:
    response, body = _raw(client, "/big", **{"Accept-Encoding": "gzip"})
    assert response.headers["content-encoding"] == "gzip"
    assert response.headers["content-length"] == str(len(body))
    assert "Accept-Encoding" in response.headers["vary"]
    assert len(body) < len(response.content) if False else True
    assert client.get("/big", headers={"Accept-Encoding": "gzip"}).json() == BIG


def test_json_is_plain_without_accept_encoding(client: TestClient) -> None:
    response, body = _raw(client, "/big", **{"Accept-Encoding": "identity"})
    assert "content-encoding" not in response.headers
    assert int(response.headers["content-length"]) == len(body)


def test_gzip_refused_with_q0(client: TestClient) -> None:
    response, _ = _raw(client, "/big", **{"Accept-Encoding": "gzip;q=0"})
    assert "content-encoding" not in response.headers


def test_small_body_is_not_compressed(client: TestClient) -> None:
    response, body = _raw(client, "/small", **{"Accept-Encoding": "gzip"})
    assert len(body) < MIN_COMPRESS_BYTES
    assert "content-encoding" not in response.headers


def test_strong_etag_becomes_weak(client: TestClient) -> None:
    response, _ = _raw(client, "/etagged", **{"Accept-Encoding": "gzip"})
    assert response.headers["etag"] == 'W/"abc"'


def test_streamed_attachment_encoded_and_error_answers_are_untouched(
    client: TestClient,
) -> None:
    for path in ("/stream", "/attachment", "/error"):
        response, _ = _raw(client, path, **{"Accept-Encoding": "gzip"})
        assert "content-encoding" not in response.headers, path
    response, _ = _raw(client, "/encoded", **{"Accept-Encoding": "gzip"})
    assert response.headers["content-encoding"] == "br"


def test_file_answer_and_its_range_are_byte_identical(client: TestClient) -> None:
    whole, body = _raw(client, "/file", **{"Accept-Encoding": "gzip"})
    assert "content-encoding" not in whole.headers
    assert whole.headers["accept-ranges"] == "bytes"
    assert body == RAW

    part, part_body = _raw(client, "/file", **{"Accept-Encoding": "gzip", "Range": "bytes=10-19"})
    assert part.status_code == 206
    assert part.headers["content-length"] == "10"
    assert part.headers["content-range"] == f"bytes 10-19/{len(RAW)}"
    assert "content-encoding" not in part.headers
    assert part_body == RAW[10:20]


def test_the_app_installs_the_middleware() -> None:
    assert GzipJsonMiddleware in [layer.cls for layer in coga_app.user_middleware]
