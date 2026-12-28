"""SQL for connectors, their cursors, items, runs and the PPM projects."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id

CONNECTOR_COLUMNS = (
    "c.id, c.name, c.kind, c.description, c.department_id, dep.name AS department_name,"
    " c.config, c.enabled, c.sync_interval_minutes, c.status, c.last_sync_started_at,"
    " c.last_sync_finished_at, c.last_success_at, c.next_sync_at, c.last_error_code,"
    " c.last_error, c.consecutive_failures, c.created_at, c.updated_at, c.row_version,"
    " cur.cursor, coalesce(cur.full_resyncs, 0) AS full_resyncs,"
    " coalesce(cur.token_refreshes, 0) AS token_refreshes, cur.last_full_resync_at,"
    " (SELECT count(*) FROM connector_items i WHERE i.connector_id = c.id"
    "   AND i.status = 'imported') AS imported_items,"
    " (SELECT count(*) FROM connector_items i WHERE i.connector_id = c.id) AS seen_items"
)
_FROM = (
    " FROM connectors c LEFT JOIN departments dep ON dep.id = c.department_id"
    " LEFT JOIN connector_cursors cur ON cur.connector_id = c.id"
)
_UPDATABLE = frozenset(
    {
        "enabled",
        "sync_interval_minutes",
        "status",
        "last_sync_started_at",
        "last_sync_finished_at",
        "last_success_at",
        "next_sync_at",
        "last_error_code",
        "last_error",
        "consecutive_failures",
    }
)


def list_connectors(conn: Connection) -> list[RowMapping]:
    return list(
        conn.execute(
            text(f"SELECT {CONNECTOR_COLUMNS}{_FROM} WHERE c.archived_at IS NULL ORDER BY c.name")
        )
        .mappings()
        .all()
    )


def get_connector(
    conn: Connection, connector_id: uuid.UUID, *, lock: bool = False
) -> RowMapping | None:
    suffix = " FOR UPDATE OF c" if lock else ""
    return (
        conn.execute(
            text(
                f"SELECT {CONNECTOR_COLUMNS}{_FROM}"
                f" WHERE c.id = :id AND c.archived_at IS NULL{suffix}"
            ),
            {"id": connector_id},
        )
        .mappings()
        .first()
    )


def connector_id_by_name(conn: Connection, name: str) -> uuid.UUID | None:
    value = conn.execute(
        text("SELECT id FROM connectors WHERE name = :name AND archived_at IS NULL"),
        {"name": name},
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value else None


def insert_connector(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    connector_id = new_id()
    conn.execute(
        text(
            "INSERT INTO connectors (id, name, kind, description, department_id, config, enabled,"
            " sync_interval_minutes, status, created_at, updated_at)"
            " VALUES (:id, :name, :kind, :description, :department_id, CAST(:config AS jsonb),"
            " :enabled, :interval, 'idle', :now, :now)"
        ),
        {
            "id": connector_id,
            "name": values["name"],
            "kind": values["kind"],
            "description": values.get("description", ""),
            "department_id": values.get("department_id"),
            "config": dumps(values.get("config", {})),
            "enabled": values.get("enabled", True),
            "interval": values.get("sync_interval_minutes", 60),
            "now": now,
        },
    )
    conn.execute(
        text(
            "INSERT INTO connector_cursors (id, connector_id, created_at, updated_at)"
            " VALUES (:id, :cid, :now, :now) ON CONFLICT (connector_id) DO NOTHING"
        ),
        {"id": new_id(), "cid": connector_id, "now": now},
    )
    return connector_id


def update_connector(
    conn: Connection,
    connector_id: uuid.UUID,
    values: dict[str, Any],
    *,
    now: datetime,
    actor: uuid.UUID | None = None,
) -> None:
    unknown = set(values) - _UPDATABLE
    if unknown:
        raise ValueError(f"not updatable: {sorted(unknown)}")
    if not values:
        return
    parts = [f"{c} = :{c}" for c in sorted(values)]
    conn.execute(
        text(
            f"UPDATE connectors SET {', '.join(parts)}, updated_at = :now,"  # noqa: S608
            " updated_by = :actor, row_version = row_version + 1 WHERE id = :id"
        ),
        {**values, "id": connector_id, "now": now, "actor": actor},
    )


def save_cursor(
    conn: Connection,
    connector_id: uuid.UUID,
    cursor: str | None,
    *,
    now: datetime,
    full_resync: bool = False,
    token_refreshes: int = 0,
) -> None:
    conn.execute(
        text(
            "INSERT INTO connector_cursors (id, connector_id, cursor, full_resyncs,"
            " last_full_resync_at, token_refreshes, created_at, updated_at)"
            " VALUES (:id, :cid, :cursor, :fr, CASE WHEN :full THEN CAST(:now AS timestamptz)"
            " END, :tr, :now, :now)"
            " ON CONFLICT (connector_id) DO UPDATE SET cursor = EXCLUDED.cursor,"
            "  full_resyncs = connector_cursors.full_resyncs + EXCLUDED.full_resyncs,"
            "  last_full_resync_at = coalesce(EXCLUDED.last_full_resync_at,"
            "   connector_cursors.last_full_resync_at),"
            "  token_refreshes = connector_cursors.token_refreshes + EXCLUDED.token_refreshes,"
            "  updated_at = EXCLUDED.updated_at, row_version = connector_cursors.row_version + 1"
        ),
        {
            "id": new_id(),
            "cid": connector_id,
            "cursor": cursor,
            "fr": 1 if full_resync else 0,
            "full": full_resync,
            "tr": token_refreshes,
            "now": now,
        },
    )


def find_item(
    conn: Connection, connector_id: uuid.UUID, external_id: str, version: str
) -> RowMapping | None:
    return (
        conn.execute(
            text(
                "SELECT id, status, document_id FROM connector_items WHERE connector_id = :cid"
                " AND external_id = :eid AND version = :v"
            ),
            {"cid": connector_id, "eid": external_id, "v": version},
        )
        .mappings()
        .first()
    )


def upsert_item(
    conn: Connection,
    connector_id: uuid.UUID,
    *,
    external_id: str,
    version: str,
    name: str,
    item_kind: str,
    status: str,
    document_id: uuid.UUID | None,
    detail: str | None,
    now: datetime,
) -> None:
    conn.execute(
        text(
            "INSERT INTO connector_items (id, connector_id, external_id, version, name, item_kind,"
            " status, document_id, detail, last_seen_at, created_at, updated_at)"
            " VALUES (:id, :cid, :eid, :v, :name, :kind, :status, :doc, :detail, :now, :now, :now)"
            " ON CONFLICT (connector_id, external_id, version) DO UPDATE SET"
            "  status = EXCLUDED.status, document_id = EXCLUDED.document_id,"
            "  detail = EXCLUDED.detail, last_seen_at = EXCLUDED.last_seen_at,"
            "  updated_at = EXCLUDED.updated_at, row_version = connector_items.row_version + 1"
        ),
        {
            "id": new_id(),
            "cid": connector_id,
            "eid": external_id,
            "v": version,
            "name": name[:500],
            "kind": item_kind,
            "status": status,
            "doc": document_id,
            "detail": (detail or "")[:1000] or None,
            "now": now,
        },
    )


def list_items(
    conn: Connection,
    connector_id: uuid.UUID,
    *,
    limit: int,
    position: tuple[str, uuid.UUID] | None,
    status: str | None,
) -> list[RowMapping]:
    where = ["connector_id = :cid"]
    params: dict[str, Any] = {"cid": connector_id, "limit": limit + 1}
    if status:
        where.append("status = :status")
        params["status"] = status
    if position:
        where.append("(updated_at, id) < (CAST(:k AS timestamptz), :pid)")
        params["k"], params["pid"] = position
    return list(
        conn.execute(
            text(
                "SELECT id, external_id, version, name, item_kind, status, document_id, detail,"  # noqa: S608
                f" last_seen_at, updated_at FROM connector_items WHERE {' AND '.join(where)}"
                " ORDER BY updated_at DESC, id DESC LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def insert_run(
    conn: Connection,
    connector_id: uuid.UUID,
    *,
    job_id: uuid.UUID | None,
    trigger: str,
    mode: str,
    now: datetime,
) -> uuid.UUID:
    run_id = new_id()
    conn.execute(
        text(
            "INSERT INTO connector_runs (id, connector_id, job_id, trigger, mode, status,"
            " started_at, created_at, updated_at)"
            " VALUES (:id, :cid, :job, :trigger, :mode, 'running', :now, :now, :now)"
        ),
        {
            "id": run_id,
            "cid": connector_id,
            "job": job_id,
            "trigger": trigger,
            "mode": mode,
            "now": now,
        },
    )
    return run_id


def finish_run(
    conn: Connection,
    run_id: uuid.UUID,
    *,
    status: str,
    mode: str,
    stats: dict[str, Any],
    now: datetime,
    error_code: str | None = None,
    error: str | None = None,
) -> None:
    conn.execute(
        text(
            "UPDATE connector_runs SET status = :status, mode = :mode,"
            " stats = CAST(:stats AS jsonb), finished_at = :now, error_code = :code,"
            " error = :error, updated_at = :now, row_version = row_version + 1 WHERE id = :id"
        ),
        {
            "id": run_id,
            "status": status,
            "mode": mode,
            "stats": dumps(stats),
            "now": now,
            "code": error_code,
            "error": (error or "")[:2000] or None,
        },
    )


def list_runs(conn: Connection, connector_id: uuid.UUID, limit: int) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT id, job_id, trigger, mode, status, started_at, finished_at, stats,"
                " error_code, error FROM connector_runs WHERE connector_id = :cid"
                " ORDER BY started_at DESC, id DESC LIMIT :limit"
            ),
            {"cid": connector_id, "limit": limit},
        )
        .mappings()
        .all()
    )


def due_connectors(conn: Connection, now: datetime) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT id, next_sync_at FROM connectors WHERE archived_at IS NULL AND enabled"
                " AND (next_sync_at IS NULL OR next_sync_at <= :now) ORDER BY name"
            ),
            {"now": now},
        )
        .mappings()
        .all()
    )


def active_sync_job(conn: Connection, job_type: str, connector_id: uuid.UUID) -> uuid.UUID | None:
    value = conn.execute(
        text(
            "SELECT id FROM jobs WHERE job_type = :type AND status IN ('queued', 'running')"
            " AND payload->>'connectorId' = :cid ORDER BY created_at LIMIT 1"
        ),
        {"type": job_type, "cid": str(connector_id)},
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value else None


def upsert_project(
    conn: Connection,
    connector_id: uuid.UUID,
    values: dict[str, Any],
    *,
    version: str,
    now: datetime,
) -> bool:
    """Insert or refresh a PPM project by code. Returns True when something changed."""
    row = conn.execute(
        text(
            "INSERT INTO external_projects (id, connector_id, code, name, department_code,"
            " status, manager, source_version, last_synced_at, created_at, updated_at)"
            " VALUES (:id, :cid, :code, :name, :dep, :status, :manager, :v, :now, :now, :now)"
            " ON CONFLICT (code) WHERE archived_at IS NULL DO UPDATE SET name = EXCLUDED.name,"
            "  department_code = EXCLUDED.department_code, status = EXCLUDED.status,"
            "  manager = EXCLUDED.manager, source_version = EXCLUDED.source_version,"
            "  last_synced_at = EXCLUDED.last_synced_at, updated_at = EXCLUDED.updated_at,"
            "  row_version = external_projects.row_version + 1"
            " WHERE external_projects.source_version IS DISTINCT FROM EXCLUDED.source_version"
            " RETURNING id"
        ),
        {
            "id": new_id(),
            "cid": connector_id,
            "code": values["code"],
            "name": values["name"],
            "dep": values.get("department"),
            "status": values.get("status", "active"),
            "manager": values.get("manager"),
            "v": version,
            "now": now,
        },
    ).first()
    return row is not None


def list_projects(
    conn: Connection, *, department_codes: list[str] | None, status: str | None
) -> list[RowMapping]:
    where = ["archived_at IS NULL"]
    params: dict[str, Any] = {}
    if department_codes is not None:
        where.append("department_code = ANY(:codes)")
        params["codes"] = department_codes
    if status:
        where.append("status = :status")
        params["status"] = status
    return list(
        conn.execute(
            text(
                "SELECT id, code, name, department_code, status, manager, source_version,"  # noqa: S608
                f" last_synced_at FROM external_projects WHERE {' AND '.join(where)}"
                " ORDER BY code"
            ),
            params,
        )
        .mappings()
        .all()
    )
