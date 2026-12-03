from __future__ import annotations

import io
from pathlib import Path

import httpx
import pytest

from compressor_app import (
    AsyncCompressor,
    AsyncJob,
    CompressorError,
    InternalServerError,
    JobFailedError,
    RateLimitError,
    ValidationError,
    WaitTimeoutError,
)

from .conftest import (
    COMPLETED,
    ENQUEUED,
    FAILED,
    FILE_URL,
    JOB_ID,
    PROCESSING,
    REQUEST_ID,
    RESULT,
    Server,
    error_response,
    json_body,
    make_async_client,
    parse_multipart,
)


async def test_auth_header_and_env_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMPRESSOR_API_KEY", "env-key")
    account = {
        "id": REQUEST_ID,
        "account": {"id": "a", "max_file_size": None},
        "key": {"name": "n", "prefix": "p"},
        "quota": None,
    }
    server = Server(httpx.Response(200, json=account), httpx.Response(200, json=account))
    await make_async_client(server, api_key=None).account.get()
    result = await make_async_client(server, api_key="explicit").account.get()
    assert server.requests[0].headers["authorization"] == "Bearer env-key"
    assert server.requests[1].headers["authorization"] == "Bearer explicit"
    assert result.account.max_file_size is None

    monkeypatch.delenv("COMPRESSOR_API_KEY")
    with pytest.raises(CompressorError):
        AsyncCompressor()


async def test_upload_multipart_shape(tmp_path: Path) -> None:
    path = tmp_path / "photo.jpg"
    path.write_bytes(b"JPEGDATA")
    server = Server(*(httpx.Response(200, json=RESULT) for _ in range(3)))
    client = make_async_client(server)

    job = await client.upload(path, {"image": {"compression": "ultra"}})
    await client.upload(b"RAW", filename="raw.bin")
    await client.upload(io.BytesIO(b"STREAM"))

    assert isinstance(job, AsyncJob)
    assert job.status == "completed"
    parts = parse_multipart(server.requests[0])
    assert parts["file"]["filename"] == "photo.jpg"
    assert parts["file"]["body"] == b"JPEGDATA"
    assert parts["data"]["content_type"] == "application/json"
    assert parts["data"]["body"] == b'{"image":{"compression":"ultra"}}'
    assert parse_multipart(server.requests[1])["file"]["filename"] == "raw.bin"
    assert parse_multipart(server.requests[2])["file"]["body"] == b"STREAM"


async def test_fetch_body() -> None:
    server = Server(httpx.Response(200, json=RESULT))
    job = await make_async_client(server).fetch(
        "https://example.com/a.png", {"image": {"output": {"format": "webp"}}}
    )
    assert json_body(server.requests[0]) == {
        "url": "https://example.com/a.png",
        "image": {"output": {"format": "webp"}},
    }
    assert job.saved_percent == 56.3


async def test_202_with_async_is_returned_as_is() -> None:
    server = Server(httpx.Response(202, json=ENQUEUED))
    job = await make_async_client(server).upload(b"x", {"async": True})
    assert job.status == "enqueued"
    assert len(server.requests) == 1


async def test_202_without_async_is_polled() -> None:
    server = Server(
        httpx.Response(202, json=ENQUEUED),
        httpx.Response(200, json=PROCESSING),
        httpx.Response(200, json=COMPLETED),
    )
    client = make_async_client(server)
    job = await client.upload(b"x")
    assert job.status == "completed"
    assert client.fake.sleeps == [1.0, 1.5]  # type: ignore[attr-defined]


async def test_504_is_polled() -> None:
    timeout = httpx.Response(
        504,
        json={"success": False, "status": 504, "code": "job_timeout", "id": JOB_ID, "message": "m"},
    )
    server = Server(timeout, httpx.Response(200, json=COMPLETED))
    job = await make_async_client(server).fetch("https://example.com/a")
    assert job.status == "completed"
    assert server.paths == ["POST /v1/fetch", f"GET /v1/jobs/{JOB_ID}"]


async def test_failed_job_and_jobs_get() -> None:
    server = Server(
        httpx.Response(202, json=ENQUEUED),
        httpx.Response(200, json=FAILED),
        httpx.Response(200, json=FAILED),
    )
    client = make_async_client(server)
    with pytest.raises(JobFailedError) as info:
        await client.upload(b"x")
    assert info.value.code == "processing_failed"
    assert isinstance(info.value.job, AsyncJob)
    assert (await client.jobs.get(JOB_ID)).status == "failed"


async def test_errors_and_retries() -> None:
    server = Server(error_response(503, "unavailable"), httpx.Response(200, json=RESULT))
    client = make_async_client(server)
    await client.fetch("https://example.com/a")
    first, second = server.requests
    assert first.headers["idempotency-key"] == second.headers["idempotency-key"]
    assert len(client.fake.sleeps) == 1  # type: ignore[attr-defined]

    errors = [{"field": "image.quality", "message": "Unknown parameter"}]
    server = Server(error_response(422, "validation_failed", errors=errors))
    with pytest.raises(ValidationError) as info:
        await make_async_client(server).fetch("https://example.com/a")
    assert info.value.errors == errors
    assert len(server.requests) == 1

    server = Server(error_response(429, "rate_limit_exceeded", headers={"Retry-After": "120"}))
    with pytest.raises(RateLimitError) as rate:
        await make_async_client(server).account.get()
    assert rate.value.retry_after == 120

    server = Server(*(httpx.ConnectError("x") for _ in range(3)))
    with pytest.raises(CompressorError):
        await make_async_client(server).account.get()
    assert len(server.requests) == 3

    server = Server(error_response(503, "unavailable"), httpx.Response(200, json=RESULT))
    await make_async_client(server).upload(io.BytesIO(b"AGAIN"))
    assert [parse_multipart(r)["file"]["body"] for r in server.requests] == [b"AGAIN"] * 2

    server = Server(*(error_response(500, "internal_error") for _ in range(3)))
    with pytest.raises(InternalServerError):
        await make_async_client(server).account.get()


async def test_409_waits_for_retry_after() -> None:
    server = Server(
        error_response(409, "idempotency_in_progress", headers={"Retry-After": "1"}),
        httpx.Response(200, json=RESULT),
    )
    client = make_async_client(server)
    assert (await client.upload(b"x")).status == "completed"
    assert client.fake.sleeps == [1.0]  # type: ignore[attr-defined]
    first, second = server.requests
    assert first.headers["idempotency-key"] == second.headers["idempotency-key"]


async def test_jobs_wait_timeout() -> None:
    server = Server(*(httpx.Response(200, json=PROCESSING) for _ in range(20)))
    client = make_async_client(server)
    with pytest.raises(WaitTimeoutError) as info:
        await client.jobs.wait(JOB_ID, timeout=10)
    assert info.value.job_id == JOB_ID
    assert sum(client.fake.sleeps) == pytest.approx(10)  # type: ignore[attr-defined]


async def test_download_and_content_are_awaitable(tmp_path: Path) -> None:
    def file_reply(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        return httpx.Response(200, content=b"COMPRESSED")

    server = Server(httpx.Response(200, json=RESULT), file_reply, file_reply)
    job = await make_async_client(server).fetch("https://example.com/a")
    target = tmp_path / "out.jpeg"
    assert await job.download(target) == target
    assert target.read_bytes() == b"COMPRESSED"
    assert await job.content() == b"COMPRESSED"
    assert str(server.requests[1].url) == FILE_URL

    enqueued = AsyncJob(ENQUEUED)
    with pytest.raises(CompressorError):
        await enqueued.download(tmp_path / "nope")


async def test_context_manager_closes_only_its_own_http_client() -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(Server()))
    async with AsyncCompressor(api_key="k", http_client=http):
        pass
    assert not http.is_closed
    await http.aclose()

    client = AsyncCompressor(api_key="k")
    async with client:
        pass
    assert client._http.is_closed
