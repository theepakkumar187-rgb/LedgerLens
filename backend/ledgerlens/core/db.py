"""Database access: SQLAlchemy 2 (sync, psycopg 3) engine and per-transaction RLS context.

The API and worker connect as the app role (`ledgerlens_app`), which owns no tables, so row-level
security applies. Every transaction sets `app.user_id`, `app.roles` and `app.departments` with
`set_config(..., is_local => true)`, the parameterised form of `SET LOCAL`.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, Engine, create_engine, text

ALL_DEPARTMENTS = "*"


def _json_default(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, set | frozenset | tuple):
        return list(value)
    raise TypeError(f"not JSON serialisable: {type(value).__name__}")


def dumps(value: Any) -> str:
    """JSON for jsonb parameters (UUID, Decimal and datetimes become strings)."""
    return json.dumps(value, default=_json_default, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class DbContext:
    """Who is acting, as seen by RLS policies."""

    user_id: uuid.UUID | None
    roles: Sequence[str] = ()
    department_ids: Sequence[uuid.UUID] = ()
    all_departments: bool = False
    extra: dict[str, str] = field(default_factory=dict)

    @classmethod
    def system(cls) -> DbContext:
        return cls(user_id=None, roles=("system",), all_departments=True)

    @property
    def departments_setting(self) -> str:
        if self.all_departments:
            return ALL_DEPARTMENTS
        return ",".join(str(d) for d in self.department_ids)


def apply_context(conn: Connection, ctx: DbContext) -> None:
    conn.execute(
        text(
            "SELECT set_config('app.user_id', :user_id, true),"
            " set_config('app.roles', :roles, true),"
            " set_config('app.departments', :departments, true)"
        ),
        {
            "user_id": str(ctx.user_id) if ctx.user_id else "",
            "roles": ",".join(ctx.roles),
            "departments": ctx.departments_setting,
        },
    )


class Database:
    def __init__(self, url: str, *, pool_size: int = 10, echo: bool = False) -> None:
        self.url = url
        self.engine: Engine = create_engine(
            url,
            pool_size=pool_size,
            max_overflow=pool_size,
            pool_pre_ping=True,
            echo=echo,
            connect_args={"options": "-c timezone=UTC"},
        )

    @contextmanager
    def transaction(self, ctx: DbContext) -> Iterator[Connection]:
        """One transaction with the caller's RLS context; commits on success, rolls back on
        error. There is no default: use `system_transaction()` for the all-departments case."""
        with self.engine.begin() as conn:
            apply_context(conn, ctx)
            yield conn

    @contextmanager
    def system_transaction(self) -> Iterator[Connection]:
        """A transaction with the system context, which sees every department. Only for
        infrastructure (authentication, queue, scheduler, usage metering) and for reads that
        follow an explicit access check."""
        with self.transaction(DbContext.system()) as conn:
            yield conn

    @contextmanager
    def connect(self) -> Iterator[Connection]:
        """A connection without an implicit transaction scope (caller manages it)."""
        with self.engine.connect() as conn:
            yield conn

    def dispose(self) -> None:
        self.engine.dispose()
