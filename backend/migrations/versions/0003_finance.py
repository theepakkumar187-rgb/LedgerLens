"""Vendors, budget, alerts, invoices and the allocation ledger (Phases 3 and 4).

- vendors, vendor_aliases, vendor_match_proposals: company-wide vendor master with aliases and
  fuzzy match proposals a person confirms.
- budget_imports, import_templates, budget_versions, budget_lines: the import wizard state, saved
  column mappings and versioned budget lines (lines are department scoped).
- notification_rules, alerts, holiday_calendar: renewal and notice-deadline alerts.
- invoices, invoice_lines: extracted invoices (department scoped).
- allocations, allocation_ledger, allocation_rules and the allocation_balances view: the ledger
  is append-only (grants plus trigger); balances are computed from it only.

Revision ID: 0003_finance
Revises: 0002_documents_contracts
Create Date: 2026-12-28
"""

from collections.abc import Sequence
from datetime import date

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from ledgerlens.core.config import get_settings
from ledgerlens.core.ids import new_id
from ledgerlens.core.rls import department_rls_statements
from ledgerlens.core.schema import append_only_statements, common_columns, grant_statements, ident

revision: str = "0003_finance"
down_revision: str | None = "0002_documents_contracts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = pg.UUID(as_uuid=True)
TS = sa.TIMESTAMP(timezone=True)
JSONB = pg.JSONB()
MONEY = sa.Numeric(19, 4)

# England and Wales bank holidays (gov.uk), used to move notice deadlines off non-working days.
GB_HOLIDAYS = [
    (date(2026, 1, 1), "New Year's Day"),
    (date(2026, 4, 3), "Good Friday"),
    (date(2026, 4, 6), "Easter Monday"),
    (date(2026, 5, 4), "Early May bank holiday"),
    (date(2026, 5, 25), "Spring bank holiday"),
    (date(2026, 8, 31), "Summer bank holiday"),
    (date(2026, 12, 25), "Christmas Day"),
    (date(2026, 12, 28), "Boxing Day (substitute day)"),
    (date(2027, 1, 1), "New Year's Day"),
    (date(2027, 3, 26), "Good Friday"),
    (date(2027, 3, 29), "Easter Monday"),
    (date(2027, 5, 3), "Early May bank holiday"),
    (date(2027, 5, 31), "Spring bank holiday"),
    (date(2027, 8, 30), "Summer bank holiday"),
    (date(2027, 12, 27), "Christmas Day (substitute day)"),
    (date(2027, 12, 28), "Boxing Day (substitute day)"),
    (date(2028, 1, 3), "New Year's Day (substitute day)"),
    (date(2028, 4, 14), "Good Friday"),
    (date(2028, 4, 17), "Easter Monday"),
    (date(2028, 5, 1), "Early May bank holiday"),
    (date(2028, 5, 29), "Spring bank holiday"),
    (date(2028, 8, 28), "Summer bank holiday"),
    (date(2028, 12, 25), "Christmas Day"),
    (date(2028, 12, 26), "Boxing Day"),
]

DEPARTMENT_TABLES = (
    "budget_lines",
    "alerts",
    "invoices",
    "invoice_lines",
    "allocations",
    "allocation_rules",
    "allocation_ledger",
)
UPDATABLE_TABLES = (
    "vendors",
    "vendor_aliases",
    "vendor_match_proposals",
    "budget_imports",
    "import_templates",
    "budget_versions",
    "budget_lines",
    "notification_rules",
    "alerts",
    "invoices",
    "invoice_lines",
    "allocations",
    "allocation_rules",
)

BALANCES_VIEW = """
CREATE VIEW allocation_balances WITH (security_invoker = true) AS
SELECT line_key, department_id, fiscal_year, currency,
       sum(amount) AS spent,
       count(*) FILTER (WHERE entry_type = 'posting') AS postings,
       count(*) FILTER (WHERE entry_type = 'reversal') AS reversals,
       max(posted_at) AS last_posted_at
FROM allocation_ledger
GROUP BY line_key, department_id, fiscal_year, currency
"""


def _exec(statements: list[str]) -> None:
    for statement in statements:
        op.execute(statement)


def _department(nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("department_id", UUID, sa.ForeignKey("departments.id"), nullable=nullable)


def _archive() -> list[sa.Column]:  # type: ignore[type-arg]
    return [sa.Column("archived_at", TS, nullable=True), sa.Column("archived_by", UUID)]


def upgrade() -> None:
    role = get_settings().app_db_user

    # ------------------------------------------------------------ vendors
    op.create_table(
        "vendors",
        *common_columns(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("normalized_name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column("merged_into_id", UUID, sa.ForeignKey("vendors.id"), nullable=True),
        sa.Column("country", sa.Text(), nullable=True),
        sa.Column("tax_id", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        *_archive(),
        sa.CheckConstraint("status IN ('active', 'merged')", name="ck_vendors_status"),
        sa.CheckConstraint(
            "source IN ('import', 'manual', 'invoice', 'budget', 'contract')",
            name="ck_vendors_source",
        ),
    )
    op.create_index(
        "uq_vendors_normalized_name",
        "vendors",
        ["normalized_name"],
        unique=True,
        postgresql_where=sa.text("status = 'active' AND archived_at IS NULL"),
    )
    op.create_index("ix_vendors_name", "vendors", ["name", "id"])

    op.create_table(
        "vendor_aliases",
        *common_columns(),
        sa.Column("vendor_id", UUID, sa.ForeignKey("vendors.id"), nullable=False),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("normalized_alias", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        *_archive(),
        sa.CheckConstraint(
            "source IN ('import', 'confirmed', 'merge', 'normalised', 'manual')",
            name="ck_vendor_aliases_source",
        ),
    )
    op.create_index(
        "uq_vendor_aliases_normalized",
        "vendor_aliases",
        ["normalized_alias"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index("ix_vendor_aliases_vendor", "vendor_aliases", ["vendor_id"])

    op.create_table(
        "vendor_match_proposals",
        *common_columns(),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("normalized_alias", sa.Text(), nullable=False),
        # Null proposes creating a new vendor with this name.
        sa.Column("vendor_id", UUID, sa.ForeignKey("vendors.id"), nullable=True),
        sa.Column("score", sa.Numeric(5, 2), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("source_id", UUID, nullable=True),
        sa.Column("occurrences", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("decided_by", UUID, nullable=True),
        sa.Column("decided_at", TS, nullable=True),
        sa.Column("resolved_vendor_id", UUID, sa.ForeignKey("vendors.id"), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected')", name="ck_vendor_proposals_status"
        ),
        sa.CheckConstraint(
            "source_type IN ('invoice', 'budget', 'contract', 'import')",
            name="ck_vendor_proposals_source",
        ),
    )
    op.create_index(
        "uq_vendor_proposals_pending",
        "vendor_match_proposals",
        ["normalized_alias"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )

    # ------------------------------------------------------------ budget
    op.create_table(
        "import_templates",
        *common_columns(),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("sheet_name", sa.Text(), nullable=True),
        sa.Column("header_row", sa.Integer(), nullable=False),
        sa.Column("mapping", JSONB, nullable=False),
        sa.Column("options", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        *_archive(),
        sa.CheckConstraint("kind IN ('budget', 'vendors')", name="ck_import_templates_kind"),
    )
    op.create_index(
        "uq_import_templates_name",
        "import_templates",
        ["kind", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    op.create_table(
        "budget_imports",
        *common_columns(),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("sheets", JSONB, nullable=False),
        sa.Column("sheet_name", sa.Text(), nullable=True),
        sa.Column("header_row", sa.Integer(), nullable=True),
        sa.Column("mapping", JSONB, nullable=True),
        sa.Column("options", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("preview_summary", JSONB, nullable=True),
        sa.Column("template_id", UUID, sa.ForeignKey("import_templates.id"), nullable=True),
        sa.Column("version_ids", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("uploaded_by", UUID, nullable=True),
        sa.Column("committed_by", UUID, nullable=True),
        sa.Column("committed_at", TS, nullable=True),
        sa.CheckConstraint(
            "status IN ('uploaded', 'mapped', 'committed')", name="ck_budget_imports_status"
        ),
    )

    op.create_table(
        "budget_versions",
        *common_columns(),
        sa.Column("fiscal_year", sa.Text(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("import_id", UUID, sa.ForeignKey("budget_imports.id"), nullable=True),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("totals", JSONB, nullable=False),
        sa.Column("committed_by", UUID, nullable=True),
        sa.Column("committed_at", TS, nullable=False),
        sa.CheckConstraint("status IN ('active', 'superseded')", name="ck_budget_versions_status"),
        sa.UniqueConstraint("fiscal_year", "version_no", name="uq_budget_versions_no"),
    )
    op.create_index(
        "uq_budget_versions_active",
        "budget_versions",
        ["fiscal_year"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )

    op.create_table(
        "budget_lines",
        *common_columns(),
        sa.Column("version_id", UUID, sa.ForeignKey("budget_versions.id"), nullable=False),
        _department(),
        sa.Column("fiscal_year", sa.Text(), nullable=False),
        sa.Column("cost_centre", sa.Text(), nullable=False),
        sa.Column("project_code", sa.Text(), nullable=False),
        sa.Column("vendor_name", sa.Text(), nullable=True),
        sa.Column("vendor_id", UUID, sa.ForeignKey("vendors.id"), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        # department|fiscal year|cost centre|project code|currency: identifies a line across
        # versions, so spend recorded against an earlier version still counts.
        sa.Column("line_key", sa.Text(), nullable=False),
        sa.Column("source_row", sa.Integer(), nullable=True),
        sa.UniqueConstraint("version_id", "line_key", name="uq_budget_lines_key"),
    )
    op.create_index(
        "ix_budget_lines_candidates",
        "budget_lines",
        ["department_id", "fiscal_year", "currency", "project_code"],
    )
    op.create_index("ix_budget_lines_version", "budget_lines", ["version_id", "line_key"])

    # ------------------------------------------------------------ alerts
    op.create_table(
        "holiday_calendar",
        *common_columns(),
        sa.Column("calendar", sa.Text(), nullable=False),
        sa.Column("holiday_date", sa.Date(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.UniqueConstraint("calendar", "holiday_date", name="uq_holiday_calendar_day"),
    )
    holidays = sa.table(
        "holiday_calendar",
        sa.column("id", UUID),
        sa.column("calendar", sa.Text()),
        sa.column("holiday_date", sa.Date()),
        sa.column("name", sa.Text()),
    )
    op.bulk_insert(
        holidays,
        [
            {"id": new_id(), "calendar": "GB", "holiday_date": day, "name": name}
            for day, name in GB_HOLIDAYS
        ],
    )

    op.create_table(
        "notification_rules",
        *common_columns(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("event_types", pg.ARRAY(sa.Text()), nullable=False),
        sa.Column("contract_types", pg.ARRAY(sa.Text()), nullable=False),
        _department(nullable=True),
        sa.Column("min_value", MONEY, nullable=True),
        sa.Column("max_value", MONEY, nullable=True),
        sa.Column("value_currency", sa.CHAR(3), nullable=True),
        sa.Column("days_before", pg.ARRAY(sa.Integer()), nullable=False),
        sa.Column("channels", pg.ARRAY(sa.Text()), nullable=False),
        sa.Column("recipients", pg.ARRAY(sa.Text()), nullable=False),
        sa.Column("notify_owners", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_archive(),
    )

    op.create_table(
        "alerts",
        *common_columns(),
        sa.Column("alert_key", sa.Text(), nullable=False, unique=True),
        sa.Column("rule_id", UUID, sa.ForeignKey("notification_rules.id"), nullable=False),
        sa.Column("contract_id", UUID, sa.ForeignKey("contracts.id"), nullable=False),
        _department(),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("days_before", sa.Integer(), nullable=False),
        sa.Column("fire_on", sa.Date(), nullable=False),
        sa.Column("run_date", sa.Date(), nullable=False),
        sa.Column("caught_up", sa.Boolean(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="open"),
        sa.Column("contract_title", sa.Text(), nullable=True),
        sa.Column("vendor_name", sa.Text(), nullable=True),
        sa.Column("annual_value_amount", MONEY, nullable=True),
        sa.Column("annual_value_currency", sa.CHAR(3), nullable=True),
        sa.Column("deliveries", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("acknowledged_by", UUID, nullable=True),
        sa.Column("acknowledged_at", TS, nullable=True),
        sa.CheckConstraint("status IN ('open', 'acknowledged')", name="ck_alerts_status"),
        sa.CheckConstraint(
            "event_type IN ('renewal', 'notice_deadline')", name="ck_alerts_event_type"
        ),
    )
    op.create_index("ix_alerts_open", "alerts", ["status", "event_date", "id"])

    # ------------------------------------------------------------ invoices
    op.create_table(
        "invoices",
        *common_columns(),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        _department(),
        sa.Column("document_kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("vendor_name", sa.Text(), nullable=True),
        sa.Column("vendor_key", sa.Text(), nullable=True),
        sa.Column("vendor_id", UUID, sa.ForeignKey("vendors.id"), nullable=True),
        sa.Column("vendor_match", sa.Text(), nullable=False),
        sa.Column("vendor_score", sa.Numeric(5, 2), nullable=True),
        sa.Column("invoice_number", sa.Text(), nullable=True),
        sa.Column("invoice_date", sa.Date(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("currency", sa.CHAR(3), nullable=True),
        sa.Column("subtotal", MONEY, nullable=True),
        sa.Column("discount", MONEY, nullable=True),
        sa.Column("tax", MONEY, nullable=True),
        sa.Column("total", MONEY, nullable=True),
        sa.Column("net_amount", MONEY, nullable=True),
        sa.Column("project_code", sa.Text(), nullable=True),
        sa.Column("contract_reference", sa.Text(), nullable=True),
        sa.Column("contract_id", UUID, sa.ForeignKey("contracts.id"), nullable=True),
        sa.Column("fiscal_year", sa.Text(), nullable=True),
        sa.Column("checks", JSONB, nullable=False),
        sa.Column("flags", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("sources", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("duplicate_of", UUID, sa.ForeignKey("invoices.id"), nullable=True),
        sa.Column("model_id", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("input_hash", sa.Text(), nullable=True),
        *_archive(),
        sa.CheckConstraint(
            "document_kind IN ('invoice', 'credit_note', 'quote', 'proforma')",
            name="ck_invoices_kind",
        ),
        sa.CheckConstraint(
            "status IN ('ready', 'needs_review', 'duplicate', 'excluded')",
            name="ck_invoices_status",
        ),
        sa.CheckConstraint(
            "vendor_match IN ('confirmed', 'proposed', 'unknown')",
            name="ck_invoices_vendor_match",
        ),
    )
    op.create_index("ix_invoices_date", "invoices", ["invoice_date", "id"])
    op.create_index(
        "ix_invoices_duplicate",
        "invoices",
        ["department_id", "vendor_key", "invoice_number"],
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    op.create_table(
        "invoice_lines",
        *common_columns(),
        sa.Column("invoice_id", UUID, sa.ForeignKey("invoices.id"), nullable=False),
        _department(),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("quantity", MONEY, nullable=True),
        sa.Column("unit_price", MONEY, nullable=True),
        sa.Column("amount", MONEY, nullable=True),
        sa.Column("check_ok", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("invoice_id", "line_no", name="uq_invoice_lines_no"),
    )

    # ------------------------------------------------------------ allocations
    op.create_table(
        "allocations",
        *common_columns(),
        sa.Column("invoice_id", UUID, sa.ForeignKey("invoices.id"), nullable=False, unique=True),
        _department(),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("fiscal_year", sa.Text(), nullable=True),
        sa.Column("vendor_id", UUID, sa.ForeignKey("vendors.id"), nullable=True),
        # Snapshot of the invoice facts used for matching (examples for later rankings).
        sa.Column("invoice_summary", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("proposed_line_id", UUID, sa.ForeignKey("budget_lines.id"), nullable=True),
        sa.Column("candidates", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
        sa.Column("confidence_factors", JSONB, nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("exception_reasons", JSONB, nullable=False),
        sa.Column("model_id", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("input_hash", sa.Text(), nullable=True),
        sa.Column("decision", sa.Text(), nullable=True),
        sa.Column("decided_by", UUID, nullable=True),
        sa.Column("decided_at", TS, nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        *_archive(),
        sa.CheckConstraint(
            "status IN ('open', 'confirmed', 'rejected')", name="ck_allocations_status"
        ),
        sa.CheckConstraint(
            "method IN ('rule', 'model', 'heuristic', 'none')", name="ck_allocations_method"
        ),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('auto', 'user')", name="ck_allocations_decision"
        ),
    )
    op.create_index(
        "ix_allocations_open",
        "allocations",
        ["confidence", "id"],
        postgresql_where=sa.text("status = 'open' AND archived_at IS NULL"),
    )

    op.create_table(
        "allocation_ledger",
        *common_columns(),
        sa.Column("allocation_id", UUID, sa.ForeignKey("allocations.id"), nullable=False),
        sa.Column("invoice_id", UUID, sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("budget_line_id", UUID, sa.ForeignKey("budget_lines.id"), nullable=False),
        sa.Column("line_key", sa.Text(), nullable=False),
        _department(),
        sa.Column("fiscal_year", sa.Text(), nullable=False),
        sa.Column("entry_no", sa.Integer(), nullable=False),
        sa.Column("entry_type", sa.Text(), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("reverses_entry_id", UUID, sa.ForeignKey("allocation_ledger.id"), nullable=True),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("posted_by", UUID, nullable=True),
        sa.Column("posted_at", TS, nullable=False),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "entry_type IN ('posting', 'reversal')", name="ck_allocation_ledger_type"
        ),
        sa.CheckConstraint(
            "(entry_type = 'reversal') = (reverses_entry_id IS NOT NULL)",
            name="ck_allocation_ledger_reversal",
        ),
        sa.UniqueConstraint("allocation_id", "entry_no", name="uq_allocation_ledger_entry"),
    )
    op.create_index(
        "uq_allocation_ledger_reverses",
        "allocation_ledger",
        ["reverses_entry_id"],
        unique=True,
        postgresql_where=sa.text("reverses_entry_id IS NOT NULL"),
    )
    op.create_index("ix_allocation_ledger_line", "allocation_ledger", ["line_key"])
    op.create_index(
        "ix_allocation_ledger_allocation", "allocation_ledger", ["allocation_id", "entry_no"]
    )

    op.create_table(
        "allocation_rules",
        *common_columns(),
        _department(),
        sa.Column("vendor_id", UUID, sa.ForeignKey("vendors.id"), nullable=False),
        # '' matches invoices without a project code.
        sa.Column("project_code", sa.Text(), nullable=False),
        sa.Column("target_cost_centre", sa.Text(), nullable=False),
        sa.Column("target_project_code", sa.Text(), nullable=False),
        sa.Column("confirmations", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("hits", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_used_at", TS, nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint(
            "department_id", "vendor_id", "project_code", name="uq_allocation_rules_match"
        ),
    )
    op.execute(BALANCES_VIEW)

    # ------------------------------------------------------------ security
    for table in DEPARTMENT_TABLES:
        _exec(department_rls_statements(table))
    for table in UPDATABLE_TABLES:
        _exec(grant_statements(table, ["SELECT", "INSERT", "UPDATE"], role))
    _exec(grant_statements("holiday_calendar", ["SELECT"], role))
    _exec(append_only_statements("allocation_ledger", role))
    op.execute(f"GRANT SELECT ON allocation_balances TO {ident(role)}")


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS allocation_balances")
    for table in (
        "allocation_rules",
        "allocation_ledger",
        "allocations",
        "invoice_lines",
        "invoices",
        "alerts",
        "notification_rules",
        "holiday_calendar",
        "budget_lines",
        "budget_versions",
        "budget_imports",
        "import_templates",
        "vendor_match_proposals",
        "vendor_aliases",
        "vendors",
    ):
        op.drop_table(table)
