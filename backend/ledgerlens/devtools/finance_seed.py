"""Sample finance data for `make seed` and the end-to-end reset: the vendor master, the sample
budget (through the import wizard steps) and default notification rules."""

from __future__ import annotations

from decimal import Decimal

from ledgerlens.core.config import REPO_ROOT, Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.storage import build_object_store
from ledgerlens.core.web import UnitOfWork
from ledgerlens.modules.alerts import service as alerts
from ledgerlens.modules.budget import service as budget
from ledgerlens.modules.vendors import service as vendors

SAMPLES_OUT = REPO_ROOT / "samples" / "out"
DEFAULT_RULES = [
    alerts.RuleInput(
        name="Renewals and notice deadlines",
        enabled=True,
        event_types=["notice_deadline", "renewal"],
        contract_types=[],
        department_id=None,
        min_value=None,
        max_value=None,
        value_currency=None,
        days_before=[90, 60, 30, 7],
        channels=["email", "teams"],
        recipients=["finance@ledgerlens.example"],
        notify_owners=True,
    ),
    alerts.RuleInput(
        name="High-value SaaS renewals (EUR 40,000 and above)",
        enabled=True,
        event_types=["renewal"],
        contract_types=["saas"],
        department_id=None,
        min_value=Decimal("40000"),
        max_value=None,
        value_currency="EUR",
        days_before=[120],
        channels=["email"],
        recipients=["finance@ledgerlens.example"],
        notify_owners=True,
    ),
]


def seed_vendors(db: Database) -> int:
    """Load the sample vendor master (names, aliases, country, VAT number)."""
    path = SAMPLES_OUT / "vendors" / "vendor-master.csv"
    if not path.is_file():
        return 0
    with db.transaction(DbContext.system()) as conn:
        summary = vendors.import_vendors(
            UnitOfWork.system(conn), filename=path.name, data=path.read_bytes()
        )
    return summary.created


def seed_budget(db: Database, settings: Settings, *, force: bool = False) -> list[str]:
    """Import the sample budget workbook through the import wizard steps, unless the fiscal
    year already has an active version (or `force`)."""
    path = SAMPLES_OUT / "budget" / "budget-fy2027.xlsx"
    if not path.is_file():
        return []
    store = build_object_store(settings)
    with db.transaction(DbContext.system()) as conn:
        if not force and "FY2027" in budget.fiscal_years(conn):
            return []
        uow = UnitOfWork.system(conn)
        item = budget.create_import(uow, store=store, filename=path.name, data=path.read_bytes())
        if not item.sheet_name or not item.header_row:
            raise RuntimeError("the sample budget workbook has no header row")
        mapped, _preview = budget.set_mapping(
            uow,
            item.id,
            store=store,
            if_match=item.etag,
            sheet_name=item.sheet_name,
            header_row=item.header_row,
            mapping=item.mapping,
            options={},
            template_name="Northwind budget workbook",
        )
        versions = budget.commit_import(
            uow, item.id, store=store, if_match=mapped.etag, skip_invalid_rows=True
        )
    return [v.name for v in versions]


def seed_rules(db: Database, settings: Settings) -> int:
    with db.transaction(DbContext.system()) as conn:
        if alerts.list_rules(conn):
            return 0
        uow = UnitOfWork.system(conn)
        for rule in DEFAULT_RULES:
            alerts.create_rule(uow, rule, max_rules=settings.alerts_max_rules)
    return len(DEFAULT_RULES)
