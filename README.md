# Compressor Python SDK

[![PyPI](https://img.shields.io/pypi/v/compressor-app.svg)](https://pypi.org/project/compressor-app/) [![Python versions](https://img.shields.io/pypi/pyversions/compressor-app.svg)](https://pypi.org/project/compressor-app/) [![CI](https://github.com/compressor-app/compressor-python/actions/workflows/ci.yml/badge.svg)](https://github.com/compressor-app/compressor-python/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

> **Try Compressor free.** Every account starts with 200 MB of compression and full API access. No credit card needed. [Create a free account](https://app.compressor.app/signup?utm_source=github&utm_medium=readme&utm_campaign=compressor-python)

The official Python SDK for the [Compressor API](https://compressor.app/docs/api/getting-started).
Compress, convert and resize images, video, audio, documents and other files.

- Sync client (`Compressor`) and asyncio client (`AsyncCompressor`) with the same surface
- Fully typed, including the request options
- Retries, idempotency keys and job polling built in
- One dependency: [httpx](https://www.python-httpx.org)

[Overview and recipes](https://compressor.app/integrations/python) · [Documentation](https://compressor.app/docs/api/getting-started) · [SDK guide](https://compressor.app/docs/api/sdks) · [OpenAPI description](https://compressor.app/openapi.yaml) · [API keys](https://app.compressor.app) · [Help](https://compressor.app/help)

## Install

```sh
pip install compressor-app
```

The package on PyPI is `compressor-app` and the import name is `compressor_app`.

## Quick start

```python
from compressor_app import Compressor

client = Compressor(api_key="your-api-key")  # or set COMPRESSOR_API_KEY

job = client.upload("photo.jpg", {"image": {"compression": "high"}})

print(job.output.size, job.saved_percent)  # 257042 56.3
job.download("photo.min.jpg")
```

With asyncio:

```python
import asyncio
from compressor_app import AsyncCompressor


async def main() -> None:
    async with AsyncCompressor() as client:
        job = await client.upload("photo.jpg")
        await job.download("photo.min.jpg")


asyncio.run(main())
```

Everything below is shown with the sync client. `AsyncCompressor` has the same
methods; put `await` in front of each call, including `job.download()` and
`job.content()`.

## Upload a file

`upload` takes a path, `bytes`, or a binary file object.

```python
job = client.upload(
    "video.mov",
    {
        "video": {
            "resize": {"mode": "cover", "width": 1280, "height": 720},
            "output": {"format": "mp4", "codec": "h264"},
        },
    },
)

job = client.upload(image_bytes, filename="avatar.png")

with open("report.docx", "rb") as f:
    job = client.upload(f, {"document": {"output": {"format": "pdf"}}})
```

`filename` sets the name sent to the API. Without it the name comes from the
path or the file object, and falls back to `file`.

A seekable file object is always sent from its start.

## Fetch a file by URL

`fetch` has the API download the file for you.

```python
job = client.fetch(
    "https://www.example.com/image.png",
    {
        "image": {"output": {"format": "avif"}},
        "headers": {"x-api-token": "abc123"},  # sent to example.com
    },
)
```

## Options

The second argument of `upload` and `fetch` is the API's own options object,
unchanged: `image`, `video`, `audio`, `document`, `store`, `webhook`, `async`,
and `headers` for `fetch`. See the
[API documentation](https://compressor.app/docs/api/getting-started) for every
setting.

It is a plain `dict`. `async` is a keyword in Python, so there are no keyword
arguments for the options. The `TypedDict`s in `compressor_app.types`
(`ProcessingOptions`, `FetchOptions`, `ImageOptions`, ...) describe it for type
checkers and editors.

```python
from compressor_app.types import ProcessingOptions

options: ProcessingOptions = {
    "image": {"compression": "ultra"},
    "store": {"id": "Xk29fLq8Zt", "bucket": "my-bucket", "region": "eu-central-1"},
}
```

## The job

`upload`, `fetch`, `jobs.get` and `jobs.wait` return a `Job`
(`AsyncJob` from the async client).

| Attribute | |
|---|---|
| `id` | the job ID |
| `status` | `enqueued`, `processing`, `completed` or `failed` |
| `url` | where the processed file is; works for 2 hours unless `store` was used |
| `input`, `output` | `FileInfo` with `name`, `type`, `format`, `mime`, `size`, `sha1` |
| `error` | `JobError` with `code` and `message` when the job failed, else `None` |
| `saved_bytes`, `saved_percent` | the saving; `None` unless the job is completed |
| `raw` | the response as the API sent it |

`job.download(path)` streams the file to disk and returns the path.
`job.content()` returns it as `bytes`. Both need a completed job.

## Asynchronous jobs and webhooks

By default `upload` and `fetch` return a completed job. When the API handles a
request in the background by itself (files over 32 MB, or a synchronous request
that ran past 10 minutes), the SDK polls until the job is done, so you still
get a completed job back.

If you ask for background processing, with `"async": True` or a `webhook`, the
call returns at once with an `enqueued` job and does not poll.

```python
job = client.upload("movie.mp4", {"async": True})
print(job.status)  # enqueued

job = client.jobs.wait(job.id)  # poll until completed
job = client.jobs.get(job.id)  # or check once; never raises for a failed job
```

`jobs.wait(job_id, interval=None, timeout=900)` polls after 1 second, then
backs off to at most 5 seconds between polls. It raises `JobFailedError` if the
job fails and `WaitTimeoutError` after `timeout` seconds.

With a webhook, the API posts the result to your URL:

```python
client.fetch(
    "https://www.example.com/movie.mp4",
    {
        "webhook": {"url": "https://example.com/webhooks/compressor"},
    },
)
```

Verify each delivery with the webhook signing secret from the Webhooks page of
the dashboard. `webhooks.verify` needs no client and no API key. Pass it the
raw request body, exactly as received.

```python
from flask import Flask, request
from compressor_app import WebhookVerificationError, webhooks

app = Flask(__name__)


@app.post("/webhooks/compressor")
def compressor_webhook():
    try:
        job = webhooks.verify(
            request.get_data(),
            request.headers.get("Compressor-Signature"),
            WEBHOOK_SECRET,
        )
    except WebhookVerificationError:
        return "", 400

    if job.status == "completed":
        job.download(f"/data/{job.output.name}")
    else:
        print(job.error.code, job.error.message)
    return "", 204
```

`verify(payload, signature_header, secret, tolerance=300)` returns the `Job`
of the delivery. It rejects a malformed header, a wrong signature, and a
timestamp more than `tolerance` seconds away from the current time. The job it
returns is a sync `Job`; in asyncio code, use `await client.jobs.get(job.id)`
to get an `AsyncJob`.

## Account

```python
account = client.account.get()

account.account.max_file_size  # 128000000
account.key.name  # "Production"
account.quota.remaining  # 48126798558; quota is None for usage-billed accounts
```

## Errors

A call returns a value or raises. Every error derives from `CompressorError`.

```python
from compressor_app import (
    APIConnectionError,
    APIError,
    JobFailedError,
    RateLimitError,
    ValidationError,
)

try:
    job = client.upload("photo.jpg", {"image": {"resize": {"mode": "cover", "width": 640}}})
except ValidationError as e:
    for item in e.errors:
        print(item["field"], item["message"])
except RateLimitError as e:
    print("retry in", e.retry_after, "seconds")
except JobFailedError as e:
    print(e.job.id, e.code, e.message)
except APIError as e:
    print(e.status, e.code, e.message, e.request_id)
except APIConnectionError:
    print("network problem")
```

`APIError` has `status`, `code`, `message`, `request_id` and `body`. Branch on
`code`, which is stable, not on `message`. Its subclasses follow the HTTP status:

| Status | Class |
|---|---|
| 400 | `BadRequestError` |
| 401 | `AuthenticationError` |
| 402 | `QuotaExceededError` |
| 403 | `PermissionDeniedError` |
| 404 | `NotFoundError` |
| 409 | `ConflictError` |
| 413 | `FileTooLargeError` |
| 415 | `UnsupportedMediaError` |
| 422 | `UnprocessableEntityError`; `ValidationError` (with `errors`) for the code `validation_failed` |
| 429 | `RateLimitError` (with `retry_after`) |
| 500 and above | `InternalServerError` |

Other errors:

| Class | |
|---|---|
| `APIConnectionError` | the request got no response (network failure) |
| `APITimeoutError` | the request timed out; a subclass of `APIConnectionError` |
| `JobFailedError` | a job ended as `failed`; has `job`, `code`, `message` |
| `WaitTimeoutError` | `jobs.wait` gave up; has `job_id`. The job may still finish |
| `WebhookVerificationError` | a webhook delivery failed verification |

The two network errors are called `APIConnectionError` and `APITimeoutError`
in this SDK, not `ConnectionError` and `TimeoutError` as in the other
Compressor SDKs, because Python has builtins with those names.

Wrong arguments raise the builtin errors: `FileNotFoundError` for a path that
does not exist, `ValueError` for an empty URL, `TypeError` for a file of the
wrong type.

## Retries, timeouts and idempotency

**Retries.** A request is retried up to 2 times on network errors, timeouts
and the statuses 408, 409, 429, 500, 502 and 503. The wait is
`0.5 s × 2^attempt` with jitter, capped at 8 seconds. For 409 and 429 the wait is the
`Retry-After` header when the response has one; if that is more than 60 seconds the SDK
raises the error instead of waiting. Other 4xx statuses are not retried.

An upload from a file object that is not seekable (a pipe, a socket) cannot be
sent twice and is not retried. A seekable file object is rewound before a retry.

**Timeouts.** `upload` and `fetch` allow 630 seconds, because the API can hold
a synchronous request for 10 minutes. Everything else allows 30 seconds.
A timeout you set replaces both.

**Idempotency.** Every `upload` and `fetch` carries an `Idempotency-Key`
header, generated once per call and reused on its retries, so a retry never
runs or bills a job twice. Pass your own to make a call safe to repeat across
processes or restarts:

```python
job = client.upload("photo.jpg", idempotency_key=f"order-{order.id}-photo")
```

A repeated request with the same key within 24 hours returns the first
response.

Per call, `upload` and `fetch` take these keyword arguments:

```python
client.upload(
    "photo.jpg",
    {"image": {"compression": "high"}},
    filename="photo.jpg",  # upload only
    idempotency_key="...",
    timeout=120,
    max_retries=0,
)
```

## Configuration

```python
import httpx
from compressor_app import Compressor

client = Compressor(
    api_key="your-api-key",  # default: the COMPRESSOR_API_KEY environment variable
    base_url="https://api.compressor.app",  # default
    timeout=60,  # seconds, for every request; default 630 / 30
    max_retries=2,  # default
    http_client=httpx.Client(proxy="http://localhost:8080"),  # optional
)
```

Without an API key in either place the constructor raises `CompressorError`.

`http_client` takes your own `httpx.Client` (`httpx.AsyncClient` for
`AsyncCompressor`), for proxies, custom transports or tests. The SDK does not
close a client you supply.

Close the client when you are done, or use it as a context manager:

```python
with Compressor() as client:
    ...

client.close()  # await client.close() for AsyncCompressor
```

`AsyncCompressor` runs on asyncio. When a path or file object is uploaded
through it, the file is read with ordinary blocking reads.

## Requirements

- Python 3.9 or newer
- httpx 0.25 or newer

## Development

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/ruff check .
.venv/bin/mypy --strict src
```

## API documentation

The SDK follows the API one to one, so the API documentation is also the reference for every option:

| Topic | Page |
| --- | --- |
| Uploading a file | [File Upload](https://compressor.app/docs/api/requests/file-upload) |
| Processing a file from a URL | [File Fetch](https://compressor.app/docs/api/requests/file-fetch) |
| Results and errors | [Response Format](https://compressor.app/docs/api/responses/response-format) |
| Background jobs | [Async Processing](https://compressor.app/docs/api/async-workflows/async-processing), [Polling](https://compressor.app/docs/api/async-workflows/polling) |
| Webhooks and signatures | [Webhooks](https://compressor.app/docs/api/async-workflows/webhooks) |
| Images, video, audio, documents | [Images](https://compressor.app/docs/api/processing/images), [Video](https://compressor.app/docs/api/processing/video), [Audio](https://compressor.app/docs/api/processing/audio), [Documents](https://compressor.app/docs/api/processing/documents) |
| Saving results to your own bucket | [External Storage](https://compressor.app/docs/api/storage) |

## Other SDKs

- [Node.js / TypeScript](https://github.com/compressor-app/compressor-node)
- [PHP](https://github.com/compressor-app/compressor-php)
- [Go](https://github.com/compressor-app/compressor-go)
- [Ruby](https://github.com/compressor-app/compressor-ruby)

Any other language can call the API directly; see the [documentation](https://compressor.app/docs/api/getting-started) or generate a client from the [OpenAPI description](https://compressor.app/openapi.yaml).

## Support

Questions and bug reports are welcome in this repository's issues, or through the [Help Center](https://compressor.app/help). When reporting a failed request, include the request ID from the error.

## License

MIT. See [LICENSE](LICENSE).
