# LedgerLens: Implementation Plan v2

This plan replaces the phase order of `LedgerLens_Implementation_Plan.md` (kept unchanged next to this file). The product scope, working rules (section 4 of the original) and testing strategy stay the same. What changed is the order of work and a set of local-first technology decisions, so the whole product can be built and tested on a laptop before any AWS account is involved.

Engineering standards: `docs/engineering/standards.md`. Decisions: `docs/adr/`.

## 1. What changed from the original plan

| Topic | Original plan | v2 |
| --- | --- | --- |
| Scale target | 500 contracts, 5,000 invoices, 10 users | Single tenant, about 2,000 users; design for 10x the SOW ceilings (5,000 contracts, 50,000 invoices) |
| Backend shape | Flat package | Modular monolith with enforced module boundaries (ADR 0001) |
| API rules | Not specified | `/api/v1`, OpenAPI 3.1 committed, Problem Details, ETags, idempotency keys, cursor pagination (ADR 0002) |
| AI provider | Bedrock from day one | Anthropic Claude API through a `ModelClient` provider interface, recorded-response mode for tests; Bedrock provider in the final phase |
| Text extraction | Textract | Local pdfplumber and pypdfium2 words with coordinates, OCR fallback; Textract optional in the final phase |
| Embeddings and rerank | Titan V2 and Bedrock Rerank | Interfaces with Voyage or local bge-m3, plus a deterministic hash embedder for tests (ADR 0005, choice pending) |
| Identity | Dev login, then Cognito plus Entra | OIDC from the start: mock OIDC provider locally, Entra ID later; groups mapped to roles and departments; Postgres RLS backstop (ADR 0003) |
| Jobs | Postgres queue locally, then SQS, Step Functions, EventBridge | Postgres queue with SKIP LOCKED, outbox, in-process pipeline runner and advisory-lock scheduler in all environments (ADR 0004) |
| Schema | Full schema in Phase 1 | Core schema in the Skeleton; each later phase adds its own tables |
| Data | Synthetic, then real client documents | Synthetic data only until real documents are provided |
| AWS | Phase 9 | Last: staging infrastructure, then Bedrock, Textract, real Entra and production |

## 2. Phases

Each phase ends with an end-to-end slice demonstrated by automated tests, and the acceptance check must pass before the next phase starts. After each phase: `make lint`, `make test`, `make eval` and `make e2e` green, plus a short summary.

### Phase A: Foundation

- A.1 Repository, written standards, ADRs 0001 to 0005, this plan.
- A.2 Toolchain: uv with Python 3.12, Node 22 with pnpm, Postgres 16 with pgvector. `scripts/bootstrap.sh` installs it without Homebrew or Docker; `docker-compose.yml` for machines with Docker.
- A.3 Local services: Postgres with pgvector, object store (MinIO or local filesystem), mail sink (Mailpit or `.eml` files). `make up` and `make down` work with or without Docker.
- A.4 CI: lint, mypy, import-linter, pytest with Postgres service, web lint, test and build, oasdiff, gitleaks, bandit, pip-audit, pnpm audit. pre-commit hooks.
- A.5 `ModelClient` with `AnthropicProvider` and `RecordedProvider`: strict JSON schema outputs, retries with backoff and jitter, timeouts, usage and cost recording, daily spend cap.
- A.6 Local text and coordinate extraction (pdfplumber and pypdfium2 words with bounding boxes, OCR fallback interface).

**Acceptance:** clean checkout passes `make lint` and `make test`; a recorded `ModelClient` call and a text-with-coordinates extraction run in tests; one live Claude call succeeds when a key is set.

### Phase B: Skeleton

- B.1 OIDC login with the mock provider, group-to-role and group-to-department mapping, sessions, deny-by-default route permissions, permission matrix test.
- B.2 Core schema: users, roles, departments, user_roles, audit_log (append-only by grants), access_log, outbox, jobs, idempotency keys. Common columns on every table.
- B.3 Row-level security by department with `SET LOCAL` session settings.
- B.4 Audit helper writing in the same transaction; access log for sensitive reads.
- B.5 FastAPI app: config, structured logging, request ids, OpenTelemetry, Problem Details, health endpoints, OpenAPI export.
- B.6 React shell: Mantine theme, login through OIDC, layout, role-based navigation, route guards, generated API client, TanStack Query, error boundaries.
- B.7 Playwright: log in as each role and check navigation; axe checks.

**Acceptance:** each role logs in and sees only its navigation; every write creates an audit row; RLS hides other departments' rows even with a service-layer bug simulated in tests.

### Phases 2 to 8 (from the original plan)

Run the original Phases 2 to 8 in order, with these adjustments:

- Each phase adds its own tables in its own migrations.
- Textract steps use the local extraction from A.6; Bedrock calls use `ModelClient` with the Anthropic provider.
- Titan embeddings and Bedrock Rerank use the interfaces from ADR 0005.
- APScheduler is replaced by the advisory-lock scheduler (ADR 0004).
- Dev login is replaced by the mock OIDC provider.
- Connectors to SharePoint, mailbox, ManageEngine and PPM are fixture-driven mocks until their APIs are confirmed.
- Evaluation uses synthetic documents from `samples/generate.py` until real documents are provided.

| Phase | Content |
| --- | --- |
| 2 | Document in, contract record out (upload, pipeline, extraction with quotes, review queue, samples, `make eval`) |
| 3 | Vendors, budget import, dashboard, notification rules and renewal alerts |
| 4 | Invoices and allocation ledger, exceptions |
| 5 | Search and chat with citations and access filtering |
| 6 | Summaries and long documents |
| 7 | Connectors, admin pages, retention, exports |
| 8 | Hardening, performance, accessibility, demo |

### Phase S: Staging infrastructure

- Terraform for a staging environment: VPC and endpoints, KMS, S3, Aurora PostgreSQL with pgvector, Fargate for API and worker, ALB, CloudFront for the SPA, Secrets Manager, CloudWatch, Budgets, GuardDuty Malware Protection for S3.
- Deploy the same build; rerun `make eval` and Playwright against staging.

### Phase P: AWS providers and production (last)

- `BedrockProvider` for `ModelClient`; Bedrock or chosen embeddings and rerank; optional Textract extractor behind the extraction interface.
- Real Microsoft Entra ID federation with the agreed group mapping.
- Real connectors (Microsoft Graph, ManageEngine, PPM) once APIs and credentials are available.
- Production account deployment and handover.

## 3. Open questions

1. Is the identity provider confirmed as Microsoft Entra ID? Which groups map to which roles and departments?
2. Which AWS region (data residency, Bedrock model and rerank availability)?
3. Embeddings and rerank: Voyage API (document text sent to a third party) or local bge-m3 (data stays local, more compute)?
4. The Finance budget template: a sample workbook and the meaning of each column.
5. The department list, and which roles see which departments.
6. ManageEngine product and API; PPM system and API (read-only or bi-directional).
7. Real client documents for evaluation, with an answer key for at least the 10 Gate 1 contracts.

Also carried over from the original plan: SOW gaps (no pricing section, Gate 4 timing contradicts itself, PPM direction inconsistent).
