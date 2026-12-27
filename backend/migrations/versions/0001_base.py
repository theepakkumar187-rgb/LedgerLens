"""Base schema: identity, audit and access logs, outbox, jobs, idempotency, scheduler, LLM usage.

Also creates the app role (not an owner, so RLS applies), the RLS helper function and the
append-only trigger function.

Revision ID: 0001_base
Revises:
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from ledgerlens.core.config import get_settings
from ledgerlens.core.ids import new_id
from ledgerlens.core.rls import RLS_FUNCTION_SQL
from ledgerlens.core.schema import (
    APPEND_ONLY_FUNCTION_SQL,
    append_only_statements,
    common_columns,
    grant_statements,
    ident,
)

revision: str = "0001_base"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = pg.UUID(as_uuid=True)
TS = sa.TIMESTAMP(timezone=True)
JSONB = pg.JSONB()


def _exec(statements: list[str]) -> None:
    for statement in statements:
        op.execute(statement)


def _ensure_app_role(role: str, password: str) -> None:
    conn = op.get_bind()
    exists = conn.execute(
        sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}
    ).scalar()
    if not exists:
        # format() quotes the identifier and literal on the server side.
        create_sql = conn.execute(
            sa.text(
                "SELECT format('CREATE ROLE %I LOGIN PASSWORD %L',"
                " CAST(:r AS text), CAST(:p AS text))"
            ),
            {"r": role, "p": password},
        ).scalar_one()
        conn.execute(sa.text(create_sql))
    op.execute(
        f"ALTER ROLE {ident(role)} NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT"
    )
    db_name = conn.execute(sa.text("SELECT current_database()")).scalar_one()
    grant_sql = conn.execute(
        sa.text(
            "SELECT format('GRANT CONNECT ON DATABASE %I TO %I',"
            " CAST(:d AS text), CAST(:r AS text))"
        ),
        {"d": db_name, "r": role},
    ).scalar_one()
    conn.execute(sa.text(grant_sql))
    op.execute(f"GRANT USAGE ON SCHEMA public TO {ident(role)}")


def upgrade() -> None:
    settings = get_settings()
    role = settings.app_db_user
    _ensure_app_role(role, settings.app_db_password.get_secret_value())
    op.execute(RLS_FUNCTION_SQL)
    op.execute(APPEND_ONLY_FUNCTION_SQL)
    op.execute(f"GRANT EXECUTE ON FUNCTION app_can_see_department(uuid) TO {ident(role)}")

    # ------------------------------------------------------------ identity
    op.create_table(
        "departments",
        *common_columns(),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("archived_at", TS, nullable=True),
        sa.Column("archived_by", UUID, nullable=True),
    )
    op.create_table(
        "roles",
        *common_columns(),
        sa.Column("name", sa.Text(), nullable=False, unique=True),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
    )
    op.create_table(
        "users",
        *common_columns(),
        sa.Column("external_subject", sa.Text(), nullable=False, unique=True),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("last_login_at", TS, nullable=True),
        sa.Column("archived_at", TS, nullable=True),
        sa.Column("archived_by", UUID, nullable=True),
    )
    op.create_index("ix_users_email", "users", ["email"])
    op.create_table(
        "user_roles",
        *common_columns(),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("role_id", UUID, sa.ForeignKey("roles.id"), nullable=False),
        sa.Column("department_id", UUID, sa.ForeignKey("departments.id"), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("granted_at", TS, nullable=False),
        sa.Column("revoked_at", TS, nullable=True),
        sa.CheckConstraint("source IN ('idp', 'local')", name="ck_user_roles_source"),
    )
    op.execute(
        "ALTER TABLE user_roles ADD CONSTRAINT uq_user_roles UNIQUE NULLS NOT DISTINCT"
        " (user_id, role_id, department_id)"
    )

    departments = sa.table(
        "departments", sa.column("id", UUID), sa.column("code"), sa.column("name")
    )
    op.bulk_insert(
        departments,
        [
            {"id": new_id(), "code": "IT", "name": "IT"},
            {"id": new_id(), "code": "OPS", "name": "Operations"},
        ],
    )
    roles = sa.table("roles", sa.column("id", UUID), sa.column("name"), sa.column("description"))
    op.bulk_insert(
        roles,
        [
            {"id": new_id(), "name": "Admin", "description": "Full access and administration"},
            {"id": new_id(), "name": "Owner", "description": "Owns contracts in a department"},
            {"id": new_id(), "name": "Finance", "description": "Budgets, invoices, allocations"},
            {"id": new_id(), "name": "Viewer", "description": "Read-only within a department"},
        ],
    )

    # ------------------------------------------------------------ audit and access logs
    op.create_table(
        "audit_log",
        *common_columns(),
        sa.Column("occurred_at", TS, nullable=False),
        sa.Column("actor_user_id", UUID, nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=True),
        sa.Column("department_id", UUID, nullable=True),
        sa.Column("before", JSONB, nullable=True),
        sa.Column("after", JSONB, nullable=True),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.Column("trace_id", sa.Text(), nullable=True),
    )
    op.create_index("ix_audit_log_entity", "audit_log", ["entity_type", "entity_id"])
    op.create_index("ix_audit_log_occurred_at", "audit_log", ["occurred_at"])
    op.create_index("ix_audit_log_actor", "audit_log", ["actor_user_id", "occurred_at"])
    op.create_table(
        "access_log",
        *common_columns(),
        sa.Column("occurred_at", TS, nullable=False),
        sa.Column("user_id", UUID, nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("resource_type", sa.Text(), nullable=False),
        sa.Column("resource_id", sa.Text(), nullable=True),
        sa.Column("department_id", UUID, nullable=True),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.Column("details", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_index("ix_access_log_resource", "access_log", ["resource_type", "resource_id"])
    op.create_index("ix_access_log_user", "access_log", ["user_id", "occurred_at"])

    # ------------------------------------------------------------ outbox and jobs
    op.create_table(
        "outbox",
        *common_columns(),
        sa.Column("event_name", sa.Text(), nullable=False),
        sa.Column("event_version", sa.Integer(), nullable=False),
        sa.Column("aggregate_type", sa.Text(), nullable=False),
        sa.Column("aggregate_id", sa.Text(), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("occurred_at", TS, nullable=False),
        sa.Column("published_at", TS, nullable=True),
        sa.Column("request_id", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_outbox_unpublished",
        "outbox",
        ["occurred_at"],
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.create_table(
        "jobs",
        *common_columns(),
        sa.Column("job_type", sa.Text(), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("5")),
        sa.Column("next_run_at", TS, nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False, unique=True),
        sa.Column("locked_by", sa.Text(), nullable=True),
        sa.Column("locked_at", TS, nullable=True),
        sa.Column("lease_expires_at", TS, nullable=True),
        sa.Column("progress", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("result", JSONB, nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("dead_letter_reason", sa.Text(), nullable=True),
        sa.Column("requested_by", UUID, nullable=True),
        sa.Column("department_id", UUID, nullable=True),
        sa.Column("started_at", TS, nullable=True),
        sa.Column("finished_at", TS, nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'dead', 'cancelled')",
            name="ck_jobs_status",
        ),
    )
    op.create_index(
        "ix_jobs_runnable",
        "jobs",
        ["priority", "next_run_at"],
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index("ix_jobs_requested_by", "jobs", ["requested_by", "created_at"])
    op.create_table(
        "pipeline_steps",
        *common_columns(),
        sa.Column("job_id", UUID, nullable=True),
        sa.Column("file_sha256", sa.Text(), nullable=False),
        sa.Column("step_name", sa.Text(), nullable=False),
        sa.Column("step_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("input", JSONB, nullable=True),
        sa.Column("output", JSONB, nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("started_at", TS, nullable=True),
        sa.Column("finished_at", TS, nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.UniqueConstraint("file_sha256", "step_name", "step_version", name="uq_pipeline_steps"),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')", name="ck_pipeline_steps_status"
        ),
    )
    op.create_table(
        "idempotency_keys",
        *common_columns(),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_headers", JSONB, nullable=True),
        sa.Column("response_body", sa.LargeBinary(), nullable=True),
        sa.Column("expires_at", TS, nullable=False),
        sa.UniqueConstraint("user_id", "key", name="uq_idempotency_keys_user_key"),
        sa.CheckConstraint(
            "status IN ('in_progress', 'completed')", name="ck_idempotency_keys_status"
        ),
    )
    op.create_index("ix_idempotency_keys_expires_at", "idempotency_keys", ["expires_at"])

    # ------------------------------------------------------------ scheduler
    op.create_table(
        "schedules",
        *common_columns(),
        sa.Column("name", sa.Text(), nullable=False, unique=True),
        sa.Column("job_type", sa.Text(), nullable=False),
        sa.Column("interval_seconds", sa.Integer(), nullable=False),
        sa.Column("payload", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("catch_up", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("max_catch_up", sa.Integer(), nullable=False, server_default=sa.text("31")),
        sa.Column("last_window_end", TS, nullable=True),
        sa.CheckConstraint("interval_seconds > 0", name="ck_schedules_interval"),
    )
    op.create_table(
        "scheduler_runs",
        *common_columns(),
        sa.Column("schedule_id", UUID, sa.ForeignKey("schedules.id"), nullable=False),
        sa.Column("window_start", TS, nullable=False),
        sa.Column("window_end", TS, nullable=False),
        sa.Column("job_id", UUID, nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("worker_id", sa.Text(), nullable=True),
        sa.UniqueConstraint("schedule_id", "window_start", name="uq_scheduler_runs_window"),
    )

    # ------------------------------------------------------------ AI usage
    op.create_table(
        "llm_calls",
        *common_columns(),
        sa.Column("occurred_at", TS, nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("prompt_name", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=False),
        sa.Column("input_hash", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cache_write_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        # Per-call costs are fractions of a cent, so six decimals (cost reports round to four).
        sa.Column("cost_amount", sa.Numeric(19, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("cost_currency", sa.CHAR(3), nullable=False, server_default="USD"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("user_id", UUID, nullable=True),
        sa.Column("job_id", UUID, nullable=True),
        sa.Column("request_id", sa.Text(), nullable=True),
    )
    op.create_index("ix_llm_calls_occurred_at", "llm_calls", ["occurred_at"])

    # ------------------------------------------------------------ grants
    _exec(grant_statements("departments", ["SELECT"], role))
    _exec(grant_statements("roles", ["SELECT"], role))
    _exec(grant_statements("users", ["SELECT", "INSERT", "UPDATE"], role))
    _exec(grant_statements("user_roles", ["SELECT", "INSERT", "UPDATE"], role))
    _exec(append_only_statements("audit_log", role))
    _exec(append_only_statements("access_log", role))
    _exec(grant_statements("outbox", ["SELECT", "INSERT", "UPDATE"], role))
    _exec(grant_statements("jobs", ["SELECT", "INSERT", "UPDATE"], role))
    _exec(grant_statements("pipeline_steps", ["SELECT", "INSERT", "UPDATE"], role))
    _exec(grant_statements("idempotency_keys", ["SELECT", "INSERT", "UPDATE", "DELETE"], role))
    _exec(grant_statements("schedules", ["SELECT", "INSERT", "UPDATE"], role))
    _exec(grant_statements("scheduler_runs", ["SELECT", "INSERT", "UPDATE"], role))
    _exec(grant_statements("llm_calls", ["SELECT", "INSERT"], role))
    _exec(grant_statements("alembic_version", ["SELECT"], role))


def downgrade() -> None:
    for table in (
        "llm_calls",
        "scheduler_runs",
        "schedules",
        "idempotency_keys",
        "pipeline_steps",
        "jobs",
        "outbox",
        "access_log",
        "audit_log",
        "user_roles",
        "users",
        "roles",
        "departments",
    ):
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS prevent_mutation()")
    op.execute("DROP FUNCTION IF EXISTS app_can_see_department(uuid)")
