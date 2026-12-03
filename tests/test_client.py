from __future__ import annotations

import io
import json
import platform
import uuid
from pathlib import Path
from typing import Any, Dict, Type

import httpx
import pytest

import compressor_app
from compressor_app import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    Compressor,
    CompressorError,
    ConflictError,
    FileTooLargeError,
    InternalServerError,
    Job,
    JobFailedError,
    NotFoundError,
    PermissionDeniedError,
    QuotaExceededError,
    RateLimitError,
    UnprocessableEntityError,
    UnsupportedMediaError,
    ValidationError,
    WaitTimeoutError,
)

from .conftest import (
    BASE_URL,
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
    make_client,
    parse_multipart,
)

ACCOUNT = {
    "id": REQUEST_ID,
    "account": {"id": "h1XcZFhCJT", "max_file_size": 128000000},
    "key": {"name": "Production", "prefix": "ME59Z5a6"},
    "quota": {
        "limit": 50000000000,
        "used": 1873201442,
        "remaining": 48126798558,
        "resets_at": 1767225600,
    },
}


# -- construction and headers ------------------------------------------------


def test_sends_bearer_key_and_user_agent() -> None:
    server = Server(httpx.Response(200, json=ACCOUNT))
    make_client(server, api_key="secret-key").account.get()
    request = server.requests[0]
    assert request.headers["authorization"] == "Bearer secret-key"
    assert request.headers["user-agent"] == (
        f"compressor-python/{compressor_app.__version__} (python/{platform.python_version()})"
    )
    assert str(request.url) == f"{BASE_URL}/v1/account"


def test_api_key_falls_back_to_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMPRESSOR_API_KEY", "env-key")
    server = Server(httpx.Response(200, json=ACCOUNT))
    make_client(server, api_key=None).account.get()
    assert server.requests[0].headers["authorization"] == "Bearer env-key"


def test_missing_api_key_fails_at_construction() -> None:
    with pytest.raises(CompressorError, match="COMPRESSOR_API_KEY"):
        Compressor()


def test_base_url_default_and_trailing_slash() -> None:
    assert Compressor(api_key="k").base_url == "https://api.compressor.app"
    server = Server(httpx.Response(200, json=ACCOUNT))
    make_client(server, base_url=BASE_URL + "/").account.get()
    assert str(server.requests[0].url) == f"{BASE_URL}/v1/account"


def test_default_timeouts() -> None:
    server = Server(httpx.Response(200, json=RESULT), httpx.Response(200, json=ACCOUNT))
    client = make_client(server)
    client.fetch("https://example.com/a.png")
    client.account.get()
    assert server.requests[0].extensions["timeout"]["read"] == 630
    assert server.requests[1].extensions["timeout"]["read"] == 30


def test_client_timeout_overrides_both_and_call_timeout_wins() -> None:
    server = Server(
        httpx.Response(200, json=RESULT),
        httpx.Response(200, json=ACCOUNT),
        httpx.Response(200, json=RESULT),
    )
    client = make_client(server, timeout=12)
    client.fetch("https://example.com/a.png")
    client.account.get()
    client.fetch("https://example.com/a.png", timeout=3)
    assert [r.extensions["timeout"]["read"] for r in server.requests] == [12, 12, 3]


def test_close_leaves_an_injected_http_client_open() -> None:
    http = httpx.Client(transport=httpx.MockTransport(Server()))
    with Compressor(api_key="k", http_client=http):
        pass
    assert not http.is_closed

    client = Compressor(api_key="k")
    with client:
        pass
    assert client._http.is_closed


# -- upload ------------------------------------------------------------------


def test_upload_path_sends_multipart_with_json_data_part(tmp_path: Path) -> None:
    path = tmp_path / "photo.jpg"
    path.write_bytes(b"JPEGDATA")
    server = Server(httpx.Response(200, json=RESULT))
    options = {"image": {"compression": "ultra", "resize": {"width": 640}}}

    job = make_client(server).upload(path, options)  # type: ignore[arg-type]

    request = server.requests[0]
    assert server.paths == ["POST /v1/upload"]
    parts = parse_multipart(request)
    assert set(parts) == {"file", "data"}
    assert parts["file"]["filename"] == "photo.jpg"
    assert parts["file"]["body"] == b"JPEGDATA"
    assert parts["data"]["content_type"] == "application/json"
    assert parts["data"]["filename"] is None
    assert json.loads(parts["data"]["body"]) == options
    assert isinstance(job, Job)


def test_upload_bytes_stream_and_filename_override(tmp_path: Path) -> None:
    server = Server(*(httpx.Response(200, json=RESULT) for _ in range(4)))
    client = make_client(server)

    client.upload(b"RAW")
    client.upload(b"RAW", filename="avatar.png")
    client.upload(io.BytesIO(b"STREAM"))
    path = tmp_path / "doc.pdf"
    path.write_bytes(b"PDF")
    with path.open("rb") as handle:
        client.upload(handle)
        assert not handle.closed

    files = [parse_multipart(r)["file"] for r in server.requests]
    assert [(f["filename"], f["body"]) for f in files] == [
        ("file", b"RAW"),
        ("avatar.png", b"RAW"),
        ("file", b"STREAM"),
        ("doc.pdf", b"PDF"),
    ]
    # No options: the optional data part is left out.
    assert all(set(parse_multipart(r)) == {"file"} for r in server.requests)


def test_upload_rejects_bad_arguments(tmp_path: Path) -> None:
    client = make_client(Server())
    with pytest.raises(FileNotFoundError):
        client.upload(tmp_path / "missing.png")
    with pytest.raises(TypeError):
        client.upload(io.StringIO("text"))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        client.upload(123)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        client.upload(b"x", idempotency_key="")
    with pytest.raises(ValueError):
        client.upload(b"x", idempotency_key="k" * 256)


# -- fetch -------------------------------------------------------------------


def test_fetch_sends_json_body_with_options_at_top_level() -> None:
    server = Server(httpx.Response(200, json=RESULT))
    options: Dict[str, Any] = {
        "image": {"output": {"format": "avif"}},
        "headers": {"x-api-token": "abc123"},
    }
    make_client(server).fetch("https://example.com/image.png", options)  # type: ignore[arg-type]

    request = server.requests[0]
    assert server.paths == ["POST /v1/fetch"]
    assert request.headers["content-type"] == "application/json"
    assert json_body(request) == {"url": "https://example.com/image.png", **options}
    assert options == {
        "image": {"output": {"format": "avif"}},
        "headers": {"x-api-token": "abc123"},
    }


def test_fetch_rejects_an_empty_url() -> None:
    client = make_client(Server())
    with pytest.raises(ValueError):
        client.fetch("")
    with pytest.raises(ValueError):
        client.fetch("   ")


# -- results and waiting -----------------------------------------------------


def test_200_is_a_completed_job() -> None:
    job = make_client(Server(httpx.Response(200, json=RESULT))).fetch("https://example.com/a")
    assert job.id == JOB_ID
    assert job.status == "completed"
    assert job.url == FILE_URL
    assert job.input is not None and job.output is not None
    assert job.input.size == 588603
    assert job.output.sha1 == "0fa123704be4c84af340f3f6ede800ba254344c2"
    assert job.error is None
    assert job.saved_bytes == 588603 - 257042
    assert job.saved_percent == 56.3
    assert job.raw == RESULT


@pytest.mark.parametrize(
    "options",
    [{"async": True}, {"webhook": {"url": "https://example.com/hook"}}],
)
def test_202_is_returned_as_is_when_the_caller_asked_for_async(options: Any) -> None:
    server = Server(httpx.Response(202, json=ENQUEUED))
    client = make_client(server)
    job = client.upload(b"data", options)
    assert job.status == "enqueued"
    assert job.saved_bytes is None and job.saved_percent is None
    assert server.paths == ["POST /v1/upload"]
    assert client.fake.sleeps == []  # type: ignore[attr-defined]


def test_202_without_async_is_polled_to_completion() -> None:
    server = Server(
        httpx.Response(202, json=ENQUEUED),
        httpx.Response(200, json=ENQUEUED),
        httpx.Response(200, json=PROCESSING),
        httpx.Response(200, json=PROCESSING),
        httpx.Response(200, json=COMPLETED),
    )
    client = make_client(server)
    job = client.upload(b"big file")
    assert job.status == "completed"
    assert job.url == FILE_URL
    assert server.paths == ["POST /v1/upload"] + [f"GET /v1/jobs/{JOB_ID}"] * 4
    assert client.fake.sleeps == [1.0, 1.5, 2.25, 3.375]  # type: ignore[attr-defined]
    assert "idempotency-key" not in server.requests[1].headers


def test_504_job_timeout_is_polled() -> None:
    timeout = httpx.Response(
        504,
        json={
            "success": False,
            "status": 504,
            "code": "job_timeout",
            "id": JOB_ID,
            "message": "The job did not finish within 10 minutes and is still running.",
        },
    )
    server = Server(timeout, httpx.Response(200, json=COMPLETED))
    job = make_client(server).fetch("https://example.com/video.mp4")
    assert job.status == "completed"
    assert server.paths == ["POST /v1/fetch", f"GET /v1/jobs/{JOB_ID}"]


def test_504_is_raised_when_the_caller_asked_for_async() -> None:
    server = Server(error_response(504, "job_timeout"))
    with pytest.raises(InternalServerError) as info:
        make_client(server).fetch("https://example.com/a", {"async": True})
    assert info.value.status == 504
    assert len(server.requests) == 1


def test_failed_job_raises_job_failed_error() -> None:
    server = Server(httpx.Response(202, json=ENQUEUED), httpx.Response(200, json=FAILED))
    with pytest.raises(JobFailedError) as info:
        make_client(server).upload(b"broken")
    assert info.value.code == "processing_failed"
    assert info.value.message == "The file could not be processed."
    assert info.value.job.id == JOB_ID
    assert info.value.job.status == "failed"


def test_jobs_get_returns_a_failed_job_without_raising() -> None:
    server = Server(httpx.Response(200, json=FAILED))
    job = make_client(server).jobs.get(JOB_ID)
    assert job.status == "failed"
    assert job.error is not None and job.error.code == "processing_failed"
    assert job.url is None
    assert server.paths == [f"GET /v1/jobs/{JOB_ID}"]
    with pytest.raises(ValueError):
        make_client(Server()).jobs.get("")


def test_jobs_wait_returns_the_completed_job_and_honours_interval() -> None:
    server = Server(
        httpx.Response(200, json=PROCESSING),
        httpx.Response(200, json=PROCESSING),
        httpx.Response(200, json=COMPLETED),
    )
    client = make_client(server)
    job = client.jobs.wait(JOB_ID, interval=0.2)
    assert job.status == "completed"
    assert client.fake.sleeps == [0.2, 0.2, 0.2]  # type: ignore[attr-defined]


def test_jobs_wait_backs_off_to_five_seconds_and_times_out() -> None:
    server = Server(*(httpx.Response(200, json=PROCESSING) for _ in range(50)))
    client = make_client(server)
    with pytest.raises(WaitTimeoutError) as info:
        client.jobs.wait(JOB_ID, timeout=30)
    assert info.value.job_id == JOB_ID
    sleeps = client.fake.sleeps  # type: ignore[attr-defined]
    assert sleeps[:6] == [1.0, 1.5, 2.25, 3.375, 5.0, 5.0]
    assert max(sleeps) == 5.0
    assert sum(sleeps) == pytest.approx(30)
    assert len(server.requests) == len(sleeps)


def test_jobs_wait_raises_job_failed_error() -> None:
    server = Server(httpx.Response(200, json=FAILED))
    with pytest.raises(JobFailedError):
        make_client(server).jobs.wait(JOB_ID)


def test_account_get() -> None:
    account = make_client(Server(httpx.Response(200, json=ACCOUNT))).account.get()
    assert account.id == REQUEST_ID
    assert account.account.id == "h1XcZFhCJT"
    assert account.account.max_file_size == 128000000
    assert account.key.name == "Production"
    assert account.key.prefix == "ME59Z5a6"
    assert account.quota is not None
    assert account.quota.remaining == 48126798558
    assert account.quota.resets_at == 1767225600
    assert account.raw == ACCOUNT

    no_quota = {**ACCOUNT, "quota": None}
    assert make_client(Server(httpx.Response(200, json=no_quota))).account.get().quota is None


# -- errors ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "code", "cls"),
    [
        (400, "invalid_json", BadRequestError),
        (401, "invalid_api_key", AuthenticationError),
        (402, "quota_exceeded", QuotaExceededError),
        (403, "api_access_not_included", PermissionDeniedError),
        (404, "job_not_found", NotFoundError),
        (409, "idempotency_in_progress", ConflictError),
        (413, "file_too_large", FileTooLargeError),
        (415, "unsupported_format", UnsupportedMediaError),
        (422, "processing_failed", UnprocessableEntityError),
        (422, "idempotency_key_reused", UnprocessableEntityError),
        (429, "rate_limit_exceeded", RateLimitError),
        (500, "internal_error", InternalServerError),
        (502, "bad_gateway", InternalServerError),
        (418, "teapot", APIError),
    ],
)
def test_error_status_maps_to_class(status: int, code: str, cls: Type[APIError]) -> None:
    server = Server(error_response(status, code, headers={"X-Request-Id": REQUEST_ID}))
    with pytest.raises(APIError) as info:
        make_client(server, max_retries=0).fetch("https://example.com/a")
    error = info.value
    assert type(error) is cls
    assert isinstance(error, CompressorError)
    assert error.status == status
    assert error.code == code
    assert error.message == "Something is wrong"
    assert error.request_id == REQUEST_ID
    assert error.body["success"] is False


def test_validation_error_has_errors() -> None:
    errors = [{"field": "image.resize", "message": "Both 'width' and 'height' are required"}]
    server = Server(error_response(422, "validation_failed", errors=errors))
    with pytest.raises(ValidationError) as info:
        make_client(server).upload(b"x", {"image": {"resize": {"mode": "cover", "width": 1}}})
    assert isinstance(info.value, UnprocessableEntityError)
    assert info.value.errors == errors
    assert "image.resize" in str(info.value)


def test_rate_limit_error_has_retry_after() -> None:
    server = Server(error_response(429, "rate_limit_exceeded", headers={"Retry-After": "778"}))
    client = make_client(server)
    with pytest.raises(RateLimitError) as info:
        client.account.get()
    assert info.value.retry_after == 778
    # More than 60 seconds: not retried, not waited for.
    assert len(server.requests) == 1
    assert client.fake.sleeps == []  # type: ignore[attr-defined]


def test_error_with_a_body_that_is_not_json() -> None:
    server = Server(
        httpx.Response(502, text="<html>Bad Gateway</html>", headers={"X-Request-Id": "req-1"})
    )
    with pytest.raises(InternalServerError) as info:
        make_client(server, max_retries=0).account.get()
    assert info.value.code is None
    assert info.value.request_id == "req-1"
    assert info.value.body == "<html>Bad Gateway</html>"


# -- retries -----------------------------------------------------------------


def test_retry_on_503_reuses_the_idempotency_key() -> None:
    server = Server(error_response(503, "unavailable"), httpx.Response(200, json=RESULT))
    client = make_client(server)
    job = client.upload(b"data", {"image": {"compression": "high"}})
    assert job.status == "completed"
    first, second = server.requests
    key = first.headers["idempotency-key"]
    assert uuid.UUID(key).version == 4
    assert second.headers["idempotency-key"] == key
    assert parse_multipart(second)["file"]["body"] == b"data"
    (delay,) = client.fake.sleeps  # type: ignore[attr-defined]
    assert 0.25 <= delay <= 0.5


def test_each_call_gets_its_own_key_and_a_given_key_is_used() -> None:
    server = Server(*(httpx.Response(200, json=RESULT) for _ in range(3)))
    client = make_client(server)
    client.fetch("https://example.com/a")
    client.fetch("https://example.com/a")
    client.fetch("https://example.com/a", idempotency_key="order-42")
    keys = [r.headers["idempotency-key"] for r in server.requests]
    assert keys[0] != keys[1]
    assert keys[2] == "order-42"


@pytest.mark.parametrize("status", [408, 409, 500, 502, 503])
def test_retryable_statuses(status: int) -> None:
    server = Server(
        error_response(status, "x"), error_response(status, "x"), httpx.Response(200, json=RESULT)
    )
    client = make_client(server)
    assert client.fetch("https://example.com/a").status == "completed"
    first, second = client.fake.sleeps  # type: ignore[attr-defined]
    assert 0.25 <= first <= 0.5
    assert 0.5 <= second <= 1.0


def test_gives_up_after_max_retries() -> None:
    server = Server(*(error_response(500, "internal_error") for _ in range(3)))
    with pytest.raises(InternalServerError):
        make_client(server).fetch("https://example.com/a")
    assert len(server.requests) == 3

    server = Server(*(error_response(500, "internal_error") for _ in range(2)))
    with pytest.raises(InternalServerError):
        make_client(server).fetch("https://example.com/a", max_retries=1)
    assert len(server.requests) == 2


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 413, 415, 422])
def test_no_retry_on_other_4xx(status: int) -> None:
    server = Server(error_response(status, "nope"))
    with pytest.raises(APIError):
        make_client(server).fetch("https://example.com/a")
    assert len(server.requests) == 1


def test_no_retry_on_422() -> None:
    server = Server(error_response(422, "validation_failed", errors=[]))
    client = make_client(server)
    with pytest.raises(ValidationError):
        client.upload(b"x")
    assert len(server.requests) == 1
    assert client.fake.sleeps == []  # type: ignore[attr-defined]


def test_429_waits_for_retry_after() -> None:
    server = Server(
        error_response(429, "rate_limit_exceeded", headers={"Retry-After": "7"}),
        httpx.Response(200, json=ACCOUNT),
    )
    client = make_client(server)
    client.account.get()
    assert client.fake.sleeps == [7.0]  # type: ignore[attr-defined]


def test_409_waits_for_retry_after() -> None:
    server = Server(
        error_response(409, "idempotency_in_progress", headers={"Retry-After": "5"}),
        httpx.Response(200, json=RESULT),
    )
    client = make_client(server)
    assert client.fetch("https://example.com/a").status == "completed"
    assert client.fake.sleeps == [5.0]  # type: ignore[attr-defined]
    first, second = server.requests
    assert first.headers["idempotency-key"] == second.headers["idempotency-key"]

    server = Server(error_response(409, "idempotency_in_progress", headers={"Retry-After": "61"}))
    client = make_client(server)
    with pytest.raises(ConflictError):
        client.fetch("https://example.com/a")
    assert len(server.requests) == 1
    assert client.fake.sleeps == []  # type: ignore[attr-defined]


def test_network_error_is_retried_then_raised() -> None:
    server = Server(httpx.ConnectError("refused"), httpx.Response(200, json=RESULT))
    assert make_client(server).fetch("https://example.com/a").status == "completed"

    server = Server(*(httpx.ConnectError("refused") for _ in range(3)))
    with pytest.raises(APIConnectionError) as info:
        make_client(server).fetch("https://example.com/a")
    assert not isinstance(info.value, APITimeoutError)
    assert isinstance(info.value.__cause__, httpx.ConnectError)
    assert len(server.requests) == 3


def test_timeout_is_retried_then_raised() -> None:
    server = Server(*(httpx.ReadTimeout("slow") for _ in range(3)))
    with pytest.raises(APITimeoutError) as info:
        make_client(server).account.get()
    assert isinstance(info.value, APIConnectionError)
    assert len(server.requests) == 3


def test_backoff_is_capped_at_eight_seconds() -> None:
    server = Server(*(error_response(503, "x") for _ in range(8)))
    client = make_client(server, max_retries=7)
    with pytest.raises(InternalServerError):
        client.account.get()
    sleeps = client.fake.sleeps  # type: ignore[attr-defined]
    assert len(sleeps) == 7
    assert all(s <= 8.0 for s in sleeps)
    assert sleeps[-1] >= 4.0


class Pipe(io.RawIOBase):
    """A readable binary stream that cannot seek."""

    def __init__(self, data: bytes) -> None:
        self._buffer = io.BytesIO(data)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def readinto(self, target: Any) -> int:
        return self._buffer.readinto(target)


def test_upload_from_a_stream_that_cannot_seek_is_sent_but_not_retried() -> None:
    server = Server(httpx.Response(200, json=RESULT))
    make_client(server).upload(Pipe(b"PIPED"), filename="pipe.bin")  # type: ignore[arg-type]
    assert parse_multipart(server.requests[0])["file"]["body"] == b"PIPED"

    server = Server(error_response(503, "unavailable"), httpx.Response(200, json=RESULT))
    with pytest.raises(InternalServerError):
        make_client(server).upload(Pipe(b"PIPED"))  # type: ignore[arg-type]
    assert len(server.requests) == 1


def test_upload_from_a_seekable_stream_and_a_path_is_resent_in_full(tmp_path: Path) -> None:
    server = Server(error_response(503, "unavailable"), httpx.Response(200, json=RESULT))
    make_client(server).upload(io.BytesIO(b"SEEKABLE"))
    assert [parse_multipart(r)["file"]["body"] for r in server.requests] == [b"SEEKABLE"] * 2

    path = tmp_path / "a.bin"
    path.write_bytes(b"ONDISK")
    server = Server(httpx.ConnectError("reset"), httpx.Response(200, json=RESULT))
    make_client(server).upload(str(path))
    assert [parse_multipart(r)["file"]["body"] for r in server.requests] == [b"ONDISK"] * 2


# -- download ----------------------------------------------------------------


def file_reply(request: httpx.Request) -> httpx.Response:
    assert "authorization" not in request.headers
    assert request.headers["user-agent"].startswith("compressor-python/")
    return httpx.Response(200, content=b"COMPRESSED-BYTES")


def test_download_streams_the_file_without_the_api_key(tmp_path: Path) -> None:
    server = Server(httpx.Response(200, json=RESULT), file_reply, file_reply)
    job = make_client(server).fetch("https://example.com/a")

    target = tmp_path / "out.jpeg"
    assert job.download(target) == target
    assert target.read_bytes() == b"COMPRESSED-BYTES"
    assert job.content() == b"COMPRESSED-BYTES"
    assert str(server.requests[1].url) == FILE_URL
    assert server.requests[1].method == "GET"


def test_download_needs_a_completed_job(tmp_path: Path) -> None:
    server = Server(httpx.Response(202, json=ENQUEUED))
    job = make_client(server).upload(b"x", {"async": True})
    target = tmp_path / "out.bin"
    with pytest.raises(CompressorError, match="enqueued"):
        job.download(target)
    with pytest.raises(CompressorError, match="enqueued"):
        job.content()
    assert not target.exists()
    assert len(server.requests) == 1


def test_download_error_raises_and_leaves_no_file(tmp_path: Path) -> None:
    server = Server(httpx.Response(200, json=RESULT), httpx.Response(404, text="gone"))
    job = make_client(server).fetch("https://example.com/a")
    target = tmp_path / "out.bin"
    with pytest.raises(NotFoundError):
        job.download(target)
    assert not target.exists()
