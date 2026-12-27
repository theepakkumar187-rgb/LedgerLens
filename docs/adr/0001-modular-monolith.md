# ADR 0001: Modular monolith backend

- Status: Accepted
- Date: 2026-12-28

## Context

LedgerLens is single-tenant, for one company of about 2,000 users. Load is modest (design target 5,000 contracts and 50,000 invoices). A small team builds it, and the AWS deployment comes last. The domain has clear areas (documents, contracts, vendors, budgets, invoices, allocations, alerts, search, chat, connectors, admin) that share one database and one permission model.

Microservices would add network calls, distributed transactions and deployment work with no scaling need. A single unstructured app would let modules reach into each other's tables and become hard to change.

## Decision

Build one Python package, `ledgerlens`, deployed as two processes from the same code: the API (FastAPI) and the worker (queue consumer, pipeline runner, scheduler).

Structure it as `core`, `ai`, `modules/<module>/{api,service,repository,domain}`, `api` and `worker`. Modules call each other only through service interfaces. import-linter contracts in `backend/pyproject.toml` enforce the layer order and module boundaries, and run in `make lint` and CI.

## Consequences

- One deploy, one database transaction per use case, audit rows in the same transaction as the change.
- Boundaries are checked by tooling, so a module can be extracted later if needed.
- All modules share one release cadence and one Python dependency set.
- The worker scales separately from the API even though the code is shared.
