"""The sync and async clients: the thin I/O layer over ``_base``."""

from __future__ import annotations

import asyncio
import time
from types import TracebackType
from typing import Any, Awaitable, Callable, Dict, Optional, Type, TypeVar, cast

import httpx

from ._base import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_WAIT_TIMEOUT,
    BaseClient,
    Effect,
    FileInput,
    Flow,
    Send,
    wants_async,
)
from ._models import Account, AsyncJob, Job
from .types import FetchOptions, ProcessingOptions

_T = TypeVar("_T")
_SyncT = TypeVar("_SyncT", bound="Compressor")
_AsyncT = TypeVar("_AsyncT", bound="AsyncCompressor")


class Compressor(BaseClient[Job]):
    """The synchronous client of the Compressor API.

    ``api_key`` falls back to the ``COMPRESSOR_API_KEY`` environment variable.
    ``timeout`` is in seconds; the default is 630 for ``upload`` and ``fetch``
    and 30 for everything else, and a value given here replaces both.
    ``http_client`` lets you supply your own ``httpx.Client`` (proxies, custom
    transports, tests); a client you supply is not closed by ``close()``.
    """

    jobs: Jobs
    account: AccountResource

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        super().__init__(api_key, base_url=base_url, timeout=timeout, max_retries=max_retries)
        self._owns_http = http_client is None
        self._http = http_client if http_client is not None else httpx.Client()
        self._sleep: Callable[[float], None] = time.sleep
        self._clock: Callable[[], float] = time.monotonic
        self.jobs = Jobs(self)
        self.account = AccountResource(self)

    def upload(
        self,
        file: FileInput,
        options: Optional[ProcessingOptions] = None,
        *,
        filename: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
    ) -> Job:
        """Upload a file and process it.

        ``file`` is a path, ``bytes``, or a binary file object. ``options`` is
        the API's own options object. Returns the completed job, or the
        ``enqueued`` job when ``options`` sets ``"async": True`` or a
        ``webhook``.
        """
        spec = self._upload_spec(
            file,
            options,
            filename=filename,
            idempotency_key=idempotency_key,
            timeout=timeout,
            max_retries=max_retries,
        )
        return self._run(self._submit(spec, wants_async(options)))

    def fetch(
        self,
        url: str,
        options: Optional[FetchOptions] = None,
        *,
        idempotency_key: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
    ) -> Job:
        """Have the API download a file from ``url`` and process it.

        Headers for the origin go in ``options["headers"]``. Returns the
        completed job, or the ``enqueued`` job when ``options`` sets
        ``"async": True`` or a ``webhook``.
        """
        spec = self._fetch_spec(
            url,
            options,
            idempotency_key=idempotency_key,
            timeout=timeout,
            max_retries=max_retries,
        )
        return self._run(self._submit(spec, wants_async(options)))

    def close(self) -> None:
        """Close the underlying HTTP client, unless it was supplied by the caller."""
        if self._owns_http:
            self._http.close()

    def __enter__(self: _SyncT) -> _SyncT:
        return self

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        tb: Optional[TracebackType],
    ) -> None:
        self.close()

    # -- I/O -----------------------------------------------------------------

    def _new_request(self, method: str, url: str, **kwargs: Any) -> httpx.Request:
        return self._http.build_request(method, url, **kwargs)

    def _make_job(self, data: Dict[str, Any]) -> Job:
        return Job(data, http_client=self._http, timeout=self._timeout)

    def _now(self) -> float:
        return self._clock()

    def _perform(self, effect: Effect) -> Any:
        if isinstance(effect, Send):
            return self._http.send(effect.request)
        self._sleep(effect.seconds)
        return None

    def _run(self, flow: Flow[_T]) -> _T:
        try:
            effect = next(flow)
            while True:
                try:
                    value = self._perform(effect)
                except Exception as exc:
                    effect = flow.throw(exc)
                else:
                    effect = flow.send(value)
        except StopIteration as stop:
            return cast(_T, stop.value)
        finally:
            flow.close()


class Jobs:
    """``client.jobs``."""

    def __init__(self, client: Compressor) -> None:
        self._client = client

    def get(self, job_id: str) -> Job:
        """Return a job in its current state. A failed job is returned, not raised."""
        return self._client._run(self._client._get_job(job_id))

    def wait(
        self,
        job_id: str,
        *,
        interval: Optional[float] = None,
        timeout: float = DEFAULT_WAIT_TIMEOUT,
    ) -> Job:
        """Poll a job until it is completed and return it.

        Polls after 1 second, then backs off to at most 5 seconds; ``interval``
        sets a fixed wait instead. Raises ``JobFailedError`` if the job fails
        and ``WaitTimeoutError`` after ``timeout`` seconds (15 minutes by default).
        """
        return self._client._run(self._client._wait(job_id, interval, timeout))


class AccountResource:
    """``client.account``."""

    def __init__(self, client: Compressor) -> None:
        self._client = client

    def get(self) -> Account:
        """Return the account of the API key, its per-file limit and its quota."""
        return self._client._run(self._client._get_account())


class AsyncCompressor(BaseClient[AsyncJob]):
    """The asynchronous client of the Compressor API, for ``asyncio``.

    Same surface as ``Compressor``; every call is awaitable and jobs are
    ``AsyncJob``s. ``http_client`` takes an ``httpx.AsyncClient``.
    """

    jobs: AsyncJobs
    account: AsyncAccountResource

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        super().__init__(api_key, base_url=base_url, timeout=timeout, max_retries=max_retries)
        self._owns_http = http_client is None
        self._http = http_client if http_client is not None else httpx.AsyncClient()
        self._sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
        self._clock: Callable[[], float] = time.monotonic
        self.jobs = AsyncJobs(self)
        self.account = AsyncAccountResource(self)

    async def upload(
        self,
        file: FileInput,
        options: Optional[ProcessingOptions] = None,
        *,
        filename: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
    ) -> AsyncJob:
        """Upload a file and process it. See ``Compressor.upload``."""
        spec = self._upload_spec(
            file,
            options,
            filename=filename,
            idempotency_key=idempotency_key,
            timeout=timeout,
            max_retries=max_retries,
        )
        return await self._run(self._submit(spec, wants_async(options)))

    async def fetch(
        self,
        url: str,
        options: Optional[FetchOptions] = None,
        *,
        idempotency_key: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
    ) -> AsyncJob:
        """Have the API download a file from ``url`` and process it. See ``Compressor.fetch``."""
        spec = self._fetch_spec(
            url,
            options,
            idempotency_key=idempotency_key,
            timeout=timeout,
            max_retries=max_retries,
        )
        return await self._run(self._submit(spec, wants_async(options)))

    async def close(self) -> None:
        """Close the underlying HTTP client, unless it was supplied by the caller."""
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self: _AsyncT) -> _AsyncT:
        return self

    async def __aexit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        tb: Optional[TracebackType],
    ) -> None:
        await self.close()

    # -- I/O -----------------------------------------------------------------

    def _new_request(self, method: str, url: str, **kwargs: Any) -> httpx.Request:
        return self._http.build_request(method, url, **kwargs)

    def _make_job(self, data: Dict[str, Any]) -> AsyncJob:
        return AsyncJob(data, http_client=self._http, timeout=self._timeout)

    def _now(self) -> float:
        return self._clock()

    async def _perform(self, effect: Effect) -> Any:
        if isinstance(effect, Send):
            return await self._http.send(effect.request)
        await self._sleep(effect.seconds)
        return None

    async def _run(self, flow: Flow[_T]) -> _T:
        try:
            effect = next(flow)
            while True:
                try:
                    value = await self._perform(effect)
                except Exception as exc:
                    effect = flow.throw(exc)
                else:
                    effect = flow.send(value)
        except StopIteration as stop:
            return cast(_T, stop.value)
        finally:
            flow.close()


class AsyncJobs:
    """``client.jobs`` of ``AsyncCompressor``."""

    def __init__(self, client: AsyncCompressor) -> None:
        self._client = client

    async def get(self, job_id: str) -> AsyncJob:
        """Return a job in its current state. A failed job is returned, not raised."""
        return await self._client._run(self._client._get_job(job_id))

    async def wait(
        self,
        job_id: str,
        *,
        interval: Optional[float] = None,
        timeout: float = DEFAULT_WAIT_TIMEOUT,
    ) -> AsyncJob:
        """Poll a job until it is completed and return it. See ``Jobs.wait``."""
        return await self._client._run(self._client._wait(job_id, interval, timeout))


class AsyncAccountResource:
    """``client.account`` of ``AsyncCompressor``."""

    def __init__(self, client: AsyncCompressor) -> None:
        self._client = client

    async def get(self) -> Account:
        """Return the account of the API key, its per-file limit and its quota."""
        return await self._client._run(self._client._get_account())
