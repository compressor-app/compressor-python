# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-07

### Added

- `Compressor` and `AsyncCompressor` clients with `upload`, `fetch`,
  `jobs.get`, `jobs.wait` and `account.get`.
- `Job.download()`, `Job.content()`, `saved_bytes` and `saved_percent`.
- `webhooks.verify()` to check the `Compressor-Signature` header.
- Typed errors, automatic retries with backoff (honouring `Retry-After` on 409 and 429), and an `Idempotency-Key` on
  every `POST`.
- `TypedDict`s for all processing options.
