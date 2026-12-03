"""Everything the sync and async clients share.

The request logic (building requests, parsing responses, mapping errors,
retrying, polling) is written once, as generators that yield *effects*: "send
this request" or "sleep this long". ``Compressor`` and ``AsyncCompressor`` only
differ in how they carry those effects out.
"""

from __future__ import annotations

import io
import json
import os
import random
import uuid
from dataclasses import dataclass
from typing import (
    IO,
    Any,
    Callable,
    Dict,
    Generator,
    Generic,
    Iterator,
    Mapping,
    Optional,
    Tuple,
    TypeVar,
    Union,
)
from urllib.parse import quote

import httpx

from ._models import Account, AsyncJob, Job
from ._version import USER_AGENT
from .errors import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    CompressorError,
    JobFailedError,
    WaitTimeoutError,
    error_from_response,
)
from .types import FetchOptions, ProcessingOptions

DEFAULT_BASE_URL = "https://api.compressor.app"
DEFAULT_PROCESSING_TIMEOUT = 630.0
"""For upload and fetch: the API can hold a synchronous request for 10 minutes."""
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_WAIT_TIMEOUT = 900.0

RETRY_STATUSES = frozenset({408, 409, 429, 500, 502, 503})
RETRY_BASE_DELAY = 0.5
RETRY_MAX_DELAY = 8.0
RETRY_AFTER_LIMIT = 60.0

POLL_FIRST_DELAY = 1.0
POLL_MAX_DELAY = 5.0
POLL_BACKOFF = 1.5

FileInput = Union[str, "os.PathLike[str]", bytes, bytearray, memoryview, IO[bytes]]

_T = TypeVar("_T")
_JobT = TypeVar("_JobT", Job, AsyncJob)


@dataclass
class Send:
    """Effect: send the request and hand back the fully read response."""

    request: httpx.Request


@dataclass
class Sleep:
    """Effect: wait this many seconds."""

    seconds: float


Effect = Union[Send, Sleep]
Flow = Generator[Effect, Any, _T]


class UploadSource:
    """The file of an upload, in a form that can be sent more than once if possible."""

    def __init__(self, file: FileInput, filename: Optional[str]) -> None:
        self._path: Optional[str] = None
        self._bytes: Optional[bytes] = None
        self._stream: Optional[IO[bytes]] = None
        self._opened: Optional[IO[bytes]] = None
        self.replayable = True
        name: Optional[str] = None

        if isinstance(file, (str, os.PathLike)):
            path = os.fspath(file)
            if not path:
                raise ValueError("file path must not be empty")
            if not os.path.isfile(path):
                raise FileNotFoundError(f"No such file: {path!r}")
            self._path = path
            name = os.path.basename(path)
        elif isinstance(file, (bytes, bytearray, memoryview)):
            self._bytes = bytes(file)
        elif isinstance(file, io.TextIOBase):
            raise TypeError("file must be opened in binary mode, not text mode")
        elif hasattr(file, "read"):
            self._stream = file
            self.replayable = _is_seekable(file)
            stream_name = getattr(file, "name", None)
            if isinstance(stream_name, str) and stream_name:
                name = os.path.basename(stream_name)
        else:
            raise TypeError(
                f"file must be a path, bytes or a binary file object, not {type(file).__name__}"
            )

        if filename is not None and not filename:
            raise ValueError("filename must not be empty")
        self.filename = filename or name or "file"

    def open(self, attempt: int) -> Any:
        """Return the content for one attempt, as something httpx can send."""
        if self._bytes is not None:
            return self._bytes
        if self._path is not None:
            # Closed by release(), once the attempt is over.
            self._opened = open(self._path, "rb")  # noqa: SIM115
            return self._opened
        assert self._stream is not None
        if not self.replayable:
            # Hide fileno/seek/tell, so httpx reads the stream as it is and
            # does not try to measure or rewind it.
            return _ReadOnly(self._stream)
        if attempt > 0:
            self._stream.seek(0)
        return self._stream

    def release(self) -> None:
        """Close what ``open`` opened. A caller's own file object is left open."""
        if self._opened is not None:
            self._opened.close()
            self._opened = None


class _ReadOnly:
    def __init__(self, stream: IO[bytes]) -> None:
        self._stream = stream

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)


def _is_seekable(stream: Any) -> bool:
    seekable = getattr(stream, "seekable", None)
    if not callable(seekable):
        return False
    try:
        return bool(seekable())
    except (OSError, ValueError):
        return False


@dataclass
class RequestSpec:
    """One API call. Rebuilt into a fresh ``httpx.Request`` for every attempt."""

    method: str
    path: str
    timeout: float
    max_retries: int
    json_body: Optional[Dict[str, Any]] = None
    upload: Optional[UploadSource] = None
    upload_data: Optional[Dict[str, Any]] = None
    idempotency_key: Optional[str] = None


@dataclass
class Result:
    status: int
    data: Dict[str, Any]


def retry_delay(
    error: CompressorError,
    attempt: int,
    max_retries: int,
    rand: Callable[[], float] = random.random,
) -> Optional[float]:
    """Seconds to wait before retrying after ``error``, or ``None`` to give up.

    ``attempt`` counts from 0: it is the number of retries already made.
    """
    if attempt >= max_retries:
        return None
    if isinstance(error, APIError):
        if error.status not in RETRY_STATUSES:
            return None
        # 409 and 429 say how long to wait in Retry-After.
        retry_after = error._retry_after if error.status in (409, 429) else None
        if retry_after is not None:
            return None if retry_after > RETRY_AFTER_LIMIT else retry_after
    elif not isinstance(error, APIConnectionError):
        return None
    delay: float = min(RETRY_MAX_DELAY, RETRY_BASE_DELAY * 2**attempt)
    # Jitter: between half of the delay and all of it.
    return delay * (0.5 + rand() / 2)


def poll_delays(interval: Optional[float] = None) -> Iterator[float]:
    """The waits between polls: 1 s first, then backing off to 5 s.

    With ``interval`` every wait is that long.
    """
    delay = POLL_FIRST_DELAY
    while True:
        if interval is not None:
            yield interval
        else:
            yield delay
            delay = min(POLL_MAX_DELAY, delay * POLL_BACKOFF)


def wants_async(options: Optional[Mapping[str, Any]]) -> bool:
    """Whether the caller asked for asynchronous processing."""
    if not options:
        return False
    return options.get("async") is True or bool(options.get("webhook"))


def _check_options(options: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    if options is None:
        return {}
    if not isinstance(options, Mapping):
        raise TypeError(f"options must be a dict, not {type(options).__name__}")
    return dict(options)


def _check_idempotency_key(key: Optional[str]) -> str:
    if key is None:
        return str(uuid.uuid4())
    if not isinstance(key, str) or not 1 <= len(key) <= 255 or not key.strip():
        raise ValueError("idempotency_key must be a string of 1 to 255 characters")
    return key


class BaseClient(Generic[_JobT]):
    """Configuration and request logic. Subclasses add the I/O."""

    api_key: str
    base_url: str
    max_retries: int

    def __init__(
        self,
        api_key: Optional[str],
        *,
        base_url: Optional[str],
        timeout: Optional[float],
        max_retries: int,
    ) -> None:
        key = api_key if api_key is not None else os.environ.get("COMPRESSOR_API_KEY")
        if not key:
            raise CompressorError(
                "No API key. Pass api_key=... or set the COMPRESSOR_API_KEY environment variable."
            )
        if timeout is not None and timeout <= 0:
            raise ValueError("timeout must be greater than 0")
        if not isinstance(max_retries, int) or max_retries < 0:
            raise ValueError("max_retries must be an integer of 0 or more")
        self.api_key = key
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.max_retries = max_retries
        self._processing_timeout = timeout if timeout is not None else DEFAULT_PROCESSING_TIMEOUT
        self._timeout = timeout if timeout is not None else DEFAULT_TIMEOUT

    # -- supplied by the sync and async clients ------------------------------

    def _new_request(self, method: str, url: str, **kwargs: Any) -> httpx.Request:
        raise NotImplementedError

    def _make_job(self, data: Dict[str, Any]) -> _JobT:
        raise NotImplementedError

    def _now(self) -> float:
        raise NotImplementedError

    # -- request building ----------------------------------------------------

    def _build_request(self, spec: RequestSpec, attempt: int) -> httpx.Request:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        if spec.idempotency_key is not None:
            headers["Idempotency-Key"] = spec.idempotency_key
        kwargs: Dict[str, Any] = {"headers": headers, "timeout": spec.timeout}
        if spec.upload is not None:
            # The options go first, so the API has them before the file arrives.
            files: Dict[str, Tuple[Optional[str], Any, str]] = {}
            if spec.upload_data:
                files["data"] = (None, _dump_json(spec.upload_data), "application/json")
            files["file"] = (
                spec.upload.filename,
                spec.upload.open(attempt),
                "application/octet-stream",
            )
            kwargs["files"] = files
        elif spec.json_body is not None:
            headers["Content-Type"] = "application/json"
            kwargs["content"] = _dump_json(spec.json_body)
        return self._new_request(spec.method, self.base_url + spec.path, **kwargs)

    def _upload_spec(
        self,
        file: FileInput,
        options: Optional[ProcessingOptions],
        *,
        filename: Optional[str],
        idempotency_key: Optional[str],
        timeout: Optional[float],
        max_retries: Optional[int],
    ) -> RequestSpec:
        data = _check_options(options)
        source = UploadSource(file, filename)
        return RequestSpec(
            method="POST",
            path="/v1/upload",
            upload=source,
            upload_data=data,
            idempotency_key=_check_idempotency_key(idempotency_key),
            timeout=self._pick_timeout(timeout, self._processing_timeout),
            max_retries=self._pick_retries(max_retries) if source.replayable else 0,
        )

    def _fetch_spec(
        self,
        url: str,
        options: Optional[FetchOptions],
        *,
        idempotency_key: Optional[str],
        timeout: Optional[float],
        max_retries: Optional[int],
    ) -> RequestSpec:
        if not isinstance(url, str):
            raise TypeError(f"url must be a string, not {type(url).__name__}")
        if not url.strip():
            raise ValueError("url must not be empty")
        body = _check_options(options)
        body["url"] = url
        return RequestSpec(
            method="POST",
            path="/v1/fetch",
            json_body=body,
            idempotency_key=_check_idempotency_key(idempotency_key),
            timeout=self._pick_timeout(timeout, self._processing_timeout),
            max_retries=self._pick_retries(max_retries),
        )

    def _get_spec(self, path: str) -> RequestSpec:
        return RequestSpec(
            method="GET", path=path, timeout=self._timeout, max_retries=self.max_retries
        )

    def _job_spec(self, job_id: str) -> RequestSpec:
        if not isinstance(job_id, str):
            raise TypeError(f"job id must be a string, not {type(job_id).__name__}")
        if not job_id.strip():
            raise ValueError("job id must not be empty")
        return self._get_spec("/v1/jobs/" + quote(job_id, safe=""))

    def _pick_timeout(self, timeout: Optional[float], default: float) -> float:
        if timeout is None:
            return default
        if timeout <= 0:
            raise ValueError("timeout must be greater than 0")
        return timeout

    def _pick_retries(self, max_retries: Optional[int]) -> int:
        if max_retries is None:
            return self.max_retries
        if not isinstance(max_retries, int) or max_retries < 0:
            raise ValueError("max_retries must be an integer of 0 or more")
        return max_retries

    # -- flows ---------------------------------------------------------------

    def _execute(self, spec: RequestSpec) -> Flow[Result]:
        """Send one call, retrying as the retry policy allows."""
        attempt = 0
        while True:
            error: CompressorError
            cause: Optional[BaseException] = None
            try:
                request = self._build_request(spec, attempt)
                response: httpx.Response = yield Send(request)
            except httpx.TimeoutException as exc:
                error, cause = APITimeoutError(), exc
            except httpx.HTTPError as exc:
                error, cause = APIConnectionError(f"Could not reach the Compressor API: {exc}"), exc
            else:
                if response.is_success:
                    return Result(response.status_code, _decode(response))
                error = error_from_response(
                    response.status_code, response.headers, response.content
                )
            finally:
                if spec.upload is not None:
                    spec.upload.release()

            delay = retry_delay(error, attempt, spec.max_retries)
            if delay is None:
                raise error from cause
            yield Sleep(delay)
            attempt += 1

    def _submit(self, spec: RequestSpec, caller_async: bool) -> Flow[_JobT]:
        """Run an upload or fetch, waiting for the job unless the caller asked not to."""
        try:
            result = yield from self._execute(spec)
        except APIError as exc:
            # The synchronous wait ran out, but the job is still running.
            if (
                not caller_async
                and exc.status == 504
                and exc.code == "job_timeout"
                and exc.request_id
            ):
                return (yield from self._wait(exc.request_id, None, DEFAULT_WAIT_TIMEOUT))
            raise
        job = self._make_job(result.data)
        if caller_async or job.status in ("completed", "failed"):
            return job
        # The API made the job asynchronous by itself (a large file).
        return (yield from self._wait(job.id, None, DEFAULT_WAIT_TIMEOUT))

    def _get_job(self, job_id: str) -> Flow[_JobT]:
        result = yield from self._execute(self._job_spec(job_id))
        return self._make_job(result.data)

    def _wait(self, job_id: str, interval: Optional[float], timeout: float) -> Flow[_JobT]:
        """Poll a job until it is completed. Raises if it fails or takes too long."""
        if interval is not None and interval <= 0:
            raise ValueError("interval must be greater than 0")
        if timeout < 0:
            raise ValueError("timeout must be 0 or more")
        spec = self._job_spec(job_id)
        deadline = self._now() + timeout
        for delay in poll_delays(interval):
            remaining = deadline - self._now()
            if remaining <= 0:
                break
            yield Sleep(min(delay, remaining))
            result = yield from self._execute(spec)
            job = self._make_job(result.data)
            if job.status == "completed":
                return job
            if job.status == "failed":
                raise JobFailedError(job)
        raise WaitTimeoutError(job_id, timeout)

    def _get_account(self) -> Flow[Account]:
        result = yield from self._execute(self._get_spec("/v1/account"))
        return Account._from_dict(result.data)


def _dump_json(value: Any) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def _decode(response: httpx.Response) -> Dict[str, Any]:
    try:
        data = json.loads(response.content)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise APIError(
            "The Compressor API answered with a body that is not a JSON object",
            status=response.status_code,
            request_id=response.headers.get("x-request-id"),
            body=response.text,
        )
    return data
