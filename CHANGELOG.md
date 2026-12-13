# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.1](https://github.com/compressor-app/compressor-python/compare/v0.1.0...v0.1.1) (2026-12-13)


### Documentation

* link to the integration page ([d23b02c](https://github.com/compressor-app/compressor-python/commit/d23b02c810d97b07ec56dade060e815594c90506))
* say that every account starts with 200 MB free and API access ([6af2962](https://github.com/compressor-app/compressor-python/commit/6af2962da03bf9b916bfe8d82a5eda3b6f535db0))
* the webhook signing secret is on the Webhooks page ([0a2052b](https://github.com/compressor-app/compressor-python/commit/0a2052b413dc42d2c1494a37082a31fa7fc09915))

## [0.1.0] - 2026-12-07

### Added

- `Compressor` and `AsyncCompressor` clients with `upload`, `fetch`,
  `jobs.get`, `jobs.wait` and `account.get`.
- `Job.download()`, `Job.content()`, `saved_bytes` and `saved_percent`.
- `webhooks.verify()` to check the `Compressor-Signature` header.
- Typed errors, automatic retries with backoff (honouring `Retry-After` on 409 and 429), and an `Idempotency-Key` on
  every `POST`.
- `TypedDict`s for all processing options.
