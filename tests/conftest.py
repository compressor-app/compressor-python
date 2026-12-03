from __future__ import annotations

import email
import email.policy
import json
from typing import Any, Callable, Dict, List, Optional, Union

import httpx
import pytest

from compressor_app import AsyncCompressor, Compressor

BASE_URL = "https://api.test"
JOB_ID = "38a8bb5e-7b50-4a22-a0a6-b9602fccb225"
REQUEST_ID = "0c3a7bf4-9986-4f4a-bb72-155e9111c5de"
FILE_URL = f"https://files.test/d/1765712100/{JOB_ID}/image.jpeg"

RESULT: Dict[str, Any] = {
    "id": JOB_ID,
    "url": FILE_URL,
    "input": {
        "name": "image.jpg",
        "type": "image",
        "format": "jpeg",
        "mime": "image/jpeg",
        "size": 588603,
        "sha1": "aad2a74bc3c322b2a1db120ed0d8804c1b23e9bb",
    },
    "output": {
        "name": "image.jpeg",
        "type": "image",
        "format": "jpeg",
        "mime": "image/jpeg",
        "size": 257042,
        "sha1": "0fa123704be4c84af340f3f6ede800ba254344c2",
    },
}
COMPLETED = {**RESULT, "status": "completed"}
ENQUEUED = {"id": JOB_ID, "status": "enqueued"}
PROCESSING = {"id": JOB_ID, "status": "processing"}
FAILED = {
    "id": JOB_ID,
    "status": "failed",
    "error": {"code": "processing_failed", "message": "The file could not be processed."},
}

Reply = Union[httpx.Response, Exception, Callable[[httpx.Request], httpx.Response]]


def error_body(
    status: int, code: str, message: str = "Something is wrong", **extra: Any
) -> Dict[str, Any]:
    return {
        "success": False,
        "status": status,
        "code": code,
        "id": REQUEST_ID,
        "message": message,
        **extra,
    }


def error_response(
    status: int, code: str, headers: Optional[Dict[str, str]] = None, **extra: Any
) -> httpx.Response:
    return httpx.Response(status, json=error_body(status, code, **extra), headers=headers)


class Server:
    """A scripted stand-in for the API: answers requests with the queued replies, in order."""

    def __init__(self, *replies: Reply) -> None:
        self.replies: List[Reply] = list(replies)
        self.requests: List[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.replies:
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            return reply(request)
        return reply

    @property
    def paths(self) -> List[str]:
        return [f"{r.method} {r.url.path}" for r in self.requests]


class FakeTime:
    """A clock that only moves when something sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: List[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    async def async_sleep(self, seconds: float) -> None:
        self.sleep(seconds)


def make_client(server: Server, fake: Optional[FakeTime] = None, **kwargs: Any) -> Compressor:
    kwargs.setdefault("api_key", "test-key")
    kwargs.setdefault("base_url", BASE_URL)
    client = Compressor(http_client=httpx.Client(transport=httpx.MockTransport(server)), **kwargs)
    fake = fake or FakeTime()
    client._sleep = fake.sleep
    client._clock = fake.clock
    client.fake = fake  # type: ignore[attr-defined]
    return client


def make_async_client(
    server: Server, fake: Optional[FakeTime] = None, **kwargs: Any
) -> AsyncCompressor:
    kwargs.setdefault("api_key", "test-key")
    kwargs.setdefault("base_url", BASE_URL)
    client = AsyncCompressor(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(server)), **kwargs
    )
    fake = fake or FakeTime()
    client._sleep = fake.async_sleep
    client._clock = fake.clock
    client.fake = fake  # type: ignore[attr-defined]
    return client


def parse_multipart(request: httpx.Request) -> Dict[str, Any]:
    """Return the parts of a multipart request by field name."""
    content_type = request.headers["content-type"]
    assert content_type.startswith("multipart/form-data; boundary=")
    raw = b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + request.content
    message = email.message_from_bytes(raw, policy=email.policy.HTTP)
    parts: Dict[str, Any] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        parts[str(name)] = {
            "filename": part.get_filename(),
            "content_type": part.get_content_type(),
            "body": part.get_payload(decode=True),
        }
    return parts


def json_body(request: httpx.Request) -> Any:
    return json.loads(request.content)


@pytest.fixture(autouse=True)
def _no_env_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("COMPRESSOR_API_KEY", raising=False)
