"""Seed synthetic data for local development: `make seed` (`python -m ledgerlens.seed`).

Provisions the mock OIDC users with their roles and departments, exactly as their first sign-in
would; loads the sample vendor master, imports the sample FY2027 budget through the import
wizard steps and creates the default notification rules; uploads the 10 sample contracts and
23 sample invoices (`make samples`) for the worker to process; and queues an alert run for
today after them; creates the default connectors (drop folder and fixture mocks) and
retention rules. Safe to run repeatedly: users are upserted, the budget is imported once, and
documents already present are skipped.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from sqlalchemy import text

from ledgerlens.core import jobs
from ledgerlens.core.auth import Authenticator, GroupMapping, TokenVerifier
from ledgerlens.core.config import REPO_ROOT, Settings, get_settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.logging import configure_logging, get_logger
from ledgerlens.core.storage import build_object_store
from ledgerlens.core.time import system_clock
from ledgerlens.devtools.admin_seed import seed_connectors_and_retention
from ledgerlens.devtools.finance_seed import seed_budget, seed_rules, seed_vendors
from ledgerlens.devtools.mock_users import MOCK_USERS
from ledgerlens.modules.alerts import service as alerts
from ledgerlens.modules.contracts import service as contracts
from ledgerlens.modules.documents import service as documents
from ledgerlens.modules.search import service as search

log = get_logger("seed")


class _NoTokens:
    """Seeding provisions users from known claims; it never verifies tokens."""

    def key_for(self, token: str) -> Any:
        raise RuntimeError("seed does not verify tokens")


def seed_users(db: Database, mapping: GroupMapping) -> int:
    verifier = TokenVerifier(issuer="seed", audience="seed", resolver=_NoTokens())
    authenticator = Authenticator(verifier, mapping, db)
    for user in MOCK_USERS:
        authenticator.principal_for_claims(
            {
                "sub": user.subject,
                "email": user.email,
                "name": user.display_name,
                "groups": list(user.groups),
            }
        )
    return len(MOCK_USERS)


def seed_documents(db: Database, settings: Settings) -> tuple[int, int]:
    """Upload the sample contracts and invoices (samples/out, `make samples`) as the system
    user. Contracts go first, so invoices can link to them.

    Returns (queued, already present). `make seed` then runs the worker until the queue is
    empty, so every document goes through the full pipeline in recorded mode.
    """
    answer_key = REPO_ROOT / "samples" / "answer_key.json"
    if not answer_key.is_file():
        log.warning("seed_documents_skipped", reason="run `make samples` first")
        return 0, 0
    key = json.loads(answer_key.read_text(encoding="utf-8"))
    # Long documents and the prompt-injection sample come after the short contracts: the 200+
    # page agreement waits for an Admin to approve its cost estimate (Admin > Approvals).
    entries = (
        key["contracts"]
        + key.get("longDocuments", [])
        + key.get("specialDocuments", [])
        + key["invoices"]
    )
    store = build_object_store(settings)
    queued = present = 0
    for entry in entries:
        data = (REPO_ROOT / "samples" / "out" / entry["file"]).read_bytes()
        with db.transaction(DbContext.system()) as conn:
            department_id = documents.department_id_for_code(conn, entry["department"])
            if department_id is None:
                raise RuntimeError(f"department {entry['department']} is missing")
            try:
                documents.upload_document(
                    conn,
                    store=store,
                    settings=settings,
                    principal=None,
                    department_id=department_id,
                    filename=Path(entry["file"]).name,
                    data=data,
                    source="seed",
                )
                queued += 1
            except documents.DuplicateDocument:
                present += 1
    return queued, present


def queue_alert_run(db: Database) -> None:
    """An alert run for today after the documents (lower priority), so `make seed` shows
    alerts at once instead of after the next daily window."""
    with db.transaction(DbContext.system()) as conn:
        now = system_clock.now()
        today = now.date()
        jobs.enqueue(
            conn,
            alerts.DAILY_JOB_TYPE,
            payload={"runDate": today.isoformat(), "manual": True},
            idempotency_key=f"{alerts.DAILY_JOB_TYPE}:seed:{now.isoformat()}",
            priority=-10,
        )


def queue_index_sync(db: Database) -> None:
    """Index documents processed before search existed (an existing development database)."""
    with db.transaction(DbContext.system()) as conn:
        now = system_clock.now()
        jobs.enqueue(
            conn,
            search.REINDEX_JOB_TYPE,
            payload={"mode": "sync"},
            idempotency_key=f"{search.REINDEX_JOB_TYPE}:seed:{now.isoformat()}",
            priority=-8,
        )


def queue_summaries(db: Database) -> int:
    """A summary job for every contract that has none yet (`make seed`, after the worker has
    processed the documents)."""
    queued = 0
    with db.transaction(DbContext.system()) as conn:
        ids = conn.execute(
            text(
                "SELECT c.id FROM contracts c WHERE c.archived_at IS NULL AND NOT EXISTS"
                " (SELECT 1 FROM contract_summaries s WHERE s.contract_id = c.id"
                " AND s.archived_at IS NULL) ORDER BY c.created_at"
            )
        ).scalars()
        for contract_id in ids:
            jobs.enqueue(
                conn,
                contracts.SUMMARIZE_JOB_TYPE,
                payload={"contractId": str(contract_id)},
                idempotency_key=f"{contracts.SUMMARIZE_JOB_TYPE}:seed:{contract_id}",
                priority=-5,
            )
            queued += 1
    return queued


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ledgerlens.seed")
    parser.add_argument(
        "--summaries", action="store_true", help="only queue summaries of seeded contracts"
    )
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    if settings.app_env not in ("local", "test"):
        raise SystemExit("seed data is only for local and test environments")
    db = Database(settings.effective_app_database_url, pool_size=2)
    if args.summaries:
        try:
            summaries = queue_summaries(db)
        finally:
            db.dispose()
        log.info("seeded_summaries", queued=summaries)
        return 0
    try:
        count = seed_users(db, GroupMapping.from_settings(settings))
        vendor_count = seed_vendors(db)
        versions = seed_budget(db, settings)
        rules = seed_rules(db, settings)
        connector_count, retention_rules = seed_connectors_and_retention(db, settings)
        queued, present = seed_documents(db, settings)
        queue_alert_run(db)
        queue_index_sync(db)
    finally:
        db.dispose()
    log.info("seeded_users", count=count)
    log.info("seeded_finance", vendors=vendor_count, budget_versions=versions, rules=rules)
    log.info("seeded_documents", queued=queued, already_present=present)
    log.info("seeded_admin", connectors=connector_count, retention_rules=retention_rules)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
