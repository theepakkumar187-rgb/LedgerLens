"""Alerts service: notification rules (at most `ALERTS_MAX_RULES`), the daily alert run,
delivery by mail and Teams, acknowledgement, and the needs-date and evergreen queues.

The daily run (`alerts.daily` job, scheduled by the worker's advisory-lock scheduler with missed
day catch-up) reads the latest version of every contract, computes renewal and business-day
adjusted notice deadlines and inserts alerts with a unique key, so repeating a run or catching
up a missed day never creates duplicates. New alerts queue one `alerts.deliver` job each.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, RowMapping

from ledgerlens.core import jobs
from ledgerlens.core.audit import write_audit
from ledgerlens.core.authz import register_permission
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.errors import Conflict, NotFound, ValidationProblem
from ledgerlens.core.notify import MailMessage, MailSender, TeamsSender
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import UnitOfWork, check_if_match, make_etag
from ledgerlens.modules.alerts import repository as repo
from ledgerlens.modules.alerts.domain import (
    ContractTerms,
    Rule,
    contract_events,
    due_alerts,
    is_evergreen,
    needs_date,
    suggested_end_date,
    validate_rule,
)
from ledgerlens.modules.contracts import service as contracts_service

register_permission(
    "alerts:manage", "Manage notification rules and run alerts", ["Admin", "Finance"]
)
register_permission(
    "alerts:acknowledge", "Acknowledge alerts in your departments", ["Admin", "Owner", "Finance"]
)

DAILY_JOB_TYPE = "alerts.daily"
DELIVER_JOB_TYPE = "alerts.deliver"


@dataclass(frozen=True)
class NotificationRule:
    id: uuid.UUID
    name: str
    enabled: bool
    event_types: list[str]
    contract_types: list[str]
    department_id: uuid.UUID | None
    department_name: str | None
    min_value: Decimal | None
    max_value: Decimal | None
    value_currency: str | None
    days_before: list[int]
    channels: list[str]
    recipients: list[str]
    notify_owners: bool
    created_at: datetime
    updated_at: datetime
    row_version: int

    @property
    def etag(self) -> str:
        return make_etag(self.id, self.row_version)

    @classmethod
    def from_row(cls, row: RowMapping) -> NotificationRule:
        return cls(
            id=row["id"],
            name=row["name"],
            enabled=row["enabled"],
            event_types=list(row["event_types"]),
            contract_types=list(row["contract_types"]),
            department_id=row["department_id"],
            department_name=row["department_name"],
            min_value=row["min_value"],
            max_value=row["max_value"],
            value_currency=row["value_currency"].strip() if row["value_currency"] else None,
            days_before=sorted(row["days_before"], reverse=True),
            channels=list(row["channels"]),
            recipients=list(row["recipients"]),
            notify_owners=row["notify_owners"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            row_version=row["row_version"],
        )

    def to_domain(self) -> Rule:
        return Rule(
            id=self.id,
            event_types=tuple(self.event_types),
            contract_types=tuple(self.contract_types),
            department_id=self.department_id,
            min_value=self.min_value,
            max_value=self.max_value,
            value_currency=self.value_currency,
            days_before=tuple(self.days_before),
        )


@dataclass(frozen=True)
class RuleInput:
    name: str
    enabled: bool
    event_types: list[str]
    contract_types: list[str]
    department_id: uuid.UUID | None
    min_value: Decimal | None
    max_value: Decimal | None
    value_currency: str | None
    days_before: list[int]
    channels: list[str]
    recipients: list[str]
    notify_owners: bool

    def values(self) -> dict[str, Any]:
        return {
            "name": self.name.strip()[:200],
            "enabled": self.enabled,
            "event_types": sorted(set(self.event_types)),
            "contract_types": sorted(set(self.contract_types)),
            "department_id": self.department_id,
            "min_value": self.min_value,
            "max_value": self.max_value,
            "value_currency": self.value_currency,
            "days_before": sorted(self.days_before, reverse=True),
            "channels": sorted(set(self.channels)),
            "recipients": sorted({r.strip().lower() for r in self.recipients if r.strip()}),
            "notify_owners": self.notify_owners,
        }


@dataclass(frozen=True)
class Alert:
    id: uuid.UUID
    rule_id: uuid.UUID
    rule_name: str
    contract_id: uuid.UUID
    department_id: uuid.UUID
    department_name: str
    event_type: str
    event_date: date
    days_before: int
    fire_on: date
    run_date: date
    caught_up: bool
    status: str
    contract_title: str | None
    vendor_name: str | None
    annual_value: dict[str, str] | None
    deliveries: list[dict[str, Any]]
    acknowledged_by: uuid.UUID | None
    acknowledged_by_name: str | None
    acknowledged_at: datetime | None
    created_at: datetime
    row_version: int

    @property
    def etag(self) -> str:
        return make_etag(self.id, self.row_version)

    @classmethod
    def from_row(cls, row: RowMapping) -> Alert:
        amount = row["annual_value_amount"]
        return cls(
            id=row["id"],
            rule_id=row["rule_id"],
            rule_name=row["rule_name"],
            contract_id=row["contract_id"],
            department_id=row["department_id"],
            department_name=row["department_name"],
            event_type=row["event_type"],
            event_date=row["event_date"],
            days_before=row["days_before"],
            fire_on=row["fire_on"],
            run_date=row["run_date"],
            caught_up=row["caught_up"],
            status=row["status"],
            contract_title=row["contract_title"],
            vendor_name=row["vendor_name"],
            annual_value=(
                {"amount": f"{amount:.4f}", "currency": row["annual_value_currency"].strip()}
                if amount is not None and row["annual_value_currency"]
                else None
            ),
            deliveries=list(row["deliveries"] or []),
            acknowledged_by=row["acknowledged_by"],
            acknowledged_by_name=row["acknowledged_by_name"],
            acknowledged_at=row["acknowledged_at"],
            created_at=row["created_at"],
            row_version=row["row_version"],
        )


@dataclass(frozen=True)
class RunResult:
    run_date: date
    contracts: int
    rules: int
    created: int
    caught_up: int
    alert_ids: list[uuid.UUID]


@dataclass(frozen=True)
class QueueItem:
    contract_id: uuid.UUID
    department_id: uuid.UUID
    department_name: str
    title: str | None
    vendor_name: str | None
    contract_type: str | None
    effective_date: date | None
    auto_renew: bool | None
    renewal_term_months: int | None
    notice_period_days: int | None
    initial_term_months: int | None
    suggested_end_date: date | None
    annual_value: dict[str, str] | None


# --------------------------------------------------------------------------- rules


def list_rules(conn: Connection) -> list[NotificationRule]:
    return [NotificationRule.from_row(r) for r in repo.list_rules(conn)]


def get_rule(conn: Connection, rule_id: uuid.UUID) -> NotificationRule:
    row = repo.get_rule(conn, rule_id)
    if row is None:
        raise NotFound("rule not found", code="alerts.rule_not_found")
    return NotificationRule.from_row(row)


def _validate(data: RuleInput) -> None:
    errors = validate_rule(
        event_types=data.event_types,
        contract_types=data.contract_types,
        days_before=data.days_before,
        channels=data.channels,
        recipients=data.recipients,
        notify_owners=data.notify_owners,
        min_value=data.min_value,
        max_value=data.max_value,
        value_currency=data.value_currency,
    )
    if not data.name.strip():
        errors.insert(0, {"pointer": "/name", "detail": "Enter a name."})
    if errors:
        raise ValidationProblem(errors, detail="The rule is not valid.")


def create_rule(
    uow: UnitOfWork, data: RuleInput, *, max_rules: int, clock: Clock = system_clock
) -> NotificationRule:
    _validate(data)
    repo.lock_rules(uow.conn)
    if repo.count_rules(uow.conn) >= max_rules:
        raise Conflict(
            f"There can be at most {max_rules} notification rules. Archive one first.",
            code="alerts.rule_limit_reached",
        )
    rule_id = repo.insert_rule(uow.conn, data.values(), uow.actor_id, clock.now())
    uow.audit("alerts.rule_created", "notification_rule", rule_id, after=data.values())
    return get_rule(uow.conn, rule_id)


def update_rule(
    uow: UnitOfWork,
    rule_id: uuid.UUID,
    data: RuleInput,
    *,
    if_match: str | None,
    clock: Clock = system_clock,
) -> NotificationRule:
    row = repo.get_rule(uow.conn, rule_id, lock=True)
    if row is None:
        raise NotFound("rule not found", code="alerts.rule_not_found")
    check_if_match(if_match, make_etag(row["id"], row["row_version"]))
    _validate(data)
    before = NotificationRule.from_row(row)
    repo.update_rule(uow.conn, rule_id, data.values(), uow.actor_id, clock.now())
    uow.audit(
        "alerts.rule_updated",
        "notification_rule",
        rule_id,
        before={k: getattr(before, k) for k in data.values()},
        after=data.values(),
    )
    return get_rule(uow.conn, rule_id)


def archive_rule(
    uow: UnitOfWork, rule_id: uuid.UUID, *, if_match: str | None, clock: Clock = system_clock
) -> None:
    row = repo.get_rule(uow.conn, rule_id, lock=True)
    if row is None:
        raise NotFound("rule not found", code="alerts.rule_not_found")
    check_if_match(if_match, make_etag(row["id"], row["row_version"]))
    repo.archive_rule(uow.conn, rule_id, uow.actor_id, clock.now())
    uow.audit("alerts.rule_archived", "notification_rule", rule_id, before={"name": row["name"]})


# --------------------------------------------------------------------------- daily run


def _terms(view: contracts_service.ContractTermsView) -> ContractTerms:
    return ContractTerms(
        contract_id=view.id,
        department_id=view.department_id,
        title=view.title,
        vendor_name=view.vendor_name,
        contract_type=view.contract_type,
        effective_date=view.effective_date,
        end_date=view.end_date,
        auto_renew=view.auto_renew,
        renewal_term_months=view.renewal_term_months,
        notice_period_days=view.notice_period_days,
        initial_term_months=view.initial_term_months,
        annual_value=view.annual_value_amount,
        currency=view.annual_value_currency,
    )


def run_daily(
    db: Database, settings: Settings, run_date: date, *, clock: Clock = system_clock
) -> RunResult:
    """Create the alerts due on `run_date` (idempotent) and queue their delivery."""
    now = clock.now()
    with db.transaction(DbContext.system()) as conn:
        rules = [NotificationRule.from_row(r) for r in repo.list_rules(conn, enabled_only=True)]
        views = contracts_service.head_terms(conn, run_date)
        holidays = repo.holidays(conn, settings.holiday_calendar)
        by_id = {v.id: v for v in views}
        due = due_alerts(
            [r.to_domain() for r in rules], [_terms(v) for v in views], run_date, holidays
        )
        created: list[uuid.UUID] = []
        caught_up = 0
        # Caught up: created by a run that executed after its day (the worker was down).
        caught_up_run = now.date() > run_date
        for alert in due:
            view = by_id[alert.contract_id]
            was_caught_up = caught_up_run
            alert_id = repo.insert_alert(
                conn,
                {
                    "alert_key": alert.key,
                    "rule_id": alert.rule_id,
                    "contract_id": alert.contract_id,
                    "department_id": view.department_id,
                    "event_type": alert.event_type,
                    "event_date": alert.event_date,
                    "days_before": alert.days_before,
                    "fire_on": alert.fire_on,
                    "run_date": run_date,
                    "caught_up": was_caught_up,
                    "contract_title": view.title,
                    "vendor_name": view.vendor_name,
                    "annual_value_amount": view.annual_value_amount,
                    "annual_value_currency": view.annual_value_currency,
                },
                now,
            )
            if alert_id is None:
                continue
            created.append(alert_id)
            caught_up += was_caught_up
            jobs.enqueue(
                conn,
                DELIVER_JOB_TYPE,
                payload={"alertId": str(alert_id)},
                idempotency_key=f"{DELIVER_JOB_TYPE}:{alert_id}",
                department_id=view.department_id,
                clock=clock,
            )
            write_audit(
                conn,
                actor_user_id=None,
                action="alerts.alert_created",
                entity_type="alert",
                entity_id=alert_id,
                department_id=view.department_id,
                after={
                    "contractId": str(alert.contract_id),
                    "eventType": alert.event_type,
                    "eventDate": alert.event_date.isoformat(),
                    "daysBefore": alert.days_before,
                    "runDate": run_date.isoformat(),
                    "caughtUp": was_caught_up,
                },
                occurred_at=now,
            )
    return RunResult(run_date, len(views), len(rules), len(created), caught_up, created)


def _message(alert: Alert) -> tuple[str, str]:
    what = "Renewal" if alert.event_type == "renewal" else "Notice deadline"
    title = alert.contract_title or "Contract"
    subject = f"{what} in {alert.days_before} days: {title}"
    value = (
        f"{alert.annual_value['currency']} {Decimal(alert.annual_value['amount']):,.2f}"
        if alert.annual_value
        else "not stated"
    )
    lines = [
        f"{what} on {alert.event_date.isoformat()} ({alert.days_before} days).",
        f"Contract: {title}",
        f"Vendor: {alert.vendor_name or 'unknown'}",
        f"Department: {alert.department_name}",
        f"Annual value: {value}",
        f"Rule: {alert.rule_name}",
    ]
    if alert.event_type == "notice_deadline":
        lines.append("Give notice by this date to stop the contract from renewing.")
    if alert.caught_up:
        lines.append("This alert was sent late after a missed daily run.")
    return subject, "\n".join(lines)


def deliver(
    db: Database,
    alert_id: uuid.UUID,
    *,
    mail: MailSender,
    teams: TeamsSender,
    clock: Clock = system_clock,
) -> list[dict[str, Any]]:
    """Send the alert on each channel of its rule that has not been delivered yet."""
    with db.transaction(DbContext.system()) as conn:
        row = repo.get_alert(conn, alert_id)
        if row is None:
            raise NotFound("alert not found", code="alerts.alert_not_found")
        alert = Alert.from_row(row)
        rule_row = repo.get_rule(conn, alert.rule_id)
        rule = NotificationRule.from_row(rule_row) if rule_row else None
        owners = repo.owner_emails(conn, alert.department_id) if rule and rule.notify_owners else []
    deliveries = list(alert.deliveries)
    done = {d["channel"] for d in deliveries if d.get("status") == "sent"}
    if rule is None:
        return deliveries
    subject, body = _message(alert)
    recipients = tuple(sorted(set(rule.recipients) | set(owners)))
    for channel in rule.channels:
        if channel in done:
            continue
        if channel == "email":
            if not recipients:
                deliveries.append({"channel": "email", "status": "skipped", "reason": "none"})
                continue
            message_id = mail.send(MailMessage(recipients, subject, body))
            deliveries.append(
                {
                    "channel": "email",
                    "status": "sent",
                    "backend": mail.name,
                    "recipients": len(recipients),
                    "messageId": message_id,
                    "at": clock.now().isoformat(),
                }
            )
        elif channel == "teams":
            message_id = teams.post(subject, body)
            deliveries.append(
                {
                    "channel": "teams",
                    "status": "sent",
                    "backend": teams.name,
                    "messageId": message_id,
                    "at": clock.now().isoformat(),
                }
            )
        with db.transaction(DbContext.system()) as conn:
            repo.set_deliveries(conn, alert_id, deliveries, clock.now())
    return deliveries


def enqueue_run(uow: UnitOfWork, run_date: date, *, clock: Clock = system_clock) -> uuid.UUID:
    """Queue an on-demand alert run (the scheduler runs one every day)."""
    job_id = jobs.enqueue(
        uow.conn,
        DAILY_JOB_TYPE,
        payload={"runDate": run_date.isoformat(), "manual": True},
        idempotency_key=f"{DAILY_JOB_TYPE}:manual:{run_date.isoformat()}:{clock.now().isoformat()}",
        requested_by=uow.actor_id,
        clock=clock,
    )
    uow.audit("alerts.run_requested", "job", job_id, after={"runDate": run_date.isoformat()})
    return job_id


# --------------------------------------------------------------------------- alerts


def get_alert(conn: Connection, alert_id: uuid.UUID) -> Alert:
    row = repo.get_alert(conn, alert_id)
    if row is None:
        raise NotFound("alert not found", code="alerts.alert_not_found")
    return Alert.from_row(row)


def list_alerts(
    conn: Connection,
    *,
    status: str | None = None,
    event_type: str | None = None,
    department_id: uuid.UUID | None = None,
    after: tuple[str, uuid.UUID] | None = None,
    limit: int = 50,
) -> tuple[list[Alert], tuple[str, uuid.UUID] | None]:
    rows = repo.list_alerts(
        conn,
        status=status,
        event_type=event_type,
        department_id=department_id,
        after=after,
        limit=limit + 1,
    )
    page = rows[:limit]
    nxt = (
        (page[-1]["event_date"].isoformat(), page[-1]["id"]) if len(rows) > limit and page else None
    )
    return [Alert.from_row(r) for r in page], nxt


def open_alert_count(conn: Connection) -> int:
    return repo.open_count(conn)


def acknowledge(
    uow: UnitOfWork, alert_id: uuid.UUID, *, if_match: str | None, clock: Clock = system_clock
) -> Alert:
    row = repo.get_alert(uow.conn, alert_id, lock=True)
    if row is None:
        raise NotFound("alert not found", code="alerts.alert_not_found")
    check_if_match(if_match, make_etag(row["id"], row["row_version"]))
    if row["status"] == "acknowledged":
        return Alert.from_row(row)
    repo.acknowledge(uow.conn, alert_id, uow.actor_id, clock.now())
    uow.audit(
        "alerts.alert_acknowledged",
        "alert",
        alert_id,
        department_id=row["department_id"],
        before={"status": row["status"]},
        after={"status": "acknowledged"},
    )
    return get_alert(uow.conn, alert_id)


# --------------------------------------------------------------------------- queues


def date_queue(conn: Connection, kind: str, today: date) -> list[QueueItem]:
    """Contracts without a usable end date: `needs-date` (a person must enter one, maybe from
    a relative term) or `evergreen` (rolling with no end date)."""
    items: list[QueueItem] = []
    for view in contracts_service.head_terms(conn, today):
        terms = _terms(view)
        if (kind == "evergreen" and not is_evergreen(terms)) or (
            kind == "needs-date" and not needs_date(terms)
        ):
            continue
        items.append(
            QueueItem(
                contract_id=view.id,
                department_id=view.department_id,
                department_name=view.department_name,
                title=view.title,
                vendor_name=view.vendor_name,
                contract_type=view.contract_type,
                effective_date=view.effective_date,
                auto_renew=view.auto_renew,
                renewal_term_months=view.renewal_term_months,
                notice_period_days=view.notice_period_days,
                initial_term_months=view.initial_term_months,
                suggested_end_date=suggested_end_date(terms),
                annual_value=(
                    {
                        "amount": f"{view.annual_value_amount:.4f}",
                        "currency": view.annual_value_currency,
                    }
                    if view.annual_value_amount is not None and view.annual_value_currency
                    else None
                ),
            )
        )
    return items


def upcoming_events(
    conn: Connection, today: date, settings: Settings
) -> list[tuple[contracts_service.ContractTermsView, str, date]]:
    """(contract, event type, date) for every contract event from today on (dashboard)."""
    holidays = repo.holidays(conn, settings.holiday_calendar)
    result: list[tuple[contracts_service.ContractTermsView, str, date]] = []
    for view in contracts_service.head_terms(conn, today):
        for event in contract_events(_terms(view), today, holidays):
            if event.event_date >= today:
                result.append((view, event.event_type, event.event_date))
    return result


__all__ = [
    "DAILY_JOB_TYPE",
    "DELIVER_JOB_TYPE",
    "Alert",
    "NotificationRule",
    "QueueItem",
    "RuleInput",
    "RunResult",
    "acknowledge",
    "archive_rule",
    "create_rule",
    "date_queue",
    "deliver",
    "enqueue_run",
    "get_alert",
    "get_rule",
    "list_alerts",
    "list_rules",
    "open_alert_count",
    "run_daily",
    "upcoming_events",
    "update_rule",
]
