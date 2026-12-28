# LedgerLens

LedgerLens is a single-tenant AI platform for a company's contracts and invoices. It collects documents into one library, extracts key fields with page-cited quotes, writes plain-language summaries, warns before renewals, matches invoice lines to the Finance budget, and answers questions across documents with role and department access control.

- Plan: [LedgerLens_Implementation_Plan_v2.md](LedgerLens_Implementation_Plan_v2.md) (original: [LedgerLens_Implementation_Plan.md](LedgerLens_Implementation_Plan.md))
- Engineering standards: [docs/engineering/standards.md](docs/engineering/standards.md)
- Architecture decisions: [docs/adr/](docs/adr/)

All data in this repository is synthetic.

## Stack

| Layer | Choice |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, psycopg 3 (modular monolith, API and worker processes) |
| Frontend | React 18, TypeScript, Vite, Mantine, TanStack Query, react-router, react-pdf |
| Database | PostgreSQL 16 + pgvector |
| AI | Anthropic Claude API through `ModelClient` (recorded-response mode for tests); Bedrock later |
| Jobs | Postgres queue (SKIP LOCKED), outbox, in-process pipeline runner, advisory-lock scheduler |
| Identity | OIDC: local mock provider now, Microsoft Entra ID later |

## Repository layout

```
backend/            Python package `ledgerlens` (core, ai, modules, api, worker), migrations, tests
web/                React SPA (src/app, src/features, src/components, src/api/generated), e2e tests
samples/            synthetic document generator and answer key
scripts/            bootstrap.sh, local_services.sh, db/init.sql
docs/               engineering standards, ADRs, eval reports
docker-compose.yml  Postgres+pgvector, MinIO, Mailpit
Makefile            developer commands (make help)
```

## Getting started

### 1. Toolchain (once)

You need uv with Python 3.12, Node 22 with pnpm, and either Docker or a local Postgres 16 with pgvector. On macOS, without Homebrew:

```sh
scripts/bootstrap.sh
```

The script installs everything inside the gitignored `.local/` folder of this repository (nothing is written to your home directory): uv and Python 3.12, Node 22 (checksum verified), pnpm via corepack, project dependencies, Playwright Chromium (`.local/ms-playwright`), and copies `.env.example` to `.env`. If Docker is not usable it also installs Postgres 16 with pgvector from the `pgserver` wheel (`.local/pg`). Re-running it is safe. Options: `--skip-playwright`, `--local-postgres`.

The Makefile adds `.local/bin`, `.local/node/bin` and `.local/pg/bin` to `PATH` and points every tool cache at `.local/`, so `make lint`, `make test` and the other targets work in a plain shell. To use `uv`, `pnpm` or `psql` directly, run `source scripts/dev_env.sh` first.

### 2. Local services

With Docker Desktop running:

```sh
make up      # Postgres+pgvector :5432, MinIO :9000 (console :9001), Mailpit SMTP :1025 (UI :8025)
make down
```

For MinIO and Mailpit, set `OBJECT_STORE_BACKEND=s3` and `MAIL_BACKEND=smtp` in `.env`.

#### Without Docker

`make up` detects that Docker is not available and runs `scripts/local_services.sh start`, which starts Postgres 16 + pgvector on `127.0.0.1:5432` with data in `.local/pgdata` and creates the `ledgerlens` and `ledgerlens_test` databases. Documents are stored under `.local/objects` (`OBJECT_STORE_BACKEND=local`) and emails are written as `.eml` files to `.local/mail` (`MAIL_BACKEND=file`). Postgres binaries come from `$PG_BIN`, `.local/pg` from the bootstrap script, or Postgres.app 16. `make down` stops it.

Restricted sandboxes (for example an AI coding agent's macOS sandbox) let processes create System V shared memory and semaphores but not reopen or remove them, so Postgres fails with `could not create shared memory segment: Operation not permitted`. `scripts/local_services.sh` detects this, builds the dev-only shim `scripts/db/pg_shm_shim.c` with clang into `.local/pg-shim/`, and retries. The shim emulates that IPC in-process and the cluster uses `dynamic_shared_memory_type = mmap`. It is never used with Docker, in CI or in production. Force it with `LEDGERLENS_PG_SHM_SHIM=1` or disable it with `LEDGERLENS_PG_SHM_SHIM=0`. When the shim is active, `make e2e` also runs Chromium in single-process mode (`PW_CHROMIUM_SINGLE_PROCESS=1`), because those sandboxes block Chromium's child-process Mach port lookups.

`make e2e` starts its own Vite server on `127.0.0.1:5180` (override with `E2E_PORT`), so another app on port 5173 does not interfere.

### 3. Run

```sh
make migrate
make seed    # mock users, vendor master, FY2027 budget, alert rules, 10 sample contracts and
             # 23 sample invoices processed by the worker, then an alert run for today
make dev     # API http://localhost:8000, worker, and web http://localhost:5173
```

`make dev` runs the API, the job worker (`python -m ledgerlens.worker`, also available alone as `make worker`) and the web app together. Without the worker, uploads stay queued.

`make migrate` runs Alembic as the owner role (`DATABASE_URL`) and creates the app role `ledgerlens_app` (`APP_DB_USER`, `APP_DB_PASSWORD`). The API and worker connect as that role, which owns no tables, so row-level security and the append-only grants on `audit_log` and `access_log` apply. Health checks: `/health/live` and `/health/ready` (database reachable, migrations at head). API docs: http://localhost:8000/api/v1/docs.

### 4. Sign in (local mock identity provider)

With `OIDC_PROVIDER=mock` (local and test only) the API serves an OIDC provider at `/mock-oidc` (discovery at `/mock-oidc/.well-known/openid-configuration`, authorization code flow with PKCE S256, RS256 tokens). Its sign-in page lists synthetic users; there are no passwords. Pick one:

| Login | Name | Role | Departments | IdP group |
| --- | --- | --- | --- | --- |
| `admin` | Avery Admin | Admin | all | `LL-Admins` |
| `owner.it` | Olivia Owner | Owner | IT | `LL-Owners-IT` |
| `finance` | Felix Finance | Finance | all | `LL-Finance` |
| `viewer.it` | Vera Viewer | Viewer | IT | `LL-Viewers-IT` |
| `viewer.ops` | Omar Ops | Viewer | Operations | `LL-Viewers-OPS` |

Groups map to roles and departments through `backend/ledgerlens/core/auth/group_mapping.default.json` (override with `OIDC_GROUP_MAPPING_FILE`). The departments are `IT` and `OPS` (Operations). Admin and Finance see every department. `make seed` provisions the five users ahead of their first sign-in. The signing key is kept in `.local/mock-oidc/` so tokens survive restarts.

In the web app (http://localhost:5173 after `make dev`, or 5174 if 5173 is busy) choose **Sign in with single sign-on**, then pick a user on the mock provider page. The sidebar shows only the areas the role can open:

| Role | Menu |
| --- | --- |
| Admin | Dashboard, Contracts, Review queue, Invoices, Exceptions, Budget, Vendors, Search, Chat, Alerts, Admin |
| Owner | Everything except Exceptions and Admin |
| Finance | Everything except Admin |
| Viewer | Dashboard, Contracts, Vendors, Search, Chat |

The menu and route guards come from the `permissions` in `/api/v1/me` (area permissions in `backend/ledgerlens/core/authz.py`); opening an area outside the role shows a 403 page. In local and test, the API accepts CORS requests from any loopback origin, so other dev ports work. Optional web settings are in `web/.env.example`. `make e2e` starts its own API on port 8013 and web server on 5180 (Postgres must be startable with `make up`).

## Everyday commands

| Command | What it does |
| --- | --- |
| `make lint` | ruff, mypy `--strict`, import-linter, eslint, prettier, tsc |
| `make test` | backend pytest and web Vitest |
| `make eval` | AI evaluation in recorded-response mode (no API key needed) |
| `make record` | refresh recorded model responses (needs `ANTHROPIC_API_KEY`) |
| `make e2e` | Playwright end-to-end tests with axe accessibility checks |
| `make openapi` | regenerate `backend/openapi.json` |
| `make worker` | run the job queue worker and scheduler |
| `make gen-client` | regenerate the TypeScript client in `web/src/api/generated/` |
| `make samples` | generate the synthetic sample documents into `samples/out/` and `samples/answer_key.json` |
| `make record-samples` | re-author the synthetic recordings for the samples and the chat eval (no API key needed; needs `make up`) |

## Documents and contracts

Upload from **Contracts > Upload documents** (Admin, Owner, Finance) or with `POST /api/v1/documents` (multipart `file` and `departmentId`, returns 202 and a job; progress streams from `/api/v1/jobs/{id}/events`). Checks run at upload: real file type from magic bytes, size (`UPLOAD_MAX_BYTES`), page limit, password-protected or unreadable PDFs, and exact duplicates in the department (409 with the existing document). The `documents.process` job then runs scan (ClamAV when installed, otherwise the document is flagged `not_virus_scanned`), normalise (images to PDF with Pillow; DOCX and XLSX need LibreOffice, otherwise they are flagged), layout (text with coordinates, OCR with Tesseract when installed), dedupe (near-duplicates flagged), sections, classify (`classify.v1`), extract (`extract_contract.v1`), verify, link and persist. Each step is stored in `pipeline_steps`, so a retried job resumes where it stopped.

Verification checks every value against an exact quote on its page. A value whose quote cannot be found, or that does not parse, is stored as null and goes to the **Review queue** with the model's proposal for the reviewer. Confidence is computed from the evidence (quote found, value parses, business rules, and a second reading of the value from the quote). Amendments and renewals join their agreement's family; the contract list shows the latest version with the effective terms across the family. Editing a value needs the field's ETag (`If-Match`, 412 when someone else changed it) and is written to the audit history shown on the contract's History tab.

The sample recordings in `backend/tests/fixtures/recordings/` are synthetic (`"recordedWith": "synthetic-answer-key"`, built from `samples/answer_key.json` by `backend/ledgerlens/devtools/synthetic_model.py`, with a few deliberate model mistakes so the review queue and eval have something to catch). Without an API key, only documents with recordings can be processed; any other upload fails with "No recorded model response". `make record` with `ANTHROPIC_API_KEY` set replaces the recordings with live Claude responses for the same inputs, and `make eval` then scores the live model (report in `docs/eval/extraction.md`, thresholds in `backend/tests/eval/baseline.json`).

## Vendors, budget, invoices and allocations

- **Vendors**: import a vendor master (CSV or XLSX: name, aliases separated by `;`, country, VAT number) from **Vendors > Import vendor master**. Names on invoices and budgets are normalised (case, punctuation, legal forms such as Ltd or GmbH); an exact match resolves at once, a close match (RapidFuzz, score 85 or more) waits under **Match proposals** for a person to accept or reject. Duplicate vendors can be merged; the merged vendor is kept, never deleted.
- **Budget**: **Budget > Import budget** is a wizard: upload, pick the sheet and header row, map the columns (saved as a template if you name it), preview with every row validated (duplicates, hidden rows, merged cells, unknown departments, bad amounts), then commit with an Idempotency-Key. Each commit is a new version per fiscal year; **Versions** compares any two. Fiscal years are named after the year they end in and start in `FISCAL_YEAR_START_MONTH` (default 4: FY2027 is April 2026 to March 2027).
- **Invoices**: documents classified as invoices continue into `extract_invoice.v1`, arithmetic checks (quantity x unit price, lines to subtotal, subtotal + tax - discount to total), quote verification of the invoice number and total, vendor resolution, duplicate detection (same vendor and number), credit notes (negative allocations) and quotes or proformas (kept, not allocated).
- **Allocations**: learned rules first, otherwise candidate budget lines (department, fiscal year, currency, project code or vendor) ranked by `match_allocation.v1` with confirmed examples for the vendor. Confidence is computed (ranking, project code, vendor, a single strong candidate, margin); at `ALLOCATION_AUTO_CONFIRM_THRESHOLD` (0.90) and within budget the invoice posts to the ledger automatically, otherwise it waits under **Exceptions** with its top candidates for one-click confirm, another line, a split or a rejection. Over-budget postings need a reason. The ledger is append-only (grants and a trigger); corrections are reversal rows, and budget balances come only from the ledger. With the sample data, 12 invoices post automatically and 8 wait as exceptions; the allocation eval report is `docs/eval/allocation.md`.
- **Alerts**: notification rules (at most `ALERTS_MAX_RULES`, 25) choose events (renewal, notice deadline), contract types, a department, a value band, days before and channels. A daily job (advisory-lock scheduler, missed days caught up) computes renewals with auto-renew roll-forward and notice deadlines moved to the previous business day (`HOLIDAY_CALENDAR`, GB bank holidays), creates each alert once and sends it by mail (`MAIL_BACKEND=file` writes `.eml` files to `.local/mail`; `smtp` sends to Mailpit) and to Teams (logged until a connector exists). **Alerts** also lists contracts that need an end date and evergreen contracts.

| Action | Admin | Owner | Finance | Viewer |
| --- | --- | --- | --- | --- |
| Import vendors, accept matches, merge (`vendors:manage`) | yes | | yes | |
| Import budgets (`budget:import`) | yes | | yes | |
| Confirm, reject, reassign, split, reverse allocations (`allocations:confirm`) | yes | | yes | |
| Manage notification rules, run alerts (`alerts:manage`) | yes | | yes | |
| Acknowledge alerts (`alerts:acknowledge`) | yes | yes | yes | |

## Search, chat, summaries and long documents

- **Search** (header search box or <kbd>Cmd</kbd>/<kbd>Ctrl</kbd>+<kbd>K</kbd>): full-text search over every processed document you may see, with web search syntax (`"exact phrase"`, `OR`, `-exclude`), "Words and meaning" (adds semantically close passages) and filters for department, document type, contract type, vendor, document date, upload date, part of the document and tables. Each result opens the contract (or the document viewer) at the page of the match with the passage marked. Documents are split into section-based chunks (about 800 tokens; tables are never split) with a contextual line, an embedding (`vector(1024)`) and an English full-text vector, tagged with their department. The department filter is part of every SQL query; row-level security is the backstop.
- **Chat**: each question is rewritten as a standalone question and routed (`chat_plan.v1`) to the documents (hybrid retrieval: vector top 40 and full text top 40, fused with reciprocal rank fusion, reranked to 10 passages), to a fixed read-only query tool (`spend_by_vendor`, `renewals_in_window`, `totals_by_department`, parameters only, role-checked) or to a clarifying question. Answers (`chat_answer.v1`) use only the passages, which reach the model as untrusted document blocks; every statement cites source, page and an exact quote. Quotes are checked against the passages (the page comes from where the quote really is; quotes from instruction-like text are dropped), and clicking a citation opens the PDF page with the quote highlighted. Answers stream over Server-Sent Events. "Not found", "needs more detail" and "not available for your role" are explicit answers. Limits: `CHAT_RATE_LIMIT_PER_MIN` per user and `LLM_DAILY_SPEND_CAP` (both 429 with `Retry-After`).
- **Offline mode**: without `ANTHROPIC_API_KEY`, chat questions that have no recorded response get an extractive answer, labelled "Offline mode": the most relevant sentences from your documents, quoted as written with clickable page citations, or "not found". Tool questions (renewals, spend, budget totals) are computed from your data either way. Summaries without a model are built from the contract's verified values and clauses. Set `ANTHROPIC_API_KEY` (with `MODEL_PROVIDER=auto`) to get Claude answers, streamed token by token.
- **Summaries**: the contract's **Summary** tab generates (`summarize_contract.v1`) parties, term and renewal, money, obligations, risks and notable clauses. Every line has a page and a quote; the faithfulness check looks for each quote on the document and flags lines whose quote is not found.
- **Long documents** (path C): contracts longer than `LONG_DOCUMENT_CHARS` are split at section boundaries (never inside a clause or table) into parts of about `LONG_DOCUMENT_PART_CHARS`, with the definitions (also from an exhibit) attached to every part. Fields are routed to the parts that mention them (`extract_contract_part.v1`), and the answers are merged: identity terms from the agreement, commercial terms from the latest amendment. Different statements of the same value go to review with every quote. A file that holds several agreements is split into one document per agreement. Above `LONG_DOCUMENT_APPROVAL_PAGES` pages an Admin approves the cost estimate first (**Admin > Approvals**). The samples include a 205-page agreement (waits for approval after `make seed`), a bundle of three agreements, an agreement with a conflicting amendment, and one whose fee is defined in an exhibit.
- **Embeddings**: `EMBEDDINGS_PROVIDER=auto` uses Voyage (`voyage-3`) when `VOYAGE_API_KEY` is set and the offline hash embedder otherwise (`RERANK_PROVIDER=auto` likewise). Every chunk stores its embedding model; after switching models, **Admin > Search index** re-embeds the chunks in a job.
- **Eval**: `make eval` includes the chat eval (27 questions by three users, including not-found, not-allowed and the prompt-injection contract; report `docs/eval/chat.md`).

| Action | Admin | Owner | Finance | Viewer |
| --- | --- | --- | --- | --- |
| Search and chat (`search:use`, `chat:use`) | yes | yes | yes | yes |
| Generate summaries (`contracts:summarize`) | yes | yes | yes | yes |
| Approve long-document costs (`documents:approve`) | yes | | | |
| Re-embed or rebuild the search index (`search:manage`) | yes | | | |

## AI configuration

All model calls go through `ModelClient` (`backend/ledgerlens/ai/model_client.py`). With `MODEL_PROVIDER=auto` (the default in `.env.example`) it uses the live Claude API when `ANTHROPIC_API_KEY` is set and replays recorded responses from `backend/tests/fixtures/recordings/` otherwise, so tests and `make eval` run offline. `MODEL_PROVIDER=anthropic` forces live calls and `MODEL_PROVIDER=recorded` forces replay (if your `.env` was copied from an older example it may still say `recorded`; change it to `auto` when you add a key). `make record` refreshes recordings with a live key. Model ids are pinned in `ANTHROPIC_MODEL_FAST` and `ANTHROPIC_MODEL_STRONG`. Every call is stored in `llm_calls` with model id, prompt version, tokens, cost and latency; `LLM_DAILY_SPEND_CAP` (USD) refuses live calls once reached and `CHAT_RATE_LIMIT_PER_MIN` limits chat traffic. Prompts are versioned under `backend/ledgerlens/ai/prompts/<name>/v<N>/`.

## Contributing

Trunk-based, Conventional Commits, one feature per commit, tests green. Install hooks with `uv tool install pre-commit && pre-commit install`. Never commit `.env` or real documents.
