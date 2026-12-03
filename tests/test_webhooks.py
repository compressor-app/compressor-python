from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Optional

import pytest

import compressor_app
from compressor_app import Job, WebhookVerificationError, webhooks

from .conftest import COMPLETED, FAILED, JOB_ID

SECRET = "whsec_test_secret"
BODY = json.dumps(COMPLETED)


def sign(body: str, secret: str = SECRET, timestamp: Optional[int] = None) -> str:
    t = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(secret.encode(), f"{t}.{body}".encode(), hashlib.sha256).hexdigest()
    return f"t={t},v1={digest}"


def test_valid_signature_returns_the_job() -> None:
    job = webhooks.verify(BODY, sign(BODY), SECRET)
    assert isinstance(job, Job)
    assert job.id == JOB_ID
    assert job.status == "completed"
    assert job.saved_percent == 56.3


def test_accepts_bytes_and_is_reachable_from_the_package() -> None:
    body = json.dumps(FAILED)
    job = compressor_app.webhooks.verify(body.encode(), sign(body), SECRET.encode())
    assert job.status == "failed"
    assert job.error is not None and job.error.code == "processing_failed"


def test_known_vector() -> None:
    # Computed independently: HMAC-SHA256("secret", "1765712100.{}")
    header = "t=1765712100,v1=" + hmac.new(b"secret", b"1765712100.{}", hashlib.sha256).hexdigest()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(time, "time", lambda: 1765712100 + 10)
        assert webhooks.verify("{}", header, "secret").id == ""


def test_bad_signature() -> None:
    with pytest.raises(WebhookVerificationError, match="signature"):
        webhooks.verify(BODY, sign(BODY, secret="another-secret"), SECRET)
    with pytest.raises(WebhookVerificationError, match="signature"):
        webhooks.verify(BODY + " ", sign(BODY), SECRET)
    t = int(time.time())
    with pytest.raises(WebhookVerificationError, match="signature"):
        webhooks.verify(BODY, f"t={t},v1={'0' * 64}", SECRET)


def test_stale_and_future_timestamps() -> None:
    now = int(time.time())
    with pytest.raises(WebhookVerificationError, match="tolerance"):
        webhooks.verify(BODY, sign(BODY, timestamp=now - 301), SECRET)
    with pytest.raises(WebhookVerificationError, match="tolerance"):
        webhooks.verify(BODY, sign(BODY, timestamp=now + 400), SECRET)
    # Inside the tolerance, and with a wider one.
    webhooks.verify(BODY, sign(BODY, timestamp=now - 200), SECRET)
    webhooks.verify(BODY, sign(BODY, timestamp=now - 301), SECRET, tolerance=600)
    with pytest.raises(WebhookVerificationError):
        webhooks.verify(BODY, sign(BODY, timestamp=now - 30), SECRET, 10)


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "garbage",
        "t=,v1=abc",
        "t=abc,v1=abc",
        "t=-5,v1=abc",
        "v1=abc",
        "t=1765712100",
        "t=1765712100;v1=abc",
    ],
)
def test_malformed_header(header: Optional[str]) -> None:
    with pytest.raises(WebhookVerificationError, match="header"):
        webhooks.verify(BODY, header, SECRET)


def test_signed_payload_that_is_not_json() -> None:
    with pytest.raises(WebhookVerificationError, match="JSON"):
        webhooks.verify("not json", sign("not json"), SECRET)
