# LedgerLens runbook

Operating LedgerLens locally (and the parts that carry over to staging and production). Commands
run from the repository root; `make help` lists them all.

## Processes

| Process | Command | What it does |
| --- | --- | --- |
| API | `make dev` (or `cd backend && uv run uvicorn ledgerlens.api.app:app`) | REST API, mock OIDC provider in local/test, SSE for chat and job progress |
| Worker | `make worker` (part of `make dev`) | Job queue consumer (SKIP LOCKED), outbox relay and the advisory-lock scheduler |
| Web | `make dev` (or `cd web && pnpm dev`) | Vite dev server; proxies `/api` and `/health` to the API |
| Postgres | `make up` / `make down` | Postgres 16 + pgvector (Docker Compose, or `scripts/local_services.sh`) |

Health: `GET /health/live` (process up) and `GET /health/ready` (database reachable and the
schema at the latest migration). Metrics: `GET /metrics` (Prometheus). Logs are JSON lines with
`request_id`, `trace_id`, `user_id` and `module`; they never contain document text.

## Scheduled jobs

| Schedule | Job type | Interval | Catch-up |
| --- | --- | --- | --- |
| `alerts-daily` | `alerts.daily` | 1 day | yes, up to 31 missed days |
| `connectors-sync-due` | `connectors.sync_due` | 5 minutes | no; queues `connectors.sync` for each enabled connector whose next sync is due |
| `retention-daily` | `admin.retention` | 1 day | no (the next run archives whatever is due) |
| `idempotency-cleanup` | `system.idempotency_cleanup` | 1 hour | no |

Only one worker runs a schedule window (`pg_try_advisory_xact_lock` plus a unique row per
window in `scheduler_runs`), so several workers are safe.

## Jobs and dead letters

**Admin > Jobs** lists every job with status, attempts and the last error. Failed jobs retry with
exponential backoff and full jitter (`core/jobs.py`); a throttled connector sync waits at least
the source's Retry-After. After `max_attempts` a job is `dead` with a dead-letter reason. Fix the
cause, then press **Retry** (or `POST /api/v1/jobs/{id}/retries`); the job gets a fresh set of
attempts and the retry is audited.

| Dead-letter reason starts with | Usual cause | Fix |
| --- | --- | --- |
| `max_attempts_exhausted: SourceUnavailable` | A connector source was down for every attempt | Check the source, then Retry; the next scheduled sync also continues from the stored cursor |
| `non_retryable_error: PermanentJobError: connector.misconfigured` | Bad fixture or folder name, missing target department | Fix the connector configuration, then Retry |
| `... SpendCapReached` | `LLM_DAILY_SPEND_CAP` reached | Wait for the next UTC day or raise the cap, then Retry |

A document that has no recorded model response in recorded mode does not dead-letter: it ends
with status `failed` and reason `ai.recording_missing`. Set `ANTHROPIC_API_KEY` with
`MODEL_PROVIDER=auto` and upload it again.

## Connectors

Each connector stores its cursor (`connector_cursors`), every item it has seen
(`connector_items`, unique by connector, external id and version) and one row per sync
(`connector_runs`). Statuses: `idle` (never synced), `syncing`, `ok`, `throttled` (429, waiting
for Retry-After), `degraded` (the last runs failed), `error` (three or more failed runs in a row,
or a configuration error).

- Force a full resync: an expired delta token does this automatically. To do it by hand, clear
  the cursor in SQL as the owner role (`UPDATE connector_cursors SET cursor = NULL WHERE
  connector_id = '...'`) and press **Sync now**; known items are skipped as unchanged.
- Deleting a file at the source never deletes it here; the item is marked `deleted` and the
  document stays until retention archives it.
- Drop folder: `.local/drop-folder/<folder>` (top-level files only; hidden files and symlinks are
  ignored). The folder is created by `make seed`.
- Mock behaviour lives in `samples/connectors/*.json`: `pageSize`, `tokenLifetimeCalls` (access
  token expiry), `oldestValidChange` (SharePoint delta token expiry) and `simulate`
  (`[{"call": 2, "error": "throttled", "retryAfter": 30}]`, errors `token_expired`, `throttled`,
  `delta_expired`, `unavailable`). A connector's `config.simulate` adds failures for one
  connector.

## Users and access

Roles and departments come from IdP groups at every sign-in (`group_mapping.default.json` or
`OIDC_GROUP_MAPPING_FILE`). **Admin > Users and roles** adds or revokes local overrides (audited,
with a reason). The API caches a principal for up to 5 minutes; an override made in one API
process applies at once there and within 5 minutes in other processes. Access is enforced three
times: route permission (deny by default), department filter in every query, and row-level
security in Postgres for the app role `ledgerlens_app`, which owns no tables.

## Retention

At most `RETENTION_MAX_RULES` (10) rules, one per document type, measured from upload. The daily
job archives matching documents in batches of 100: the document, the contract version (its family
is re-ordered so the previous version becomes the head), the invoice (ledger postings stay, so
budget spend does not change) and the search chunks. Each archived document has one audit row
`document.archived_by_retention`, and every run ends with `retention.run_completed`. Nothing is
deleted and stored files stay in the object store. To undo, clear `archived_at` on the affected
rows as the owner role (the audit rows list them).

## Backups and migrations

- Back up before a migration: `pg_dump -h 127.0.0.1 -U ledgerlens -Fc ledgerlens > backup.dump`
  (password `ledgerlens` locally; Docker: `docker compose exec postgres pg_dump ...`).
- `make migrate` runs Alembic as the owner role. Every migration has a downgrade
  (`cd backend && uv run alembic downgrade -1`).
- `audit_log` and `access_log` are append-only even for the owner (trigger); never truncate them.

## Security checks

`make audit` (CI runs the same):

| Check | Scope | Notes |
| --- | --- | --- |
| bandit | `backend/ledgerlens`, medium severity and confidence and up | The remaining low-confidence B608 hits are SQL strings built from constant column lists with bound values; each has a ruff `S608` noqa |
| pip-audit | runtime dependencies from `uv export --no-dev` | Accepted: `GHSA-rr9w-vmjp-9cg9` (Pillow ImageMath `INT32_MIN / -1` crash). No fixed Pillow exists yet and LedgerLens never calls ImageMath. Remove `PIP_AUDIT_IGNORE` in the Makefile and the CI ignore once a fixed Pillow is released |
| pnpm audit | production web dependencies | Clean after moving to React Router 7 |
| gitleaks | git history, `.gitleaks.toml` | Allows placeholders in `.env.example`, synthetic samples, recordings, lock files and generated code |

## Performance

`make perf` writes `docs/eval/performance.md`: processing time per document type, summary time,
model tokens and cost per document (with the live price of recorded calls), and chat latency
measured through the API. Run it after `make seed`, and again with a live key to include Claude.

## Common problems

| Symptom | Check |
| --- | --- |
| `make up`: shared memory or semaphore errors | Only in restricted sandboxes; `scripts/local_services.sh` builds the dev shim automatically (README, Setup details) |
| Port 5432 in use | Another Postgres; stop it or run `make down` |
| Port 8000 or 5173 in use | `make dev` moves to the next free port and prints it |
| Sign-in redirects fail | The browser must reach the API URL `make dev` printed; `OIDC_ISSUER` must equal that URL plus `/mock-oidc` (set automatically by `make dev`) |
| Uploads stay queued | Worker not running |
| "No recorded model response" | Recorded mode with a new document; add `ANTHROPIC_API_KEY` and `MODEL_PROVIDER=auto` |
| Chat answers labelled "Offline mode" | Same as above; the extractive offline answer is expected without a key |
| `make e2e` hangs in a sandbox | Chromium runs single-process there (`PW_CHROMIUM_SINGLE_PROCESS=1`, set by the Makefile when the dev shim is active) |
