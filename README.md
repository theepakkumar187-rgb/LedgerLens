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

The script installs uv and Python 3.12, Node 22 (checksum verified) and pnpm into your user account, installs project dependencies and Playwright Chromium, and copies `.env.example` to `.env`. If Docker is not usable it also installs Postgres 16 with pgvector (Postgres.app if present, otherwise the `pgserver` wheel). Options: `--skip-playwright`, `--local-postgres`.

### 2. Local services

With Docker Desktop running:

```sh
make up      # Postgres+pgvector :5432, MinIO :9000 (console :9001), Mailpit SMTP :1025 (UI :8025)
make down
```

For MinIO and Mailpit, set `OBJECT_STORE_BACKEND=s3` and `MAIL_BACKEND=smtp` in `.env`.

#### Without Docker

`make up` detects that Docker is not available and runs `scripts/local_services.sh start`, which starts Postgres 16 + pgvector on `127.0.0.1:5432` with data in `.local/pgdata` and creates the `ledgerlens` and `ledgerlens_test` databases. Documents are stored under `.local/objects` (`OBJECT_STORE_BACKEND=local`) and emails are written as `.eml` files to `.local/mail` (`MAIL_BACKEND=file`). Postgres binaries come from `$PG_BIN`, Postgres.app 16, or `.local/pg` from the bootstrap script. `make down` stops it.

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
