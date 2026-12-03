"""Every error the SDK raises. All of them derive from ``CompressorError``."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Type, Union

if TYPE_CHECKING:
    from ._models import AsyncJob, Job
    from .types import FieldError


class CompressorError(Exception):
    """Base class of every error raised by this package."""


class APIError(CompressorError):
    """The API answered with an error status.

    ``status`` is the HTTP status, ``code`` the stable machine-readable error
    code (``None`` when the response was not a Compressor error body),
    ``request_id`` the ID to quote to support, and ``body`` the decoded
    response body.
    """

    status: int
    code: Optional[str]
    message: str
    request_id: Optional[str]
    body: Any

    def __init__(
        self,
        message: str,
        *,
        status: int,
        code: Optional[str] = None,
        request_id: Optional[str] = None,
        body: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.request_id = request_id
        self.body = body
        self._retry_after: Optional[float] = None

    def __str__(self) -> str:
        parts = [str(self.status)]
        if self.code:
            parts.append(self.code)
        text = f"{self.message} ({' '.join(parts)})"
        if self.request_id:
            text += f" [request id: {self.request_id}]"
        return text


class BadRequestError(APIError):
    """400."""


class AuthenticationError(APIError):
    """401."""


class QuotaExceededError(APIError):
    """402. The monthly quota is used up; retrying will not help."""


class PermissionDeniedError(APIError):
    """403."""


class NotFoundError(APIError):
    """404."""


class ConflictError(APIError):
    """409."""


class FileTooLargeError(APIError):
    """413."""


class UnsupportedMediaError(APIError):
    """415."""


class UnprocessableEntityError(APIError):
    """422."""


class ValidationError(UnprocessableEntityError):
    """422 with the code ``validation_failed``. ``errors`` lists the bad parameters."""

    errors: List[FieldError]

    def __init__(
        self,
        message: str,
        *,
        status: int,
        code: Optional[str] = None,
        request_id: Optional[str] = None,
        body: Any = None,
        errors: Optional[List[FieldError]] = None,
    ) -> None:
        super().__init__(message, status=status, code=code, request_id=request_id, body=body)
        self.errors = errors if errors is not None else []

    def __str__(self) -> str:
        text = super().__str__()
        details = "; ".join(
            f"{e.get('field') or '(request)'}: {e.get('message', '')}" for e in self.errors
        )
        return f"{text}: {details}" if details else text


class RateLimitError(APIError):
    """429. ``retry_after`` is the ``Retry-After`` header in seconds, if it was sent."""

    retry_after: Optional[float]

    def __init__(
        self,
        message: str,
        *,
        status: int,
        code: Optional[str] = None,
        request_id: Optional[str] = None,
        body: Any = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message, status=status, code=code, request_id=request_id, body=body)
        self.retry_after = retry_after
        self._retry_after = retry_after


class InternalServerError(APIError):
    """Any status of 500 and above."""


class APIConnectionError(CompressorError):
    """The request never got a response: a network failure.

    Named ``APIConnectionError`` because Python has a builtin ``ConnectionError``.
    """

    def __init__(self, message: str = "Could not connect to the Compressor API") -> None:
        super().__init__(message)
        self.message = message


class APITimeoutError(APIConnectionError):
    """The request timed out.

    Named ``APITimeoutError`` because Python has a builtin ``TimeoutError``.
    """

    def __init__(self, message: str = "The request to the Compressor API timed out") -> None:
        super().__init__(message)


class JobFailedError(CompressorError):
    """A job ended as ``failed``. ``job`` is the failed job."""

    job: Union[Job, AsyncJob]
    code: Optional[str]
    message: str

    def __init__(self, job: Union[Job, AsyncJob]) -> None:
        self.job = job
        self.code = job.error.code if job.error else None
        self.message = job.error.message if job.error else "The job failed"
        text = f"Job {job.id} failed: {self.message}"
        if self.code:
            text += f" ({self.code})"
        super().__init__(text)


class WaitTimeoutError(CompressorError):
    """``jobs.wait`` gave up before the job finished. The job may still be running."""

    job_id: str

    def __init__(self, job_id: str, timeout: float) -> None:
        super().__init__(f"Job {job_id} did not finish within {timeout:g} seconds")
        self.job_id = job_id
        self.timeout = timeout


class WebhookVerificationError(CompressorError):
    """A webhook delivery did not pass signature verification."""


_STATUS_ERRORS: Dict[int, Type[APIError]] = {
    400: BadRequestError,
    401: AuthenticationError,
    402: QuotaExceededError,
    403: PermissionDeniedError,
    404: NotFoundError,
    409: ConflictError,
    413: FileTooLargeError,
    415: UnsupportedMediaError,
    422: UnprocessableEntityError,
    429: RateLimitError,
}


def _parse_retry_after(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    if seconds != seconds or seconds < 0:  # NaN or negative
        return None
    return seconds


def error_from_response(status: int, headers: Mapping[str, str], content: bytes) -> APIError:
    """Build the right ``APIError`` subclass for an error response."""
    body: Any
    try:
        body = json.loads(content)
    except ValueError:
        body = content.decode("utf-8", errors="replace")

    code: Optional[str] = None
    message: Optional[str] = None
    request_id: Optional[str] = headers.get("x-request-id")
    if isinstance(body, dict):
        if isinstance(body.get("code"), str):
            code = body["code"]
        if isinstance(body.get("message"), str):
            message = body["message"]
        if isinstance(body.get("id"), str):
            request_id = body["id"]
    if not message:
        message = f"The Compressor API answered with HTTP {status}"

    if status == 422 and code == "validation_failed":
        errors: List[FieldError] = []
        raw = body.get("errors") if isinstance(body, dict) else None
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    errors.append(
                        {
                            "field": str(item.get("field", "")),
                            "message": str(item.get("message", "")),
                        }
                    )
        return ValidationError(
            message, status=status, code=code, request_id=request_id, body=body, errors=errors
        )
    if status == 429:
        return RateLimitError(
            message,
            status=status,
            code=code,
            request_id=request_id,
            body=body,
            retry_after=_parse_retry_after(headers.get("retry-after")),
        )
    cls: Type[APIError] = _STATUS_ERRORS.get(
        status, InternalServerError if status >= 500 else APIError
    )
    error = cls(message, status=status, code=code, request_id=request_id, body=body)
    if status == 409:
        # Sent with idempotency_in_progress; the retry policy waits this long.
        error._retry_after = _parse_retry_after(headers.get("retry-after"))
    return error


__all__ = [
    "APIConnectionError",
    "APIError",
    "APITimeoutError",
    "AuthenticationError",
    "BadRequestError",
    "CompressorError",
    "ConflictError",
    "FileTooLargeError",
    "InternalServerError",
    "JobFailedError",
    "NotFoundError",
    "PermissionDeniedError",
    "QuotaExceededError",
    "RateLimitError",
    "UnprocessableEntityError",
    "UnsupportedMediaError",
    "ValidationError",
    "WaitTimeoutError",
    "WebhookVerificationError",
]
