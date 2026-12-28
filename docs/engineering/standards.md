# LedgerLens Engineering Standards

These standards were agreed before the build started. Every feature follows them. A change that needs to break one of them needs an ADR in `docs/adr/` first.

Scope: LedgerLens is single-tenant (one company). Design targets are about 2,000 users and ten times the SOW ceilings (5,000 contracts, 50,000 invoices), with documents of any length.

Words used here: MUST means required and checked by CI or review. SHOULD means the default; deviations are explained in the PR.

---

## 1. Architecture

- The backend is a modular monolith (ADR 0001): one deployable API process and one worker process built from the same package.
- Package layout:

  ```
  backend/ledgerlens/
    core/       config, db session, auth, permissions, audit, logging, ids, money, errors, outbox, queue
    ai/         ModelClient, providers, prompts, embeddings, rerank, extraction helpers
    modules/    one package per business module (documents, contracts, vendors, budgets, invoices,
                allocations, alerts, search, chat, connectors, admin, ...)
      <module>/
        api/         FastAPI routers and Pydantic request/response schemas. No business logic.
        service/     use cases: transactions, authorization, audit, calls to other modules' services
        repository/  SQL only (SQLAlchemy Core or ORM). No business rules.
        domain/      pure logic and value objects. No I/O, no framework imports.
    api/        app factory, middleware, router registration, OpenAPI export
    worker/     queue consumer, pipeline runner, scheduler
  ```

- Dependency direction: `api` and `worker` may import `modules`; `modules` may import `ai` and `core`; `ai` may import `core`; `core` imports nothing from LedgerLens above it.
- Modules talk to each other only through the other module's `service` interface (functions or protocols exported from `modules/<x>/service/__init__.py`). No module imports another module's `repository`, `domain` internals or tables.
- Inside a module: `api -> service -> repository / domain`. `domain` imports nothing else from the module.
- These rules MUST be enforced by import-linter contracts in `backend/pyproject.toml` and run in `make lint` and CI.
- Cloud seams: object store, queue, scheduler, mail, identity provider, model provider, embeddings, rerank, text extraction and connectors sit behind small interfaces in `core` or `ai`, so the AWS phase is a swap of implementations.

## 2. API

- REST under `/api/v1`. Resource paths are plural and kebab-case (`/api/v1/budget-lines`). Actions that are not CRUD use a sub-resource verb (`POST /api/v1/allocations/{id}/reversals`).
- OpenAPI 3.1 is generated from the code and committed as `backend/openapi.json` (`make openapi`). CI fails if the committed file is stale, and `oasdiff` reports breaking changes against the base branch.
- JSON bodies use camelCase. Pydantic models use snake_case in Python with a camelCase alias generator.
- Identifiers are UUIDv7 strings.
- Money is `{"amount": "1234.5000", "currency": "EUR"}`. `amount` is a decimal string, never a float. Dates are ISO `YYYY-MM-DD` without time zones; timestamps are RFC 3339 UTC.
- Lists use cursor pagination: `?limit=50&cursor=...`, response `{"items": [...], "nextCursor": "..." | null}`. Maximum `limit` is 200.
- Errors use RFC 9457 Problem Details (`application/problem+json`) with `type`, `title`, `status`, `detail`, `instance` and a stable machine `code` (for example `contract.not_found`, `allocation.over_budget_reason_required`). Validation errors add an `errors` array with JSON pointers.
- Concurrency: resources return an `ETag` (from `row_version`). Updates require `If-Match`; a mismatch returns 412 `precondition_failed`. A missing `If-Match` on update returns 428.
- Idempotency: create and commit POSTs (uploads, imports, allocation confirms, exports) accept an `Idempotency-Key` header. A repeat with the same key and body returns the original response; with a different body it returns 422 `idempotency.key_reused`.
- Long work returns 202 with `Location: /api/v1/jobs/{id}`. Job status is polled there or streamed.
- Server-Sent Events are used for chat token streaming and job progress.
- Rate limits return 429 with `Retry-After`.
- Bulk endpoints accept up to 500 items and return per-item results (`{"results": [{"index": 0, "status": 201, "id": "..."} | {"index": 1, "status": 422, "problem": {...}}]}`).
- Every route declares a permission (section 6). The app MUST refuse to start if a route has none.

## 3. Versioning

- The public API is versioned in the path (`/api/v1`). Additive changes (new optional fields, new endpoints) stay in v1. Breaking changes need a new version or a documented deprecation with a `Deprecation` and `Sunset` header.
- Database migrations are Alembic revisions, forward-only in production. Each migration is backward compatible with the previous app release (expand, migrate data, contract in a later release).
- Prompts are versioned folders (`ai/prompts/<name>/v<N>/` with `meta.json`, `system.md`, `user.md`, a strict `schema.json` and `cases.json` eval cases). The version is stored on every AI output.
- Model ids are pinned in config. Changing a model id or prompt version requires a `make eval` run that holds or improves the scores.
- Embeddings store `embed_model` and dimensions per chunk; switching models runs a re-embed job.
- Releases follow semantic versioning on the app; commits follow Conventional Commits; trunk-based development with short-lived branches.

## 4. Data

- PostgreSQL 16 with pgvector. One database, one schema per environment.
- Every table has: `id uuid` (UUIDv7, generated in the app), `created_at timestamptz`, `updated_at timestamptz`, `created_by uuid`, `updated_by uuid`, `row_version integer` (incremented on every update, used for ETags).
- Money columns are `numeric(19,4)` with a sibling `currency char(3)` column. Python uses `Decimal`, never float.
- No hard deletes. Rows are archived (`archived_at`, `archived_by`) or superseded. Retention jobs archive and write audit rows.
- Row-level security by department is enabled on every table holding department-scoped data, as a backstop behind the service-layer checks. The app sets `app.user_id`, `app.roles` and `app.departments` per transaction with `SET LOCAL`.
- The allocation ledger and `audit_log` are append-only, enforced by grants (the app role has no UPDATE or DELETE on them). Balances are computed from the ledger in views. Reversals are new rows.
- `audit_log` records every data change with actor, action, entity, before and after values, request id. It is written in the same transaction as the change.
- `access_log` (separate table) records reads of sensitive resources (document views, downloads, exports, chat sources shown).
- Each feature's migration adds only the tables that feature needs.
- Indexes are added with the query that needs them. Large-table migrations use `CREATE INDEX CONCURRENTLY` in a separate migration.

## 5. Jobs and events

- Domain events that other modules or the worker react to are written to an `outbox` table in the same transaction as the change. A relay moves them to the job queue.
- The job queue is a Postgres table consumed with `SELECT ... FOR UPDATE SKIP LOCKED` (ADR 0004). No external broker locally.
- Every job has an idempotency key. Pipeline steps use `(file_sha256, step_name, step_version)`. A step that already succeeded for the key is skipped.
- Retries use exponential backoff with full jitter and a per-job-type maximum attempt count. Jobs that exhaust attempts go to the dead-letter state with the last error, visible in admin.
- The pipeline runner stores each step's input and output references, status and timing, so any step can be retried alone.
- The scheduler runs inside the worker. Each schedule takes a Postgres advisory lock, so only one worker runs it. Each run records its window; a run after downtime catches up on missed windows.
- Job handlers are safe to run twice and never hold a transaction open while calling external services.

## 6. Security

- Identity: OIDC (ADR 0003). Local development uses a mock OIDC provider with seeded users. Production uses Microsoft Entra ID. IdP groups map to roles (Admin, Owner, Finance, Viewer) and departments through a configured mapping.
- Authorization is deny by default. Each route declares a permission string (for example `contracts:read`, `allocations:confirm`). A permission matrix test is generated from route metadata and checks every route against every role.
- Department filtering happens in SQL for every query over documents, search results, chat retrieval and exports. RLS is the backstop. The model never sees a chunk the user cannot see.
- Input is validated at the API boundary with Pydantic. Uploads are checked by content type sniffing, size limit, page limit, and encryption check before processing.
- Document text is untrusted data. It is passed to models as data inside delimited blocks, never as instructions. Chat tools are read-only and parameterised; there is no free-form SQL.
- Secrets come from environment variables locally and a secrets manager later. `.env` is git-ignored. gitleaks runs in pre-commit and CI.
- SQL is parameterised. No string-built SQL with user input.
- Security headers on the API (CSP for any served HTML, `X-Content-Type-Options`, `Referrer-Policy`), strict CORS allow list, session cookies (if introduced, see the ADR 0003 amendment) `HttpOnly`, `Secure`, `SameSite=Lax`. The built SPA carries a CSP (`web/vite.config.ts`).
- bandit, pip-audit and pnpm audit run in CI. High findings fail the build.
- Least privilege: the app database role owns no tables; migrations run as a separate role.

## 7. Observability

- Logs are structured JSON (structlog) with `request_id`, `trace_id`, `user_id`, `module`, `event`. Logs never contain document content, extracted values, prompts or model outputs; they may contain ids, counts, timings and hashes.
- Every request gets a `request_id` (accepted from `X-Request-Id` or generated) returned in the response header and in Problem Details.
- OpenTelemetry traces for HTTP, database and model calls. The exporter is configured by `OTEL_EXPORTER_OTLP_ENDPOINT`; no exporter means traces are dropped.
- Prometheus metrics at `/metrics`: request counts and latency, job queue depth and age, job failures, model call latency, tokens and cost.
- Health: `/health/live` (process is up) and `/health/ready` (database reachable, migrations at head, object store reachable).
- Model usage (tokens, cost, latency, model id, prompt version) is recorded per call in the database for cost reports and the daily spend cap.

## 8. AI

- All model calls go through `ai.ModelClient`. Providers implement one interface: `AnthropicProvider` now, `BedrockProvider` in the AWS phase, `RecordedProvider` for tests and CI.
- Recorded-response mode replays stored responses keyed by a hash of (model id, prompt version, input). Tests and `make eval` run without a live key. `make record` refreshes recordings when `ANTHROPIC_API_KEY` is set.
- Every call that returns data uses a strict JSON schema with `additionalProperties: false`, validated in code after the call. No free-text parsing.
- Prompts are versioned files with their schema and at least one eval case each. A prompt change ships only if `make eval` holds or improves.
- Every AI output row stores `model_id`, `prompt_version` and the input hash.
- Every extracted value stores page, exact quote and bounding box. Code verifies the quote exists on the page; if not, the value is null and goes to review.
- Confidence is computed, not self-reported: quote found, value parses, business rules pass, second independent pass agrees.
- Text extraction runs locally first: pdfplumber and pypdfium2 words with coordinates; OCR fallback for pages without a text layer. Textract is an AWS-phase option behind the same interface.
- Embeddings and rerank are behind interfaces (ADR 0005), with a deterministic hash embedder for offline tests.
- Guardrails: retries with backoff and jitter (tenacity), timeouts, a daily spend cap (`LLM_DAILY_SPEND_CAP`), a per-user chat rate limit (`CHAT_RATE_LIMIT_PER_MIN`), and concurrency caps for bulk work.

## 9. Quality

- Python: ruff (lint and format), mypy `--strict`, import-linter. TypeScript: `strict` mode, eslint, prettier, `tsc --noEmit`.
- Tests:
  - unit (pytest, hypothesis for dates and money, freezegun for time),
  - integration against a real Postgres with pgvector,
  - API contract tests with httpx against the OpenAPI spec,
  - permission matrix over every route,
  - AI eval (`make eval`) in recorded mode, failing on score drops,
  - web component tests (Vitest, React Testing Library),
  - end to end (Playwright per role, with axe accessibility checks).
- Coverage target: 85% lines on `domain` and `service` packages. Coverage is reported, not gamed.
- Every feature ships with its tests. Main stays green. One feature per commit.
- pre-commit runs ruff, prettier, gitleaks and basic file checks.
- PRs use the template in `.github/pull_request_template.md` and need one reviewer from CODEOWNERS.

## 10. Frontend

- React 18, TypeScript strict, Vite, Mantine, TanStack Query, react-router, react-pdf.
- Folder layout mirrors backend modules:

  ```
  web/src/
    app/            providers, router, layout shell, theme, error boundary
    features/<module>/  pages, components, hooks, queries for that module
    components/     shared presentational components
    api/generated/  TypeScript client generated from backend/openapi.json (make gen-client)
    api/            thin wrappers: fetch client, Problem Details parsing, auth
  ```

- Only the generated API client talks to the backend. No hand-written fetch calls to API paths.
- TanStack Query keys follow `[module, resource, params]`, for example `['contracts', 'list', filters]`, `['contracts', 'detail', id]`. Mutations invalidate by prefix.
- Problem Details map to UI states: 401 to re-login, 403 to a "no access" state with no hint of the resource, 404 to "not found", 409/412 to "changed by someone else, reload", 422 to field errors, 429 to "try again in N seconds", 5xx to a retry state with the request id.
- Each page has its own error boundary. Loading states use skeletons; empty states explain the next action.
- Accessibility: WCAG 2.1 AA. Keyboard navigation for every action, visible focus, labelled controls, 4.5:1 contrast, axe checks in Playwright with no serious or critical violations.
- Enterprise-grade UI: consistent Mantine theme and spacing scale, dense data tables with sorting, filtering, column visibility and pagination, clear typography, role-aware navigation, light and dark themes, responsive down to 1280 px laptop widths and usable on tablets.
- Money and dates are formatted with `Intl` using the user's locale; currency is always shown.
