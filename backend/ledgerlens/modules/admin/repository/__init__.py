"""SQL for administration: users and role grants, audit and access logs, jobs, LLM usage and
retention rules. Core tables (users, user_roles, audit_log, access_log, jobs, llm_calls) are read
directly; they belong to the platform, not to a business module."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.ids import new_id
from ledgerlens.modules.admin.domain import like_contains, like_prefix

# --------------------------------------------------------------------------- users

_GRANTS = (
    "coalesce(jsonb_agg(jsonb_build_object('id', ur.id, 'role', ro.name,"
    " 'departmentId', ur.department_id, 'departmentCode', d.code, 'departmentName', d.name,"
    " 'source', ur.source, 'grantedAt', ur.granted_at) ORDER BY ro.name, d.code)"
    " FILTER (WHERE ur.id IS NOT NULL), '[]'::jsonb) AS grants"
)
_USER_FROM = (
    " FROM users u LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.revoked_at IS NULL"
    " LEFT JOIN roles ro ON ro.id = ur.role_id"
    " LEFT JOIN departments d ON d.id = ur.department_id"
)
_USER_COLUMNS = (
    "u.id, u.external_subject, u.email, u.display_name, u.last_login_at, u.created_at,"
    " u.row_version"
)


def list_users(
    conn: Connection, *, q: str | None, role: str | None, limit: int
) -> list[RowMapping]:
    where = ["u.archived_at IS NULL"]
    params: dict[str, Any] = {"limit": limit}
    if q:
        where.append(
            "(u.display_name ILIKE :q ESCAPE '\\' OR u.email ILIKE :q ESCAPE '\\'"
            " OR u.external_subject ILIKE :q ESCAPE '\\')"
        )
        params["q"] = like_contains(q)
    if role:
        where.append(
            "EXISTS (SELECT 1 FROM user_roles r2 JOIN roles ro2 ON ro2.id = r2.role_id"
            " WHERE r2.user_id = u.id AND r2.revoked_at IS NULL AND ro2.name = :role)"
        )
        params["role"] = role
    return list(
        conn.execute(
            text(
                f"SELECT {_USER_COLUMNS}, {_GRANTS}{_USER_FROM}"
                f" WHERE {' AND '.join(where)} GROUP BY u.id"
                " ORDER BY u.display_name, u.id LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def get_user(conn: Connection, user_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text(
                f"SELECT {_USER_COLUMNS}, {_GRANTS}{_USER_FROM}"
                " WHERE u.id = :id AND u.archived_at IS NULL GROUP BY u.id"
            ),
            {"id": user_id},
        )
        .mappings()
        .first()
    )


def grant_history(conn: Connection, user_id: uuid.UUID) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT ur.id, ro.name AS role, ur.department_id, d.code AS department_code,"
                " d.name AS department_name, ur.source, ur.granted_at, ur.revoked_at,"
                " ur.created_by, ur.updated_by"
                " FROM user_roles ur JOIN roles ro ON ro.id = ur.role_id"
                " LEFT JOIN departments d ON d.id = ur.department_id"
                " WHERE ur.user_id = :id ORDER BY ur.granted_at DESC, ur.id"
            ),
            {"id": user_id},
        )
        .mappings()
        .all()
    )


def department_exists(conn: Connection, department_id: uuid.UUID) -> bool:
    return (
        conn.execute(
            text("SELECT 1 FROM departments WHERE id = :id AND archived_at IS NULL"),
            {"id": department_id},
        ).first()
        is not None
    )


def list_departments(conn: Connection) -> list[RowMapping]:
    return list(
        conn.execute(
            text("SELECT id, code, name FROM departments WHERE archived_at IS NULL ORDER BY code")
        )
        .mappings()
        .all()
    )


def insert_local_grant(
    conn: Connection,
    user_id: uuid.UUID,
    role: str,
    department_id: uuid.UUID | None,
    actor: uuid.UUID | None,
    now: datetime,
) -> uuid.UUID | None:
    """Grant a role locally. Returns None when the same grant is already active."""
    value = conn.execute(
        text(
            "INSERT INTO user_roles (id, user_id, role_id, department_id, source, granted_at,"
            " created_at, updated_at, created_by, updated_by)"
            " SELECT :id, :uid, ro.id, :dept, 'local', :now, :now, :now, :actor, :actor"
            " FROM roles ro WHERE ro.name = :role"
            " ON CONFLICT (user_id, role_id, department_id) DO UPDATE SET revoked_at = NULL,"
            "  source = 'local', granted_at = EXCLUDED.granted_at,"
            "  updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by,"
            "  row_version = user_roles.row_version + 1"
            " WHERE user_roles.revoked_at IS NOT NULL RETURNING id"
        ),
        {
            "id": new_id(),
            "uid": user_id,
            "role": role,
            "dept": department_id,
            "actor": actor,
            "now": now,
        },
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value else None


def get_grant(conn: Connection, user_id: uuid.UUID, grant_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text(
                "SELECT ur.id, ro.name AS role, ur.department_id, ur.source, ur.revoked_at"
                " FROM user_roles ur JOIN roles ro ON ro.id = ur.role_id"
                " WHERE ur.id = :gid AND ur.user_id = :uid FOR UPDATE OF ur"
            ),
            {"gid": grant_id, "uid": user_id},
        )
        .mappings()
        .first()
    )


def revoke_grant(
    conn: Connection, grant_id: uuid.UUID, actor: uuid.UUID | None, now: datetime
) -> None:
    conn.execute(
        text(
            "UPDATE user_roles SET revoked_at = :now, updated_at = :now, updated_by = :actor,"
            " row_version = row_version + 1 WHERE id = :id AND revoked_at IS NULL"
        ),
        {"id": grant_id, "now": now, "actor": actor},
    )


# --------------------------------------------------------------------------- logs


def _keyset(
    where: list[str], params: dict[str, Any], position: tuple[str, uuid.UUID] | None, alias: str
) -> None:
    if position:
        where.append(f"({alias}.occurred_at, {alias}.id) < (CAST(:pos_k AS timestamptz), :pos_id)")
        params["pos_k"], params["pos_id"] = position


def list_audit(
    conn: Connection,
    *,
    actor_id: uuid.UUID | None,
    action: str | None,
    entity_type: str | None,
    entity_id: str | None,
    department_id: uuid.UUID | None,
    occurred_from: datetime | None,
    occurred_to: datetime | None,
    position: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    where: list[str] = ["TRUE"]
    params: dict[str, Any] = {"limit": limit + 1}
    if actor_id:
        where.append("a.actor_user_id = :actor")
        params["actor"] = actor_id
    if action:
        where.append("a.action LIKE :action ESCAPE '\\'")
        params["action"] = like_prefix(action)
    if entity_type:
        where.append("a.entity_type = :etype")
        params["etype"] = entity_type
    if entity_id:
        where.append("a.entity_id = :eid")
        params["eid"] = entity_id
    if department_id:
        where.append("a.department_id = :dep")
        params["dep"] = department_id
    if occurred_from:
        where.append("a.occurred_at >= :from")
        params["from"] = occurred_from
    if occurred_to:
        where.append("a.occurred_at < :to")
        params["to"] = occurred_to
    _keyset(where, params, position, "a")
    return list(
        conn.execute(
            text(
                "SELECT a.id, a.occurred_at, a.actor_user_id, u.display_name AS actor_name,"  # noqa: S608
                " u.email AS actor_email, a.action, a.entity_type, a.entity_id, a.department_id,"
                " d.name AS department_name, a.before, a.after, a.request_id, a.trace_id"
                " FROM audit_log a LEFT JOIN users u ON u.id = a.actor_user_id"
                " LEFT JOIN departments d ON d.id = a.department_id"
                f" WHERE {' AND '.join(where)} ORDER BY a.occurred_at DESC, a.id DESC LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def list_access(
    conn: Connection,
    *,
    user_id: uuid.UUID | None,
    action: str | None,
    resource_type: str | None,
    resource_id: str | None,
    department_id: uuid.UUID | None,
    occurred_from: datetime | None,
    occurred_to: datetime | None,
    position: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    where: list[str] = ["TRUE"]
    params: dict[str, Any] = {"limit": limit + 1}
    if user_id:
        where.append("a.user_id = :uid")
        params["uid"] = user_id
    if action:
        where.append("a.action LIKE :action ESCAPE '\\'")
        params["action"] = like_prefix(action)
    if resource_type:
        where.append("a.resource_type = :rtype")
        params["rtype"] = resource_type
    if resource_id:
        where.append("a.resource_id = :rid")
        params["rid"] = resource_id
    if department_id:
        where.append("a.department_id = :dep")
        params["dep"] = department_id
    if occurred_from:
        where.append("a.occurred_at >= :from")
        params["from"] = occurred_from
    if occurred_to:
        where.append("a.occurred_at < :to")
        params["to"] = occurred_to
    _keyset(where, params, position, "a")
    return list(
        conn.execute(
            text(
                "SELECT a.id, a.occurred_at, a.user_id, u.display_name AS user_name,"  # noqa: S608
                " u.email AS user_email, a.action, a.resource_type, a.resource_id,"
                " a.department_id, d.name AS department_name, a.request_id, a.details"
                " FROM access_log a LEFT JOIN users u ON u.id = a.user_id"
                " LEFT JOIN departments d ON d.id = a.department_id"
                f" WHERE {' AND '.join(where)} ORDER BY a.occurred_at DESC, a.id DESC LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def distinct_values(conn: Connection, table: str, column: str, limit: int = 300) -> list[str]:
    allowed = {
        ("audit_log", "action"),
        ("audit_log", "entity_type"),
        ("access_log", "action"),
        ("access_log", "resource_type"),
        ("jobs", "job_type"),
    }
    if (table, column) not in allowed:
        raise ValueError("not a filter column")
    rows = conn.execute(
        text(f"SELECT DISTINCT {column} FROM {table} ORDER BY 1 LIMIT :limit"),  # noqa: S608
        {"limit": limit},
    ).all()
    return [str(r[0]) for r in rows]


# --------------------------------------------------------------------------- jobs

_JOB_COLUMNS = (
    "j.id, j.job_type, j.status, j.priority, j.attempts, j.max_attempts, j.next_run_at,"
    " j.progress, j.last_error, j.dead_letter_reason, j.requested_by,"
    " u.display_name AS requested_by_name, j.department_id, j.created_at, j.updated_at,"
    " j.started_at, j.finished_at"
)


def list_jobs(
    conn: Connection,
    *,
    status: str | None,
    job_type: str | None,
    position: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    where: list[str] = ["TRUE"]
    params: dict[str, Any] = {"limit": limit + 1}
    if status:
        where.append("j.status = :status")
        params["status"] = status
    if job_type:
        where.append("j.job_type = :type")
        params["type"] = job_type
    if position:
        where.append("(j.created_at, j.id) < (CAST(:pos_k AS timestamptz), :pos_id)")
        params["pos_k"], params["pos_id"] = position
    return list(
        conn.execute(
            text(
                f"SELECT {_JOB_COLUMNS} FROM jobs j LEFT JOIN users u ON u.id = j.requested_by"  # noqa: S608
                f" WHERE {' AND '.join(where)} ORDER BY j.created_at DESC, j.id DESC LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def job_counts(conn: Connection) -> dict[str, int]:
    rows = conn.execute(text("SELECT status, count(*) FROM jobs GROUP BY status")).all()
    return {str(r[0]): int(r[1]) for r in rows}


# --------------------------------------------------------------------------- LLM usage


def usage_totals(conn: Connection, since: datetime) -> RowMapping:
    return (
        conn.execute(
            text(
                "SELECT count(*) AS calls,"
                " coalesce(sum(input_tokens), 0) AS input_tokens,"
                " coalesce(sum(output_tokens), 0) AS output_tokens,"
                " coalesce(sum(cache_read_tokens), 0) AS cache_read_tokens,"
                " coalesce(sum(cache_write_tokens), 0) AS cache_write_tokens,"
                " coalesce(sum(cost_amount), 0) AS cost,"
                " coalesce(avg(latency_ms), 0) AS avg_latency_ms,"
                " count(*) FILTER (WHERE status <> 'ok') AS errors"
                " FROM llm_calls WHERE occurred_at >= :since"
            ),
            {"since": since},
        )
        .mappings()
        .one()
    )


def usage_by_day(conn: Connection, since: datetime) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT (occurred_at AT TIME ZONE 'UTC')::date AS day, count(*) AS calls,"
                " coalesce(sum(input_tokens), 0) AS input_tokens,"
                " coalesce(sum(output_tokens), 0) AS output_tokens,"
                " coalesce(sum(cost_amount), 0) AS cost"
                " FROM llm_calls WHERE occurred_at >= :since GROUP BY 1 ORDER BY 1"
            ),
            {"since": since},
        )
        .mappings()
        .all()
    )


def usage_by_prompt(conn: Connection, since: datetime) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT prompt_name, prompt_version, model_id, provider, count(*) AS calls,"
                " coalesce(sum(input_tokens), 0) AS input_tokens,"
                " coalesce(sum(output_tokens), 0) AS output_tokens,"
                " coalesce(sum(cost_amount), 0) AS cost,"
                " coalesce(avg(latency_ms), 0) AS avg_latency_ms,"
                " count(*) FILTER (WHERE status <> 'ok') AS errors"
                " FROM llm_calls WHERE occurred_at >= :since"
                " GROUP BY prompt_name, prompt_version, model_id, provider"
                " ORDER BY cost DESC, calls DESC"
            ),
            {"since": since},
        )
        .mappings()
        .all()
    )


def spend_since(conn: Connection, since: datetime) -> Any:
    return conn.execute(
        text("SELECT coalesce(sum(cost_amount), 0) FROM llm_calls WHERE occurred_at >= :since"),
        {"since": since},
    ).scalar_one()


# --------------------------------------------------------------------------- retention rules

_RULE_COLUMNS = (
    "id, document_type, retain_days, enabled, description, created_at, updated_at, row_version"
)


def count_rules(conn: Connection) -> int:
    return int(
        conn.execute(
            text("SELECT count(*) FROM retention_rules WHERE archived_at IS NULL")
        ).scalar_one()
    )


def lock_rules(conn: Connection) -> None:
    conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('admin:retention', 0))"))


def list_rules(conn: Connection, *, enabled_only: bool = False) -> list[RowMapping]:
    where = "archived_at IS NULL" + (" AND enabled" if enabled_only else "")
    return list(
        conn.execute(
            text(
                f"SELECT {_RULE_COLUMNS} FROM retention_rules WHERE {where}"  # noqa: S608
                " ORDER BY document_type"
            )
        )
        .mappings()
        .all()
    )


def get_rule(conn: Connection, rule_id: uuid.UUID, *, lock: bool = False) -> RowMapping | None:
    suffix = " FOR UPDATE" if lock else ""
    return (
        conn.execute(
            text(
                f"SELECT {_RULE_COLUMNS} FROM retention_rules"  # noqa: S608
                f" WHERE id = :id AND archived_at IS NULL{suffix}"
            ),
            {"id": rule_id},
        )
        .mappings()
        .first()
    )


def rule_for_type(conn: Connection, document_type: str) -> uuid.UUID | None:
    value = conn.execute(
        text("SELECT id FROM retention_rules WHERE document_type = :t AND archived_at IS NULL"),
        {"t": document_type},
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value else None


def insert_rule(
    conn: Connection, values: dict[str, Any], actor: uuid.UUID | None, now: datetime
) -> uuid.UUID:
    rule_id = new_id()
    conn.execute(
        text(
            "INSERT INTO retention_rules (id, document_type, retain_days, enabled, description,"
            " created_by, updated_by, created_at, updated_at)"
            " VALUES (:id, :document_type, :retain_days, :enabled, :description, :actor, :actor,"
            " :now, :now)"
        ),
        {**values, "id": rule_id, "actor": actor, "now": now},
    )
    return rule_id


def update_rule(
    conn: Connection,
    rule_id: uuid.UUID,
    values: dict[str, Any],
    actor: uuid.UUID | None,
    now: datetime,
) -> None:
    allowed = {"retain_days", "enabled", "description"}
    if set(values) - allowed:
        raise ValueError("not updatable")
    if not values:
        return
    parts = [f"{c} = :{c}" for c in sorted(values)]
    conn.execute(
        text(
            f"UPDATE retention_rules SET {', '.join(parts)}, updated_at = :now,"  # noqa: S608
            " updated_by = :actor, row_version = row_version + 1 WHERE id = :id"
        ),
        {**values, "id": rule_id, "actor": actor, "now": now},
    )


def archive_rule(
    conn: Connection, rule_id: uuid.UUID, actor: uuid.UUID | None, now: datetime
) -> None:
    conn.execute(
        text(
            "UPDATE retention_rules SET archived_at = :now, archived_by = :actor,"
            " updated_at = :now, updated_by = :actor, row_version = row_version + 1"
            " WHERE id = :id"
        ),
        {"id": rule_id, "actor": actor, "now": now},
    )
