"""Typed models for the API's responses.

Field names are the API's own (``max_file_size``, ``sha1``, ...). Every model
keeps the decoded response in ``raw``.
"""

from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Generic, Mapping, Optional, TypeVar, Union, cast

import httpx

from ._version import USER_AGENT
from .errors import APIConnectionError, APITimeoutError, CompressorError, error_from_response
from .types import FileType, JobStatus

StrPath = Union[str, "os.PathLike[str]"]

_HttpT = TypeVar("_HttpT", httpx.Client, httpx.AsyncClient)

DEFAULT_DOWNLOAD_TIMEOUT = 30.0
_CHUNK_SIZE = 64 * 1024


@dataclass(frozen=True)
class FileInfo:
    """A file, before or after processing."""

    name: str
    type: FileType
    format: str
    mime: Optional[str]
    size: int
    sha1: str

    @classmethod
    def _from_dict(cls, data: Mapping[str, Any]) -> FileInfo:
        return cls(
            name=str(data.get("name", "")),
            type=cast(FileType, data.get("type", "")),
            format=str(data.get("format", "")),
            mime=data.get("mime"),
            size=int(data.get("size", 0)),
            sha1=str(data.get("sha1", "")),
        )


@dataclass(frozen=True)
class JobError:
    """Why a job failed."""

    code: str
    message: str


class _BaseJob(Generic[_HttpT]):
    """The fields and helpers shared by ``Job`` and ``AsyncJob``."""

    id: str
    status: JobStatus
    url: Optional[str]
    input: Optional[FileInfo]
    output: Optional[FileInfo]
    error: Optional[JobError]
    raw: Dict[str, Any]

    def __init__(
        self,
        data: Mapping[str, Any],
        *,
        http_client: Optional[_HttpT] = None,
        timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
    ) -> None:
        self.raw = dict(data)
        self.id = str(data.get("id", ""))
        # A synchronous 200 result has no status field: it is a finished job.
        self.status = cast(JobStatus, data.get("status") or "completed")
        url = data.get("url")
        self.url = url if isinstance(url, str) else None
        input_ = data.get("input")
        output = data.get("output")
        self.input = FileInfo._from_dict(input_) if isinstance(input_, dict) else None
        self.output = FileInfo._from_dict(output) if isinstance(output, dict) else None
        error = data.get("error")
        self.error = (
            JobError(code=str(error.get("code", "")), message=str(error.get("message", "")))
            if isinstance(error, dict)
            else None
        )
        self._http: Optional[_HttpT] = http_client
        self._timeout = timeout

    @property
    def saved_bytes(self) -> Optional[int]:
        """Input size minus output size, or ``None`` when the job is not completed."""
        if self.status != "completed" or self.input is None or self.output is None:
            return None
        return self.input.size - self.output.size

    @property
    def saved_percent(self) -> Optional[float]:
        """The saving as a percentage of the input size, to one decimal.

        ``None`` when the job is not completed.
        """
        saved = self.saved_bytes
        if saved is None or self.input is None:
            return None
        if self.input.size <= 0:
            return 0.0
        return round(saved / self.input.size * 100, 1)

    def _download_url(self) -> str:
        if self.status != "completed" or not self.url:
            raise CompressorError(
                f"Job {self.id} has no file to download: its status is '{self.status}', "
                "not 'completed'"
            )
        return self.url

    def __repr__(self) -> str:
        return f"<{type(self).__name__} id={self.id!r} status={self.status!r}>"


def _download_error(exc: httpx.HTTPError) -> APIConnectionError:
    if isinstance(exc, httpx.TimeoutException):
        return APITimeoutError("The download timed out")
    return APIConnectionError(f"The download failed: {exc}")


def _remove_quietly(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


class Job(_BaseJob[httpx.Client]):
    """A job, in any of its four states."""

    def download(self, path: StrPath) -> Path:
        """Stream the processed file to ``path`` and return the path.

        Only valid when ``status`` is ``completed``. The request carries no
        API key: ``url`` is a signed storage link.
        """
        url = self._download_url()
        target = Path(path)
        try:
            with target.open("wb") as out:
                self._stream(url, out.write)
        except BaseException:
            _remove_quietly(target)
            raise
        return target

    def content(self) -> bytes:
        """Download the processed file and return it as bytes."""
        chunks = bytearray()
        self._stream(self._download_url(), chunks.extend)
        return bytes(chunks)

    def _stream(self, url: str, write: Any) -> None:
        http = self._http or httpx.Client()
        try:
            with http.stream(
                "GET",
                url,
                headers={"User-Agent": USER_AGENT},
                follow_redirects=True,
                timeout=self._timeout,
            ) as response:
                if not response.is_success:
                    response.read()
                    raise error_from_response(
                        response.status_code, response.headers, response.content
                    )
                for chunk in response.iter_bytes(_CHUNK_SIZE):
                    write(chunk)
        except httpx.HTTPError as exc:
            raise _download_error(exc) from exc
        finally:
            if self._http is None:
                http.close()


class AsyncJob(_BaseJob[httpx.AsyncClient]):
    """A job returned by ``AsyncCompressor``. ``download`` and ``content`` are awaitable."""

    async def download(self, path: StrPath) -> Path:
        """Stream the processed file to ``path`` and return the path.

        Only valid when ``status`` is ``completed``. The request carries no
        API key: ``url`` is a signed storage link.
        """
        url = self._download_url()
        target = Path(path)
        try:
            with target.open("wb") as out:
                await self._stream(url, out.write)
        except BaseException:
            _remove_quietly(target)
            raise
        return target

    async def content(self) -> bytes:
        """Download the processed file and return it as bytes."""
        chunks = bytearray()
        await self._stream(self._download_url(), chunks.extend)
        return bytes(chunks)

    async def _stream(self, url: str, write: Any) -> None:
        http = self._http or httpx.AsyncClient()
        try:
            async with http.stream(
                "GET",
                url,
                headers={"User-Agent": USER_AGENT},
                follow_redirects=True,
                timeout=self._timeout,
            ) as response:
                if not response.is_success:
                    await response.aread()
                    raise error_from_response(
                        response.status_code, response.headers, response.content
                    )
                async for chunk in response.aiter_bytes(_CHUNK_SIZE):
                    write(chunk)
        except httpx.HTTPError as exc:
            raise _download_error(exc) from exc
        finally:
            if self._http is None:
                await http.aclose()


@dataclass(frozen=True)
class AccountInfo:
    id: str
    max_file_size: Optional[int]
    """The largest file the plan accepts, in bytes. ``None``: no plan limit (128 MiB applies)."""


@dataclass(frozen=True)
class KeyInfo:
    name: str
    prefix: str


@dataclass(frozen=True)
class Quota:
    """This month's quota, in bytes of input."""

    limit: int
    used: int
    remaining: int
    resets_at: Optional[int]


@dataclass(frozen=True)
class Account:
    """The account and key a request was authenticated with."""

    id: str
    """The ID of the request that returned this account."""
    account: AccountInfo
    key: KeyInfo
    quota: Optional[Quota]
    """``None`` for accounts that are billed by usage and have no quota."""
    raw: Dict[str, Any]

    @classmethod
    def _from_dict(cls, data: Mapping[str, Any]) -> Account:
        account = data.get("account") if isinstance(data.get("account"), dict) else {}
        key = data.get("key") if isinstance(data.get("key"), dict) else {}
        quota = data.get("quota")
        assert isinstance(account, dict) and isinstance(key, dict)
        return cls(
            id=str(data.get("id", "")),
            account=AccountInfo(
                id=str(account.get("id", "")),
                max_file_size=account.get("max_file_size"),
            ),
            key=KeyInfo(name=str(key.get("name", "")), prefix=str(key.get("prefix", ""))),
            quota=(
                Quota(
                    limit=int(quota.get("limit", 0)),
                    used=int(quota.get("used", 0)),
                    remaining=int(quota.get("remaining", 0)),
                    resets_at=quota.get("resets_at"),
                )
                if isinstance(quota, dict)
                else None
            ),
            raw=dict(data),
        )
