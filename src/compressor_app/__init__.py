"""Official Python SDK for the Compressor API (https://compressor.app)."""

from __future__ import annotations

from . import types, webhooks
from ._client import AsyncCompressor, Compressor
from ._models import Account, AccountInfo, AsyncJob, FileInfo, Job, JobError, KeyInfo, Quota
from ._version import __version__
from .errors import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    CompressorError,
    ConflictError,
    FileTooLargeError,
    InternalServerError,
    JobFailedError,
    NotFoundError,
    PermissionDeniedError,
    QuotaExceededError,
    RateLimitError,
    UnprocessableEntityError,
    UnsupportedMediaError,
    ValidationError,
    WaitTimeoutError,
    WebhookVerificationError,
)
from .types import FetchOptions, ProcessingOptions

__all__ = [
    "APIConnectionError",
    "APIError",
    "APITimeoutError",
    "Account",
    "AccountInfo",
    "AsyncCompressor",
    "AsyncJob",
    "AuthenticationError",
    "BadRequestError",
    "Compressor",
    "CompressorError",
    "ConflictError",
    "FetchOptions",
    "FileInfo",
    "FileTooLargeError",
    "InternalServerError",
    "Job",
    "JobError",
    "JobFailedError",
    "KeyInfo",
    "NotFoundError",
    "PermissionDeniedError",
    "ProcessingOptions",
    "Quota",
    "QuotaExceededError",
    "RateLimitError",
    "UnprocessableEntityError",
    "UnsupportedMediaError",
    "ValidationError",
    "WaitTimeoutError",
    "WebhookVerificationError",
    "__version__",
    "types",
    "webhooks",
]
