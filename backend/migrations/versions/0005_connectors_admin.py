"""Connectors, PPM projects, retention rules and document retention.

- `connectors` (one row per configured source: drop folder, SharePoint/OneDrive, mailbox,
  ManageEngine, PPM) with sync status, `connector_cursors` (delta token per connector),
  `connector_items` (every item seen, by external id and version, so a re-sync never imports a
  file twice) and `connector_runs` (one row per sync with its counts and error).
- `external_projects`: project codes synced read-only from the PPM system.
- `retention_rules` (at most RETENTION_MAX_RULES, one per document type) and the archive reason
  on documents. Retention archives rows; nothing is deleted.

Connector and retention tables hold no department data and are Admin-only through the API, so
they have no row-level security. The app role gets SELECT, INSERT and UPDATE (no DELETE).

Revision ID: 0005_connectors_admin
Revises: 0004_search_chat
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from ledgerlens.core.config import get_settings
from ledgerlens.core.schema import common_columns, grant_statements

revision: str = "0005_connectors_admin"
down_revision: str | None = "0004_search_chat"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = pg.UUID(as_uuid=True)
TS = sa.TIMESTAMP(timezone=True)
JSONB = pg.JSONB()

TABLES = (
    "connectors",
    "connector_cursors",
    "connector_items",
    "connector_runs",
    "external_projects",
    "retention_rules",
)


def _exec(statements: list[str]) -> None:
    for statement in statements:
        op.execute(statement)


def _archive() -> list[sa.Column]:  # type: ignore[type-arg]
    return [sa.Column("archived_at", TS, nullable=True), sa.Column("archived_by", UUID)]


def upgrade() -> None:
    role = get_settings().app_db_user

    # ------------------------------------------------------------ connectors
    op.create_table(
        "connectors",
        *common_columns(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        # Documents from the source land in this department (null for record-only sources).
        sa.Column("department_id", UUID, sa.ForeignKey("departments.id"), nullable=True),
        sa.Column("config", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sync_interval_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("status", sa.Text(), nullable=False, server_default="idle"),
        sa.Column("last_sync_started_at", TS, nullable=True),
        sa.Column("last_sync_finished_at", TS, nullable=True),
        sa.Column("last_success_at", TS, nullable=True),
        sa.Column("next_sync_at", TS, nullable=True),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        *_archive(),
        sa.CheckConstraint(
            "kind IN ('drop_folder', 'sharepoint', 'mailbox', 'manageengine', 'ppm')",
            name="ck_connectors_kind",
        ),
        sa.CheckConstraint(
            "status IN ('idle', 'syncing', 'ok', 'throttled', 'degraded', 'error')",
            name="ck_connectors_status",
        ),
        sa.CheckConstraint("sync_interval_minutes >= 5", name="ck_connectors_interval"),
    )
    op.create_index(
        "uq_connectors_name",
        "connectors",
        ["name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_table(
        "connector_cursors",
        *common_columns(),
        sa.Column("connector_id", UUID, sa.ForeignKey("connectors.id"), nullable=False),
        sa.Column("cursor", sa.Text(), nullable=True),
        sa.Column("full_resyncs", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_full_resync_at", TS, nullable=True),
        sa.Column("token_refreshes", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("connector_id", name="uq_connector_cursors_connector"),
    )
    op.create_table(
        "connector_items",
        *common_columns(),
        sa.Column("connector_id", UUID, sa.ForeignKey("connectors.id"), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("item_kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id"), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("last_seen_at", TS, nullable=False),
        sa.CheckConstraint("item_kind IN ('file', 'record')", name="ck_connector_items_kind"),
        sa.CheckConstraint(
            "status IN ('imported', 'duplicate', 'skipped', 'failed', 'deleted', 'synced')",
            name="ck_connector_items_status",
        ),
        sa.UniqueConstraint(
            "connector_id", "external_id", "version", name="uq_connector_items_version"
        ),
    )
    op.create_index(
        "ix_connector_items_connector", "connector_items", ["connector_id", "updated_at"]
    )
    op.create_table(
        "connector_runs",
        *common_columns(),
        sa.Column("connector_id", UUID, sa.ForeignKey("connectors.id"), nullable=False),
        sa.Column("job_id", UUID, nullable=True),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("finished_at", TS, nullable=True),
        sa.Column("stats", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint("trigger IN ('schedule', 'manual')", name="ck_connector_runs_trigger"),
        sa.CheckConstraint("mode IN ('delta', 'full')", name="ck_connector_runs_mode"),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'throttled')",
            name="ck_connector_runs_status",
        ),
    )
    op.create_index("ix_connector_runs_connector", "connector_runs", ["connector_id", "started_at"])

    op.create_table(
        "external_projects",
        *common_columns(),
        sa.Column("connector_id", UUID, sa.ForeignKey("connectors.id"), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("department_code", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("manager", sa.Text(), nullable=True),
        sa.Column("source_version", sa.Text(), nullable=False),
        sa.Column("last_synced_at", TS, nullable=False),
        *_archive(),
    )
    op.create_index(
        "uq_external_projects_code",
        "external_projects",
        ["code"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    # ------------------------------------------------------------ retention
    op.create_table(
        "retention_rules",
        *common_columns(),
        sa.Column("document_type", sa.Text(), nullable=False),
        sa.Column("retain_days", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        *_archive(),
        sa.CheckConstraint(
            "retain_days BETWEEN 1 AND 36500", name="ck_retention_rules_retain_days"
        ),
    )
    op.create_index(
        "uq_retention_rules_type",
        "retention_rules",
        ["document_type"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.add_column("documents", sa.Column("archive_reason", sa.Text(), nullable=True))
    op.add_column(
        "documents",
        sa.Column("retention_rule_id", UUID, sa.ForeignKey("retention_rules.id"), nullable=True),
    )

    for table in TABLES:
        _exec(grant_statements(table, ["SELECT", "INSERT", "UPDATE"], role))


def downgrade() -> None:
    op.drop_column("documents", "retention_rule_id")
    op.drop_column("documents", "archive_reason")
    for table in reversed(TABLES):
        op.drop_table(table)
