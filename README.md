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
make seed
make dev     # API http://localhost:8000, web http://localhost:5173
```

## Everyday commands

| Command | What it does |
| --- | --- |
| `make lint` | ruff, mypy `--strict`, import-linter, eslint, prettier, tsc |
| `make test` | backend pytest and web Vitest |
| `make eval` | AI evaluation in recorded-response mode (no API key needed) |
| `make record` | refresh recorded model responses (needs `ANTHROPIC_API_KEY`) |
| `make e2e` | Playwright end-to-end tests with axe accessibility checks |
| `make openapi` | regenerate `backend/openapi.json` |
| `make gen-client` | regenerate the TypeScript client in `web/src/api/generated/` |
| `make samples` | generate synthetic sample documents into `samples/out/` |

## AI configuration

`MODEL_PROVIDER=recorded` (the default) replays recorded responses, so tests and evaluation run offline. To use Claude live, set `MODEL_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` in `.env`. Model ids are pinned in `ANTHROPIC_MODEL_FAST` and `ANTHROPIC_MODEL_STRONG`. `LLM_DAILY_SPEND_CAP` and `CHAT_RATE_LIMIT_PER_MIN` limit cost and chat traffic.

## Contributing

Trunk-based, Conventional Commits, one feature per commit, tests green. Install hooks with `uv tool install pre-commit && pre-commit install`. Never commit `.env` or real documents.
