# ADR 0002: API conventions

- Status: Accepted
- Date: 2026-12-28

## Context

The React SPA calls the FastAPI backend directly (no BFF). Connectors and future integrations may call the same API. We need one set of rules so every module's endpoints look the same, generated clients stay stable, and errors map to predictable UI states.

## Decision

- REST under `/api/v1`, plural kebab-case resources, OpenAPI 3.1 generated from code and committed as `backend/openapi.json`. The web client is generated from it.
- camelCase JSON, UUIDv7 ids, money as `{amount: decimal string, currency}`, ISO dates.
- Cursor pagination (`limit`, `cursor`, `nextCursor`).
- RFC 9457 Problem Details with stable `code` values for every error.
- Optimistic concurrency with `ETag` from `row_version` and `If-Match` (412 on mismatch, 428 when missing).
- `Idempotency-Key` on create and commit POSTs.
- 202 with `/api/v1/jobs/{id}` for long work; SSE for chat streaming and job progress.
- 429 with `Retry-After` for rate limits.
- Bulk endpoints with per-item results.
- Every route declares a permission; the app refuses to start otherwise.

Details are in `docs/engineering/standards.md` section 2.

## Consequences

- Breaking changes are visible in review through the committed spec and `oasdiff` in CI.
- The frontend has a single error-handling path for Problem Details.
- Endpoint authors carry some extra work (ETags, idempotency keys), handled by shared helpers in `core`.
