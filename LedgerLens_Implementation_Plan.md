# LedgerLens POC: Agent Build Plan

**Read this first.** This file is the brief for the coding agent that will build LedgerLens. Build the features first, with all the AI, running locally. Deployment to AWS is the last phase and is not needed to start.

**Companion document:** the "LedgerLens POC Build Guide" (design, data model, method review, long-document handling, edge-case catalogue). Where this plan says "see Guide", follow the Guide for detail. If the two disagree, stop and ask.

---

## 1. What we are building

LedgerLens is an AI platform for a company's contracts and invoices. It:

1. collects contracts and invoices from uploads, shared drives, a mailbox and other systems into one library;
2. reads each document with AI and extracts key fields (vendor, dates, renewal, notice period, payment terms, value, penalties, SLAs), each with page and exact quote as proof;
3. writes a one-page plain-language summary per contract;
4. warns people before renewals (for example 90/60/30 days);
5. imports the Finance Excel budget and matches each invoice line to a budget line with AI, with Finance confirming;
6. answers questions across all documents in chat, with page-cited sources, respecting each user's role and department;
7. has admin screens, role-based access and a full audit log.

POC data scale: 10 contracts (up to 50 pages, 2 with several versions), 20 invoices, 1 Excel budget, up to 5 roles and 10 users, but the code must handle the full SOW ceilings (500 contracts, 5,000 invoices) and documents of any length.

## 2. Stack (decided)

| Layer | Choice |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 + Alembic (or plain SQL migrations), boto3 |
| Frontend | React 18 + TypeScript + Vite, Mantine, TanStack Query, react-router, react-pdf (PDF viewer), Vitest |
| BFF | None. The browser calls the FastAPI API directly. |
| Database | PostgreSQL 16 + pgvector (records, full-text, vectors, audit) |
| AI | Amazon Bedrock (Claude fast + strong, Titan Text Embeddings V2, Rerank) and Textract, called with boto3 |
| Local services | Docker Compose: Postgres+pgvector, MinIO (S3 stand-in), Mailpit (email catcher) |
| Jobs | Postgres-backed queue + worker process; APScheduler for schedules |
| Tooling | uv (Python deps), pnpm (web deps), ruff, mypy, pytest, pre-commit, GitHub Actions |
| Infra (last) | Terraform |

## 3. Skills and tools the agent needs

### 3.1 Browser and UI testing
- **Playwright** (Python or Node) for end-to-end tests of every page: login per role, upload, inline edit, import wizard, allocate, search, chat. Use it also to take screenshots for review. Install browsers with `playwright install chromium`.
- Playwright **MCP server or browser tool**, if available in the agent's environment, to drive the running app and check pages visually while building.
- **Vitest + React Testing Library** for component tests.
- **axe-core** (via `@axe-core/playwright`) for basic accessibility checks.

### 3.2 Documents and data
- **PDF:** `pypdf`, `pypdfium2` (render pages to images), `pdfplumber` (text and tables), `reportlab` (generate sample PDFs), OCRmyPDF or Tesseract only as an offline fallback.
- **Office:** `python-docx`, `openpyxl` (Excel in and out), LibreOffice headless (`soffice --convert-to pdf`) to convert Word and Excel to PDF.
- **Images:** Pillow, `img2pdf`.
- **Data:** pandas (only for imports and reports), RapidFuzz (vendor name matching), `python-dateutil`, `dateparser`.
- **Validation:** Pydantic v2, `jsonschema`.

### 3.3 AWS and AI
- `boto3` for Bedrock Runtime (Converse and InvokeModel, structured outputs, Citations, prompt caching), Bedrock Agent Runtime (Rerank), Textract (AnalyzeDocument with Layout and Tables, AnalyzeExpense), S3.
- `moto` or MinIO for S3 tests; recorded Bedrock responses (VCR-style) for offline tests.
- Evaluation: a small in-repo harness (`make eval`); optionally RAGAS or DeepEval for retrieval and faithfulness checks.
- `tenacity` for retries with backoff and jitter.

### 3.4 Backend quality
- `pytest`, `pytest-asyncio`, `pytest-cov`, `httpx` (API tests), `testcontainers` (real Postgres in tests), `hypothesis` (property tests for date and money logic), `freezegun` (time-dependent alert tests), `structlog` (logging), `sqlfluff` (SQL lint).

### 3.5 Security checks
- `bandit`, `pip-audit`, `pnpm audit`, `gitleaks` (pre-commit) so no secrets reach git.

### 3.6 Claude agent skills (if the agent platform supports skills)
- `docx`, `pdf`, `xlsx` skills: for generating and inspecting sample contracts, invoices and the Excel budget.
- `frontend-design` skill: for a clean, consistent UI.
- A browser/Playwright skill for visual checks.
- Skills are optional helpers; everything above can be done with plain libraries.

### 3.7 Developer environment
Docker, Docker Compose, Python 3.12, Node 22, uv, pnpm, git, make, an AWS profile with Bedrock and Textract access only.

## 4. Working rules for the agent

1. **Vertical slices.** Each phase ends with something that runs end to end and is demoed by an automated test.
2. **Plan, then build.** Before each phase, write a short plan (files to touch, tests to add). After each phase, run the full test suite and `make eval`, then summarise results.
3. **Never guess silently.** If AI confidence is low or a rule fails, flag the item for human review with the reason.
4. **Provenance everywhere.** Every extracted value stores page, exact quote, bounding box, `model_id`, `prompt_version`. Code verifies the quote exists on the page; otherwise the value becomes null and goes to review.
5. **Structured outputs only.** Every Bedrock call that returns data uses a strict JSON schema (`additionalProperties: false`). No free-text parsing.
6. **Confidence is computed**, not self-reported: quote found, value parses, business rules pass, second independent pass agrees.
7. **Access control in SQL.** Department and role filters are part of every query for documents, search, chat and exports. The model must never see a chunk the user cannot see.
8. **Document text is untrusted.** Pass it as data, never as instructions. The chat model has only read-only tools.
9. **Idempotent steps.** Every pipeline step is safe to retry, keyed by file hash and step name.
10. **Audit everything** that changes data, in the same transaction as the change. `audit_log` has no UPDATE or DELETE.
11. **Money and dates:** use `Decimal`, never float; dates are dates without time zones; keep original currency.
12. **Balances are computed** from the allocation ledger, never stored as a counter. Reversals are new rows.
13. **Cloud seams.** Put S3, queue, scheduler, mail, auth and connectors behind small interfaces so deployment is a swap.
14. **Prompts live in the repo**, versioned, with a test case each. A prompt change ships only if `make eval` holds or improves.
15. **No secrets in git.** Use `.env` (ignored) and `.env.example`.
16. **Commit small, test green.** One feature per commit; do not leave the main branch failing.

## 5. Architecture for the build phase

| Production piece | Local stand-in now | Swapped in Phase 9 |
| --- | --- | --- |
| Aurora PostgreSQL | Postgres+pgvector container | Aurora |
| S3 | MinIO | S3 |
| Step Functions | In-process pipeline runner, same step contract | Step Functions |
| SQS and Lambda | Postgres queue + worker | SQS + Lambda or Fargate |
| EventBridge | APScheduler | EventBridge rules |
| Cognito and Entra ID | Dev login with seeded users and roles | Cognito + Entra |
| SES and Teams | Mailpit and a log-only Teams adapter | SES and webhook |
| SharePoint, mailbox, ManageEngine, PPM | Fixture-driven mocks, real ones last | Real endpoints |
| Bedrock, Textract | **Real**, via the dev machine's AWS profile | IAM role |

All model calls go through one `ModelClient` module (retries, backoff, prompt caching, structured outputs, Citations, recorded-response mode for tests).

## 6. Repo layout

```
ledgerlens/
  docker-compose.yml
  Makefile                 up, down, migrate, seed, test, eval, e2e, lint
  .env.example
  backend/
    pyproject.toml
    ledgerlens/
      config.py db.py models.py rbac.py audit.py
      ai/            model_client.py prompts/ extract.py classify.py summarize.py match.py chat.py embed.py rerank.py
      pipeline/      runner.py steps/ (scan, dedupe, normalise, layout, sections, classify, extract, verify, link, persist, chunk, summarize)
      connectors/    base.py s3_drop.py graph_sharepoint.py graph_mail.py manageengine.py ppm.py mocks/
      jobs/          renewal.py burn_export.py retention.py connector_sync.py
      queries/       fixed read-only tools for chat (spend_by_vendor etc.)
    api/             FastAPI routers
    worker/          queue consumer + scheduler
    migrations/
    tests/           unit/ integration/ eval/ fixtures/
  web/
    src/             pages/ components/ api/ auth/
    e2e/             Playwright tests
  samples/           generate.py, out/, answer_key.json
  infra/             Terraform (Phase 9 only)
  docs/              README, runbook, eval reports
```

## 7. Phases

Each phase lists tasks and an **acceptance** check the agent must pass before moving on. Task IDs are for tracking.

### Phase 0: Setup (0.5 day)
- P0.1 Create repo, `pyproject.toml`, `web/` with Vite, pre-commit (ruff, mypy, prettier, gitleaks), CI running lint and tests.
- P0.2 `docker-compose.yml` with Postgres+pgvector, MinIO, Mailpit; `make up` works.
- P0.3 `.env.example` (AWS profile and region, model ids, DB URL, MinIO, Mailpit).
- P0.4 Smoke script: one Bedrock Converse call and one Textract call succeed with the AWS profile.
**Acceptance:** `make up && make test` passes on a clean checkout; smoke script prints success.

### Phase 1: Skeleton (1-2 days)
- P1.1 Migrations for the full schema in the Guide (documents, vendors, contracts, contract_fields, contract_clauses, summaries, invoices, invoice_lines, budget_lines with budget_version, allocations ledger and balance view, chunks with vector(1024) and tsvector, projects, notification_rules, alerts, retention_rules, connectors, users_roles, audit_log append-only).
- P1.2 FastAPI app: config, DB session, dev login (seeded users: Admin, Owner, Finance, Viewer; two departments), JWT-style session, role and department dependencies, audit helper, `/health`.
- P1.3 `ModelClient`: Converse with structured outputs, Citations, prompt caching, retries with backoff and jitter, usage and cost logging, recorded-response mode.
- P1.4 React shell: login, layout, role-based menu, route guards, API client with TanStack Query.
- P1.5 Playwright: login as each role and check the menu.
**Acceptance:** each role logs in and sees only its menu; every API call writes an audit row; one live Bedrock call works; Playwright login test passes.

### Phase 2: Document in, contract record out (3-4 days)
- P2.1 Upload API and page (drag and drop, per-file status) writing to MinIO; SHA-256 exact duplicate check; near-duplicate proposal; reject corrupt, empty, encrypted ("needs password"), non-English (flagged out of scope).
- P2.2 Pipeline runner (steps with stored input and output, idempotent, retryable) and queue/worker.
- P2.3 Steps: normalise to PDF (images, Word, Excel via LibreOffice); Textract layout (async) with page confidence; section map (headings, definitions, schedules, amendments, signature pages); classify (contract, amendment, order form, invoice, credit note, quote, other) and split multi-document files.
- P2.4 Extraction: native PDF pages to Claude (paths A and B in the Guide), strict schema, every field with page, quote, bbox; quote verification; business rules; computed confidence; second pass on key fields.
- P2.5 Persist contracts, fields, clauses; link families (parent and child, version number); precedence rules for effective values.
- P2.6 UI: contracts list (filters, renewal badge), detail page (PDF viewer with quote highlight, fields with confidence, inline edit with version check and audit, clauses tab, version timeline), review queue.
- P2.7 `samples/generate.py`: 10 contracts (SaaS, services, licence, maintenance, lease; 3 auto-renew; 2 near renewal; deep clauses), 2 families with 6 versions, 20 invoices (clean, alias vendor, missing project code, over budget, one scanned), budget workbook (~30 lines), `answer_key.json`.
- P2.8 `make eval`: per-field accuracy, share of values without a valid quote, review-queue rate.
**Acceptance:** 10 sample contracts extract at or above the agreed field-accuracy target (set the target after the first run, then never let it drop); every value shows its source; Playwright test uploads a contract, sees the fields, edits one, and the audit log shows it.

### Phase 3: Vendors, budget, dashboard, alerts (2-3 days)
- P3.1 Vendor master import, alias table, fuzzy-match proposals confirmed by a user.
- P3.2 Budget import wizard: column mapping saved per template, preview, validation (duplicates, merged cells, hidden rows, multiple sheets), budget versions with diffs.
- P3.3 Dashboard API and page: contracts by vendor, renewals due in 30/60/90 days, annual value at risk, budget burn by department.
- P3.4 Notification rules (up to 25): contract type, value band, department, days before, channels. Daily renewal job computes next renewal and notice deadline from term data (rolls auto-renew forward, business-day notice, holiday calendar), unique alert key, catch-up for missed runs, email via Mailpit, Teams log adapter. Alerts page with acknowledge.
- P3.5 Queues for "needs date" (relative dates) and evergreen contracts.
**Acceptance:** the Gate 1 acceptance list (SOW section 16) passes on sample data; alert tests with `freezegun` cover double runs and missed days.

### Phase 4: Invoices and allocation (3-4 days)
- P4.1 Invoice pipeline: Textract AnalyzeExpense, Claude normalisation, checks (qty x price = amount; lines + tax - discount = total), duplicate and credit-note handling, quote/proforma detection, fiscal-year assignment.
- P4.2 Allocation matcher: learned rules first; SQL candidates by vendor, project code, department, fiscal year, remaining balance; Claude ranks candidates with similar confirmed examples; thresholds; low confidence goes to exceptions.
- P4.3 Allocation ledger: idempotent confirm, reject, reassign, split, reversal; balance view; over-budget needs a reason.
- P4.4 Pages: Invoices, Exceptions (top candidates, one-click confirm), Budget (budget, spent, remaining).
- P4.5 Bulk path with batch inference and concurrency caps; allocation eval (match accuracy, exception rate).
**Acceptance:** allocation eval meets target; double-clicking confirm creates one ledger row; Playwright test confirms an exception as Finance.

### Phase 5: Search and chat (3-4 days)
- P5.1 Chunking by section (max about 800 tokens, tables whole), contextual line per chunk (prompt-cached), Titan embeddings, tsvector, access tags, `embed_model` stored, re-embed job.
- P5.2 Search API and page: full-text plus up to 10 filters; access filter in SQL.
- P5.3 Chat: standalone-question rewrite; router (query tools vs retrieval); hybrid retrieval (vector top 40 + full-text top 40) with reciprocal rank fusion; Bedrock Rerank to 8 to 12 chunks; Claude with Citations; streaming; "not found" answers; clarifying questions for ambiguous names.
- P5.4 Fixed read-only query tools for numbers (spend by vendor, renewals in a window, totals by department), called with parameters, never free-form SQL.
- P5.5 Chat page with clickable citations that open the source page.
- P5.6 Chat eval: about 25 questions with known answers and pages, including not-found and not-allowed cases, plus a prompt-injection document.
**Acceptance:** citations point to the right page in the eval; a Viewer from another department gets no hint of restricted documents; first token appears quickly and answers finish in under 10 seconds at p95 on the sample set.

### Phase 6: Summaries and long documents (2-3 days)
- P6.1 One-page summary (parties, term and renewal, money, obligations, risks, notable clauses) plus deep-clause extracts; each line page-cited; faithfulness check pass.
- P6.2 Path C for large or bundled files: section split (never inside a clause or table), definitions attached to every part, field routing, per-part candidates, merge with precedence rules, cross-reference resolution, multi-agreement splitting, cost estimate with Admin approval above a page limit, concurrency caps, progress display.
- P6.3 Long-document test files: 200+ pages, bundle of three agreements, amendment that conflicts with the body, definitions in an exhibit.
**Acceptance:** all long-document tests pass; conflicts are flagged with both quotes.

### Phase 7: Connectors, admin, exports (3-4 days)
- P7.1 Connector interface (`list_changes(since)`, `fetch(item)`), S3 drop folder, mock connectors from fixtures, then Microsoft Graph (SharePoint and OneDrive delta, mailbox attachments), ManageEngine (read-only), PPM (read-only project and code sync). Handle token expiry, throttling (Retry-After), expired delta tokens (full resync), source downtime.
- P7.2 Admin pages: users and roles, notification rules, connectors with status, retention rules (up to 10 types), audit log viewer with filters.
- P7.3 Retention job (tags and archive rules, audit entry for every action) and monthly burn CSV export for the CFO.
- P7.4 Run the full edge-case catalogue from the Guide as automated tests where possible.
**Acceptance:** each connector passes its fixture tests; edge-case suite passes.

### Phase 8: Hardening and demo (2-3 days)
- P8.1 Security tests: permission matrix for every route; prompt-injection documents; secrets scan; dependency audit.
- P8.2 Performance: summary time per document, chat latency, cost per document report.
- P8.3 Accessibility checks and Playwright full demo run.
- P8.4 Evaluation report on synthetic and real client documents; README; runbook; demo script (upload, see fields with quotes, edit one, trigger an alert, import budget, allocate an invoice, resolve an exception, search, chat, show audit log).
**Features complete at the end of this phase.**

### Phase 9: Deployment (last, later)
- P9.1 Terraform: VPC and endpoints, KMS, S3, Aurora (pgvector), Cognito, API Gateway or ALB, CloudFront, Lambda or Fargate, SQS, Step Functions, EventBridge, SES, GuardDuty Malware Protection, CloudWatch, Budgets.
- P9.2 Replace the local stand-ins (section 5) with the cloud services; Entra ID federation; secrets in Secrets Manager.
- P9.3 Deploy to a dev account, rerun eval and Playwright, then promote to the client account.

## 8. Testing strategy

| Level | Tools | What |
| --- | --- | --- |
| Unit | pytest, hypothesis, freezegun | Dates, renewal math, money, precedence rules, rule matching, RBAC filters |
| Integration | pytest + testcontainers | Pipeline steps against real Postgres and MinIO; recorded Bedrock responses |
| AI evaluation | `make eval` | Field accuracy, quote validity, allocation accuracy, retrieval hit rate, chat faithfulness; fails the build if scores drop |
| API | httpx | Every route, role and department matrix |
| End to end | Playwright | Login per role, upload, edit, import, allocate, search, chat, admin |
| Security | bandit, pip-audit, gitleaks, injection documents | See Phase 8 |

## 9. Definition of done (features)

- [ ] Gate 1 acceptance items (SOW section 16) demonstrated on sample data
- [ ] One working path through each Gate 2 and Gate 3 feature
- [ ] Extraction, allocation and chat eval reports produced and stored in `docs/`
- [ ] Role and department isolation verified in search, chat and exports
- [ ] Audit log covers every edit, allocation and rule change
- [ ] Edge-case suite passes
- [ ] `make up && make seed && make test && make eval && make e2e` all pass from a clean checkout

## 10. Open items to settle early (ask the human)

- AWS profile and region with Bedrock and Textract access (rerank availability vs data residency affects deployment)
- Finance budget template and what each column means
- Department list and which roles see which departments
- Real client documents for the evaluation set, with an answer key for at least the 10 Gate 1 contracts
- ManageEngine product and API, PPM system and API
- SOW gaps: no pricing section, Gate 4 timing contradicts itself, PPM is read-only in some places and bi-directional in others

## 11. How the agent should start

1. Read this plan and the Guide fully. List any ambiguities and open items; ask before building if one blocks Phase 0 or 1.
2. Do Phase 0 and Phase 1, run the acceptance checks, and report.
3. Continue phase by phase. After each phase: tests green, eval numbers recorded, a short summary of what works, what is flagged, and what is next.
