"""SQL for notification rules, alerts, the holiday calendar and alert recipients."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id

RULE_COLUMNS = (
    "r.id, r.name, r.enabled, r.event_types, r.contract_types, r.department_id,"
    " dep.name AS department_name, r.min_value, r.max_value, r.value_currency, r.days_before,"
    " r.channels, r.recipients, r.notify_owners, r.created_at, r.updated_at, r.row_version"
)
_RULE_FROM = " FROM notification_rules r LEFT JOIN departments dep ON dep.id = r.department_id"
_RULE_UPDATABLE = frozenset(
    {
        "name",
        "enabled",
        "event_types",
        "contract_types",
        "department_id",
        "min_value",
        "max_value",
        "value_currency",
        "days_before",
        "channels",
        "recipients",
        "notify_owners",
    }
)


def lock_rules(conn: Connection) -> None:
    conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('alerts:rules', 0))"))


def count_rules(conn: Connection) -> int:
    return int(
        conn.execute(
            text("SELECT count(*) FROM notification_rules WHERE archived_at IS NULL")
        ).scalar_one()
    )


def list_rules(conn: Connection, *, enabled_only: bool = False) -> list[RowMapping]:
    where = "r.archived_at IS NULL" + (" AND r.enabled" if enabled_only else "")
    return list(
        conn.execute(
            text(f"SELECT {RULE_COLUMNS}{_RULE_FROM} WHERE {where} ORDER BY r.created_at, r.id")
        )
        .mappings()
        .all()
    )


def get_rule(conn: Connection, rule_id: uuid.UUID, *, lock: bool = False) -> RowMapping | None:
    suffix = " FOR UPDATE OF r" if lock else ""
    return (
        conn.execute(
            text(
                f"SELECT {RULE_COLUMNS}{_RULE_FROM}"
                f" WHERE r.id = :id AND r.archived_at IS NULL{suffix}"
            ),
            {"id": rule_id},
        )
        .mappings()
        .first()
    )


def insert_rule(
    conn: Connection, values: dict[str, Any], actor: uuid.UUID | None, now: datetime
) -> uuid.UUID:
    rule_id = new_id()
    conn.execute(
        text(
            "INSERT INTO notification_rules (id, name, enabled, event_types, contract_types,"
            " department_id, min_value, max_value, value_currency, days_before, channels,"
            " recipients, notify_owners, created_by, updated_by, created_at, updated_at)"
            " VALUES (:id, :name, :enabled, :event_types, :contract_types, :department_id,"
            " :min_value, :max_value, :value_currency, :days_before, :channels, :recipients,"
            " :notify_owners, :actor, :actor, :now, :now)"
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
    unknown = set(values) - _RULE_UPDATABLE
    if unknown:
        raise ValueError(f"not updatable: {sorted(unknown)}")
    if not values:
        return
    parts = [f"{c} = :{c}" for c in sorted(values)]
    conn.execute(
        text(
            f"UPDATE notification_rules SET {', '.join(parts)}, updated_at = :now,"  # noqa: S608
            " updated_by = :actor, row_version = row_version + 1 WHERE id = :id"
        ),
        {**values, "id": rule_id, "actor": actor, "now": now},
    )


def archive_rule(
    conn: Connection, rule_id: uuid.UUID, actor: uuid.UUID | None, now: datetime
) -> None:
    conn.execute(
        text(
            "UPDATE notification_rules SET archived_at = :now, archived_by = :actor,"
            " updated_at = :now, updated_by = :actor, row_version = row_version + 1"
            " WHERE id = :id"
        ),
        {"id": rule_id, "actor": actor, "now": now},
    )


def holidays(conn: Connection, calendar: str) -> frozenset[date]:
    rows = conn.execute(
        text("SELECT holiday_date FROM holiday_calendar WHERE calendar = :c"), {"c": calendar}
    ).all()
    return frozenset(r[0] for r in rows)


# --------------------------------------------------------------------------- alerts

ALERT_COLUMNS = (
    "a.id, a.alert_key, a.rule_id, r.name AS rule_name, a.contract_id, a.department_id,"
    " dep.name AS department_name, a.event_type, a.event_date, a.days_before, a.fire_on,"
    " a.run_date, a.caught_up, a.status, a.contract_title, a.vendor_name,"
    " a.annual_value_amount, a.annual_value_currency, a.deliveries, a.acknowledged_by,"
    " u.display_name AS acknowledged_by_name, a.acknowledged_at, a.created_at, a.updated_at,"
    " a.row_version"
)
_ALERT_FROM = (
    " FROM alerts a JOIN notification_rules r ON r.id = a.rule_id"
    " JOIN departments dep ON dep.id = a.department_id"
    " LEFT JOIN users u ON u.id = a.acknowledged_by"
)


def insert_alert(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID | None:
    value = conn.execute(
        text(
            "INSERT INTO alerts (id, alert_key, rule_id, contract_id, department_id, event_type,"
            " event_date, days_before, fire_on, run_date, caught_up, status, contract_title,"
            " vendor_name, annual_value_amount, annual_value_currency, created_at, updated_at)"
            " VALUES (:id, :alert_key, :rule_id, :contract_id, :department_id, :event_type,"
            " :event_date, :days_before, :fire_on, :run_date, :caught_up, 'open',"
            " :contract_title, :vendor_name, :annual_value_amount, :annual_value_currency, :now,"
            " :now)"
            " ON CONFLICT (alert_key) DO NOTHING RETURNING id"
        ),
        {**values, "id": new_id(), "now": now},
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value is not None else None


def get_alert(conn: Connection, alert_id: uuid.UUID, *, lock: bool = False) -> RowMapping | None:
    suffix = " FOR UPDATE OF a" if lock else ""
    return (
        conn.execute(
            text(f"SELECT {ALERT_COLUMNS}{_ALERT_FROM} WHERE a.id = :id{suffix}"),
            {"id": alert_id},
        )
        .mappings()
        .first()
    )


def list_alerts(
    conn: Connection,
    *,
    status: str | None,
    event_type: str | None,
    department_id: uuid.UUID | None,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    where = ["true"]
    params: dict[str, Any] = {"limit": limit}
    if status:
        where.append("a.status = :status")
        params["status"] = status
    if event_type:
        where.append("a.event_type = :event_type")
        params["event_type"] = event_type
    if department_id:
        where.append("a.department_id = :dep")
        params["dep"] = department_id
    if after:
        where.append("(a.event_date, a.id) > (CAST(:after_date AS date), :after_id)")
        params["after_date"], params["after_id"] = after
    return list(
        conn.execute(
            text(
                f"SELECT {ALERT_COLUMNS}{_ALERT_FROM}"
                f" WHERE {' AND '.join(where)} ORDER BY a.event_date, a.id LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def open_count(conn: Connection) -> int:
    return int(conn.execute(text("SELECT count(*) FROM alerts WHERE status = 'open'")).scalar_one())


def acknowledge(
    conn: Connection, alert_id: uuid.UUID, actor: uuid.UUID | None, now: datetime
) -> None:
    conn.execute(
        text(
            "UPDATE alerts SET status = 'acknowledged', acknowledged_by = :actor,"
            " acknowledged_at = :now, updated_at = :now, updated_by = :actor,"
            " row_version = row_version + 1 WHERE id = :id"
        ),
        {"id": alert_id, "actor": actor, "now": now},
    )


def set_deliveries(
    conn: Connection, alert_id: uuid.UUID, deliveries: list[dict[str, Any]], now: datetime
) -> None:
    conn.execute(
        text(
            "UPDATE alerts SET deliveries = CAST(:d AS jsonb), updated_at = :now,"
            " row_version = row_version + 1 WHERE id = :id"
        ),
        {"id": alert_id, "d": dumps(deliveries), "now": now},
    )


def owner_emails(conn: Connection, department_id: uuid.UUID) -> list[str]:
    rows = conn.execute(
        text(
            "SELECT DISTINCT u.email FROM users u JOIN user_roles ur ON ur.user_id = u.id"
            " JOIN roles ro ON ro.id = ur.role_id"
            " WHERE ro.name = 'Owner' AND ur.revoked_at IS NULL AND u.archived_at IS NULL"
            " AND ur.department_id = :dep ORDER BY u.email"
        ),
        {"dep": department_id},
    ).all()
    return [str(r[0]) for r in rows]
