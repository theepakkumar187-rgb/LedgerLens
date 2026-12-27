"""Helpers for Alembic migrations: common columns, app role grants, RLS and append-only tables.

Every table gets: id uuid (UUIDv7 from the app), created_at, updated_at, created_by, updated_by,
row_version. The app role owns nothing and gets only the privileges a table needs; no table grants
DELETE except short-lived caches (idempotency keys).
"""

from __future__ import annotations

import re
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from ledgerlens.core.rls import department_rls_statements

APP_ROLE_DEFAULT = "ledgerlens_app"
_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_PRIVS = {"SELECT", "INSERT", "UPDATE", "DELETE"}


def ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"invalid SQL identifier: {name!r}")
    return name


def common_columns() -> list[sa.Column[Any]]:
    return [
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("created_by", pg.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", pg.UUID(as_uuid=True), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    ]


def grant_statements(table: str, privileges: list[str], role: str = APP_ROLE_DEFAULT) -> list[str]:
    privs = [p.upper() for p in privileges]
    if not privs or set(privs) - _PRIVS:
        raise ValueError(f"invalid privileges: {privileges}")
    t, r = ident(table), ident(role)
    return [f"REVOKE ALL ON {t} FROM {r}", f"GRANT {', '.join(privs)} ON {t} TO {r}"]


APPEND_ONLY_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION prevent_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'table % is append-only', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
END
$$;
"""


def append_only_statements(table: str, role: str = APP_ROLE_DEFAULT) -> list[str]:
    """SELECT and INSERT only for the app role, plus a trigger that blocks UPDATE/DELETE for all."""
    t, r = ident(table), ident(role)
    return [
        *grant_statements(t, ["SELECT", "INSERT"], r),
        f"REVOKE UPDATE, DELETE, TRUNCATE ON {t} FROM {r}",
        f"DROP TRIGGER IF EXISTS {t}_append_only ON {t}",
        f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t}"
        " FOR EACH ROW EXECUTE FUNCTION prevent_mutation()",
        f"DROP TRIGGER IF EXISTS {t}_no_truncate ON {t}",
        f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t}"
        " FOR EACH STATEMENT EXECUTE FUNCTION prevent_mutation()",
    ]


__all__ = [
    "APPEND_ONLY_FUNCTION_SQL",
    "APP_ROLE_DEFAULT",
    "append_only_statements",
    "common_columns",
    "department_rls_statements",
    "grant_statements",
    "ident",
]
