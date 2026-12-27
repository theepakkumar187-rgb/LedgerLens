"""Audit trail (`audit_log`, append-only) and read access log (`access_log`).

`write_audit` must be called with the same connection as the change it describes, so the audit row
commits or rolls back with it. The app role has only SELECT and INSERT on both tables.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id
from ledgerlens.core.time import utcnow


def write_audit(
    conn: Connection,
    *,
    actor_user_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: str | uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    before: Any = None,
    after: Any = None,
    request_id: str | None = None,
    trace_id: str | None = None,
    occurred_at: datetime | None = None,
) -> uuid.UUID:
    audit_id = new_id()
    conn.execute(
        text(
            "INSERT INTO audit_log (id, occurred_at, actor_user_id, action, entity_type, entity_id,"
            " department_id, before, after, request_id, trace_id, created_by, updated_by)"
            " VALUES (:id, :occurred_at, :actor, :action, :entity_type, :entity_id, :department_id,"
            " CAST(:before AS jsonb), CAST(:after AS jsonb), :request_id, :trace_id,"
            " :actor, :actor)"
        ),
        {
            "id": audit_id,
            "occurred_at": occurred_at or utcnow(),
            "actor": actor_user_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": str(entity_id) if entity_id is not None else None,
            "department_id": department_id,
            "before": dumps(before) if before is not None else None,
            "after": dumps(after) if after is not None else None,
            "request_id": request_id,
            "trace_id": trace_id,
        },
    )
    return audit_id


def write_access(
    conn: Connection,
    *,
    user_id: uuid.UUID | None,
    action: str,
    resource_type: str,
    resource_id: str | uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    request_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> uuid.UUID:
    access_id = new_id()
    conn.execute(
        text(
            "INSERT INTO access_log (id, occurred_at, user_id, action, resource_type, resource_id,"
            " department_id, request_id, details, created_by, updated_by)"
            " VALUES (:id, :occurred_at, :user_id, :action, :resource_type, :resource_id,"
            " :department_id, :request_id, CAST(:details AS jsonb), :user_id, :user_id)"
        ),
        {
            "id": access_id,
            "occurred_at": utcnow(),
            "user_id": user_id,
            "action": action,
            "resource_type": resource_type,
            "resource_id": str(resource_id) if resource_id is not None else None,
            "department_id": department_id,
            "request_id": request_id,
            "details": dumps(details or {}),
        },
    )
    return access_id
