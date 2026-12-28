# LedgerLens developer commands. Run `make help` for the list.
# Requires uv (Python 3.12) and pnpm (Node 22). Install them with scripts/bootstrap.sh.

SHELL := /bin/bash
.DEFAULT_GOAL := help

# Workspace-local toolchain (see scripts/dev_env.sh): uv, Python, Node, pnpm, Postgres and all
# caches live in the gitignored .local/ folder, so make targets work in a plain shell.
ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
LOCAL := $(ROOT)/.local
export PATH := $(LOCAL)/bin:$(LOCAL)/node/bin:$(LOCAL)/pg/bin:$(PATH)
export TMPDIR := $(LOCAL)/tmp
export UV_CACHE_DIR := $(LOCAL)/cache/uv
export UV_PYTHON_INSTALL_DIR := $(LOCAL)/python
export XDG_CONFIG_HOME := $(LOCAL)/config
export XDG_DATA_HOME := $(LOCAL)/share
export XDG_CACHE_HOME := $(LOCAL)/cache
export XDG_STATE_HOME := $(LOCAL)/state
export COREPACK_HOME := $(LOCAL)/corepack
export COREPACK_ENABLE_DOWNLOAD_PROMPT := 0
export npm_config_cache := $(LOCAL)/cache/npm
export npm_config_store_dir := $(LOCAL)/pnpm-store
export PNPM_HOME := $(LOCAL)/pnpm-home
export PLAYWRIGHT_BROWSERS_PATH := $(LOCAL)/ms-playwright
export SSL_CERT_FILE ?= /etc/ssl/cert.pem
export NODE_EXTRA_CA_CERTS ?= /etc/ssl/cert.pem
$(shell mkdir -p $(LOCAL)/tmp)
# scripts/local_services.sh leaves this marker when it detects a restricted sandbox (System V
# IPC blocked). The same sandboxes block Chromium's multi-process mode, so e2e runs single-process.
ifneq ($(wildcard $(LOCAL)/pg-shim/enabled),)
export PW_CHROMIUM_SINGLE_PROCESS ?= 1
endif

# Docker is optional. If it is not on PATH, try the Docker Desktop location; without Docker,
# `make up` falls back to scripts/local_services.sh (Postgres from bootstrap, local FS, file mail).
DOCKER ?= $(shell command -v docker 2>/dev/null || ( [ -x /Applications/Docker.app/Contents/Resources/bin/docker ] && echo /Applications/Docker.app/Contents/Resources/bin/docker ))
COMPOSE := $(DOCKER) compose
UV ?= uv
PNPM ?= pnpm
BACKEND := cd backend &&
WEB := cd web &&

.PHONY: help
help: ## Show targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

.PHONY: install
install: ## Install backend and web dependencies
	$(BACKEND) $(UV) sync
	$(WEB) $(PNPM) install

.PHONY: up
up: ## Start local services (Docker Compose, or local Postgres without Docker)
	@if [ -n "$(DOCKER)" ] && $(DOCKER) info >/dev/null 2>&1; then \
		$(COMPOSE) up -d --wait postgres minio mailpit && $(COMPOSE) up minio-init; \
	else \
		echo "Docker not available; using scripts/local_services.sh"; \
		./scripts/local_services.sh start; \
	fi

.PHONY: down
down: ## Stop local services
	@if [ -n "$(DOCKER)" ] && $(DOCKER) info >/dev/null 2>&1; then \
		$(COMPOSE) down; \
	else \
		./scripts/local_services.sh stop; \
	fi

.PHONY: migrate
migrate: ## Apply database migrations
	@if [ -f backend/alembic.ini ]; then $(BACKEND) $(UV) run alembic upgrade head; \
	else echo "migrate: no migrations yet (added in the Skeleton phase)"; fi

.PHONY: seed
seed: samples ## Load synthetic seed data (users, vendors, budget, rules, sample contracts and invoices) and process it
	@if [ -f backend/ledgerlens/seed.py ]; then \
		$(BACKEND) $(UV) run python -m ledgerlens.seed && $(UV) run python -m ledgerlens.worker --once \
			&& $(UV) run python -m ledgerlens.seed --summaries && $(UV) run python -m ledgerlens.worker --once; \
	else echo "seed: no seed data yet (added in the Skeleton phase)"; fi

.PHONY: samples
samples: ## Generate synthetic sample documents into samples/out (deterministic)
	@if [ -f samples/generate.py ]; then $(BACKEND) $(UV) run python ../samples/generate.py; \
	else echo "samples: generator not written yet (Phase 2)"; fi

.PHONY: record-samples
record-samples: samples ## Re-author synthetic recordings for the samples (no key needed; chat eval needs `make up`)
	$(BACKEND) $(UV) run python -m ledgerlens.devtools.record_samples
	$(BACKEND) MODEL_PROVIDER=recorded CHAT_EVAL_RECORD=synthetic $(UV) run pytest -m eval tests/eval/test_chat_eval.py -q

.PHONY: lint
lint: lint-backend lint-web ## Run all linters and type checks

.PHONY: lint-backend
lint-backend:
	$(BACKEND) $(UV) run ruff check .
	$(BACKEND) $(UV) run ruff format --check .
	$(BACKEND) $(UV) run mypy
	$(BACKEND) $(UV) run lint-imports

.PHONY: lint-web
lint-web:
	$(WEB) $(PNPM) lint
	$(WEB) $(PNPM) typecheck

.PHONY: format
format: ## Auto-format backend and web code
	$(BACKEND) $(UV) run ruff check --fix .
	$(BACKEND) $(UV) run ruff format .
	$(WEB) $(PNPM) format

.PHONY: test
test: test-backend test-web ## Run backend and web tests

.PHONY: test-backend
test-backend: samples
	$(BACKEND) $(UV) run pytest -m "not eval"

.PHONY: test-web
test-web:
	$(WEB) $(PNPM) test

.PHONY: eval
eval: samples ## Run AI evaluation in recorded-response mode (writes docs/eval/extraction.md)
	@if [ -d backend/tests/eval ]; then $(BACKEND) MODEL_PROVIDER=recorded $(UV) run pytest -m eval tests/eval; \
	else echo "eval: no eval cases yet (Phase 2)"; fi

.PHONY: record
record: samples ## Refresh recorded model responses with the live API (needs ANTHROPIC_API_KEY)
	@test -n "$$ANTHROPIC_API_KEY" || (echo "ANTHROPIC_API_KEY is not set" && exit 1)
	$(BACKEND) MODEL_PROVIDER=anthropic RECORD_MODE=1 $(UV) run pytest -m eval tests/eval

.PHONY: e2e
e2e: up samples ## Run Playwright end-to-end tests (own API + worker on :8013, web on :5180)
	$(WEB) $(PNPM) e2e

.PHONY: openapi
openapi: ## Export the OpenAPI spec to backend/openapi.json
	$(BACKEND) $(UV) run python -m ledgerlens.api.openapi openapi.json

.PHONY: gen-client
gen-client: openapi ## Generate the TypeScript API client from the spec
	$(WEB) $(PNPM) gen-client

.PHONY: worker
worker: ## Run the job queue worker and scheduler
	$(BACKEND) $(UV) run python -m ledgerlens.worker

.PHONY: env-check
env-check: ## Show which AI mode .env selects (live Claude or recorded) and warn about mistakes
	@./scripts/env_check.sh

.PHONY: dev
dev: ## Run API (8000, or the next free port), worker and web (5173, or the next free port)
	@UV="$(UV)" PNPM="$(PNPM)" API_PORT="$(or $(API_PORT),8000)" WEB_PORT="$(or $(WEB_PORT),5173)" ./scripts/dev.sh

# pillow GHSA-rr9w-vmjp-9cg9 (ImageMath INT32_MIN / -1 crash): no fixed release yet, and
# LedgerLens never calls ImageMath. Remove the ignore when a fixed Pillow ships (docs/runbook.md).
PIP_AUDIT_IGNORE := --ignore-vuln GHSA-rr9w-vmjp-9cg9

.PHONY: audit
audit: ## Security checks: bandit, pip-audit, pnpm audit and gitleaks
	$(BACKEND) $(UV) run bandit -q -c pyproject.toml -r ledgerlens --severity-level medium --confidence-level medium
	$(BACKEND) $(UV) export --no-dev --no-hashes --no-emit-project --format requirements-txt -q > $(LOCAL)/tmp/requirements-audit.txt
	$(BACKEND) $(UV) run pip-audit -r $(LOCAL)/tmp/requirements-audit.txt --no-deps --disable-pip --strict $(PIP_AUDIT_IGNORE)
	$(WEB) $(PNPM) audit --prod
	@if command -v gitleaks >/dev/null 2>&1; then gitleaks git --no-banner --redact --config .gitleaks.toml .; \
	else echo "gitleaks is not installed (scripts/bootstrap.sh installs it into .local/bin); CI runs it"; fi

.PHONY: perf
perf: ## Performance report (processing, summary and chat times, cost per document) to docs/eval/performance.md
	$(BACKEND) LOG_LEVEL=WARNING $(UV) run python -m ledgerlens.perf_report
