"""Verify webhook deliveries. Needs no client and no API key.

from compressor_app import webhooks

job = webhooks.verify(raw_body, request.headers["Compressor-Signature"], secret)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import List, Optional, Tuple, Union

from ._models import Job
from .errors import WebhookVerificationError

DEFAULT_TOLERANCE = 300
SIGNATURE_HEADER = "Compressor-Signature"


def verify(
    payload: Union[str, bytes],
    signature_header: Optional[str],
    secret: Union[str, bytes],
    tolerance: float = DEFAULT_TOLERANCE,
) -> Job:
    """Check the signature of a webhook delivery and return its job.

    ``payload`` is the raw request body, exactly as received. Do not parse and
    re-serialize it first. ``signature_header`` is the value of the
    ``Compressor-Signature`` header and ``secret`` the webhook signing secret
    of the account. ``tolerance`` is how many seconds the timestamp of the
    delivery may differ from the current time.

    Raises ``WebhookVerificationError`` when the header is malformed, the
    signature does not match, or the timestamp is outside the tolerance.
    """
    if isinstance(payload, str):
        body = payload.encode("utf-8")
    elif isinstance(payload, (bytes, bytearray, memoryview)):
        body = bytes(payload)
    else:
        raise TypeError("payload must be the raw request body as str or bytes")
    key = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    if not key:
        raise ValueError("secret must not be empty")

    timestamp, signatures = _parse_header(signature_header)

    signed = str(timestamp).encode("ascii") + b"." + body
    expected = hmac.new(key, signed, hashlib.sha256).hexdigest()
    # Compare every candidate, so the time taken does not depend on which one matched.
    matched = False
    for candidate in signatures:
        if hmac.compare_digest(expected.encode("ascii"), candidate.encode("utf-8")):
            matched = True
    if not matched:
        raise WebhookVerificationError("The webhook signature does not match the payload")

    if abs(time.time() - timestamp) > tolerance:
        raise WebhookVerificationError(
            f"The webhook timestamp is outside the tolerance of {tolerance:g} seconds"
        )

    try:
        data = json.loads(body)
    except ValueError as exc:
        raise WebhookVerificationError("The webhook payload is not valid JSON") from exc
    if not isinstance(data, dict):
        raise WebhookVerificationError("The webhook payload is not a JSON object")
    return Job(data)


def _parse_header(header: Optional[str]) -> Tuple[int, List[str]]:
    if not isinstance(header, str) or not header.strip():
        raise WebhookVerificationError(f"The {SIGNATURE_HEADER} header is missing")
    timestamp: Optional[int] = None
    signatures = []
    for item in header.split(","):
        name, sep, value = item.strip().partition("=")
        if not sep:
            continue
        if name == "t":
            # isdecimal + isascii: int() alone would also take "+1", " 1" or "1_0".
            if not (value.isascii() and value.isdecimal()):
                raise WebhookVerificationError(f"The {SIGNATURE_HEADER} header is malformed")
            timestamp = int(value)
        elif name == "v1":
            signatures.append(value.lower())
    if timestamp is None or not signatures:
        raise WebhookVerificationError(f"The {SIGNATURE_HEADER} header is malformed")
    return timestamp, signatures


__all__ = ["DEFAULT_TOLERANCE", "SIGNATURE_HEADER", "verify"]
