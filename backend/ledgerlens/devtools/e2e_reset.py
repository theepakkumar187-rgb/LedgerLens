"""Reset the end-to-end test database before a Playwright run.

    python -m ledgerlens.devtools.e2e_reset

Rows are archived or reversed, never deleted (standards section 4), so every e2e run can upload
the same sample files again:
  - documents, contracts, invoices, allocations, summaries, search chunks and chat
    conversations are archived;
  - every ledger posting that is still open gets a reversal row (the ledger is append-only);
  - learned allocation rules are switched off, so the same invoice goes to the exceptions again.
Then the sample vendor master, a fresh FY2027 budget version and the default notification
rules are loaded, and the worker gets two contracts for search and chat (Atlas maintenance in IT,
the office lease in Operations) and three IT invoices (a clean one that posts automatically, one
without a project code and one with an unconfirmed vendor alias).

Refuses to run unless APP_ENV is local or test and the database name ends in `_test`, so the
development and production databases are never touched.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from ledgerlens.core.auth.users import upsert_user
from ledgerlens.core.config import REPO_ROOT, get_settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.storage import build_object_store
from ledgerlens.devtools.admin_seed import seed_connectors_and_retention
from ledgerlens.devtools.finance_seed import seed_budget, seed_rules, seed_vendors
from ledgerlens.modules.documents import service as documents

E2E_CONTRACTS = (
    ("contracts/C08-atlas-hardware-maintenance.pdf", "IT"),
    ("contracts/C09-harbourside-office-lease.pdf", "OPS"),
)
E2E_INVOICES = (
    "invoices/I01-brightwave-clean.pdf",
    "invoices/I13-atlas-alias-vendor.pdf",
    "invoices/I17-brightwave-missing-project-code.pdf",
)

REVERSE_OPEN_POSTINGS = """
INSERT INTO allocation_ledger (id, allocation_id, invoice_id, budget_line_id, line_key,
  department_id, fiscal_year, entry_no, entry_type, amount, currency, reverses_entry_id, method,
  reason, posted_by, posted_at, created_at, updated_at)
SELECT gen_random_uuid(), e.allocation_id, e.invoice_id, e.budget_line_id, e.line_key,
  e.department_id, e.fiscal_year,
  (SELECT max(x.entry_no) FROM allocation_ledger x WHERE x.allocation_id = e.allocation_id)
    + row_number() OVER (PARTITION BY e.allocation_id ORDER BY e.entry_no),
  'reversal', -e.amount, e.currency, e.id, 'user', 'e2e reset', NULL, now(), now(), now()
FROM allocation_ledger e
WHERE e.entry_type = 'posting'
  AND NOT EXISTS (SELECT 1 FROM allocation_ledger r WHERE r.reverses_entry_id = e.id)
"""


def main() -> int:
    settings = get_settings()
    url = make_url(settings.database_url)
    if settings.app_env not in ("local", "test") or not str(url.database or "").endswith("_test"):
        raise SystemExit("e2e_reset only runs against a *_test database in local or test")
    engine = create_engine(settings.database_url)
    try:
        with engine.begin() as conn:
            conn.execute(text(REVERSE_OPEN_POSTINGS))
            conn.execute(text("UPDATE allocation_rules SET active = false WHERE active"))
            conn.execute(
                text(
                    "UPDATE alerts SET status = 'acknowledged', acknowledged_at = now(),"
                    " updated_at = now(), row_version = row_version + 1 WHERE status = 'open'"
                )
            )
            for table in (
                "allocations",
                "invoices",
                "contract_summaries",
                "contracts",
                "document_chunks",
                "search_documents",
                "chat_conversations",
                "documents",
            ):
                conn.execute(
                    text(
                        f"UPDATE {table} SET archived_at = now(), updated_at = now(),"  # noqa: S608
                        " row_version = row_version + 1 WHERE archived_at IS NULL"
                    )
                )
            conn.execute(
                text(
                    "UPDATE departments SET archived_at = now()"
                    " WHERE code ~ '^T[0-9a-f]{8}$' AND archived_at IS NULL"
                )
            )
            conn.execute(text("UPDATE jobs SET status = 'cancelled' WHERE status = 'queued'"))
            # Connectors left by backend tests (they share this database) are archived.
            conn.execute(
                text(
                    "UPDATE connectors SET archived_at = now(), enabled = false"
                    " WHERE name LIKE 'test %' AND archived_at IS NULL"
                )
            )
            # Connectors only sync when a spec asks (Sync now), never on their own during e2e.
            conn.execute(
                text(
                    "UPDATE connectors SET next_sync_at = now() + interval '1 day', enabled = true,"
                    " status = 'idle', updated_at = now(), row_version = row_version + 1"
                    " WHERE archived_at IS NULL"
                )
            )
    finally:
        engine.dispose()
    db = Database(settings.effective_app_database_url, pool_size=2)
    try:
        seed_vendors(db)
        versions = seed_budget(db, settings, force=True)
        seed_rules(db, settings)
        seed_connectors_and_retention(db, settings)
        with db.transaction(DbContext.system()) as conn:
            # A user without IdP roles, for the Admin > Users and roles spec (local overrides).
            upsert_user(
                conn,
                subject="mock|new.starter",
                email="new.starter@ledgerlens.example",
                display_name="Nora Newstart",
            )
        store = build_object_store(settings)
        uploads = [*E2E_CONTRACTS, *((relative, "IT") for relative in E2E_INVOICES)]
        for relative, department_code in uploads:
            data = (REPO_ROOT / "samples" / "out" / relative).read_bytes()
            with db.transaction(DbContext.system()) as conn:
                department_id = documents.department_id_for_code(conn, department_code)
                if department_id is None:
                    raise SystemExit(f"department {department_code} is missing")
                documents.upload_document(
                    conn,
                    store=store,
                    settings=settings,
                    principal=None,
                    department_id=department_id,
                    filename=Path(relative).name,
                    data=data,
                    source="seed",
                )
    finally:
        db.dispose()
    print(  # noqa: T201
        f"reset e2e data in {url.database}: budget {', '.join(versions)},"
        f" {len(E2E_CONTRACTS)} contracts and {len(E2E_INVOICES)} invoices queued"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
