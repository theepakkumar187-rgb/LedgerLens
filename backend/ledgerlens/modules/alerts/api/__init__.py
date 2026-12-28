"""Alerts API: alerts with acknowledgement, notification rules, on-demand runs and the
needs-date and evergreen queues."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import Response
from pydantic import Field

from ledgerlens.core.authz import require_permission
from ledgerlens.core.time import system_clock
from ledgerlens.core.web import (
    MAX_PAGE_LIMIT,
    ApiModel,
    MoneyModel,
    OpenApiModel,
    UoW,
    decode_position,
    encode_position,
)
from ledgerlens.modules.alerts import service as alerts

router = APIRouter(prefix="/api/v1", tags=["alerts"])

IF_MATCH_RESPONSES: dict[int | str, dict[str, Any]] = {
    412: {"description": "Changed by someone else"},
    428: {"description": "If-Match missing"},
}
EventType = Literal["renewal", "notice_deadline"]
Channel = Literal["email", "teams"]
ContractType = Literal["saas", "services", "licence", "maintenance", "lease", "other"]
AMOUNT = r"^\d{1,15}(\.\d{1,4})?$"


class DeliveryOut(OpenApiModel):
    channel: str
    status: str


class AlertOut(ApiModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    rule_name: str
    contract_id: uuid.UUID
    department_id: uuid.UUID
    department_name: str
    event_type: str = Field(description="renewal or notice_deadline")
    event_date: date
    days_before: int
    fire_on: date
    run_date: date
    caught_up: bool
    status: str = Field(description="open or acknowledged")
    contract_title: str | None
    vendor_name: str | None
    annual_value: MoneyModel | None
    deliveries: list[DeliveryOut]
    acknowledged_by: uuid.UUID | None
    acknowledged_by_name: str | None
    acknowledged_at: datetime | None
    created_at: datetime
    etag: str


class AlertList(ApiModel):
    items: list[AlertOut]
    next_cursor: str | None
    open: int


class RuleIn(ApiModel):
    name: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    event_types: list[EventType] = Field(min_length=1)
    contract_types: list[ContractType] = Field(
        default_factory=list, description="Empty means every type"
    )
    department_id: uuid.UUID | None = Field(default=None, description="Null means every department")
    min_value: str | None = Field(default=None, pattern=AMOUNT)
    max_value: str | None = Field(default=None, pattern=AMOUNT)
    value_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    days_before: list[int] = Field(min_length=1, max_length=10)
    channels: list[Channel] = Field(min_length=1)
    recipients: list[str] = Field(default_factory=list, max_length=50)
    notify_owners: bool = True

    def to_input(self) -> alerts.RuleInput:
        return alerts.RuleInput(
            name=self.name,
            enabled=self.enabled,
            event_types=list(self.event_types),
            contract_types=list(self.contract_types),
            department_id=self.department_id,
            min_value=Decimal(self.min_value) if self.min_value else None,
            max_value=Decimal(self.max_value) if self.max_value else None,
            value_currency=self.value_currency,
            days_before=self.days_before,
            channels=list(self.channels),
            recipients=[r for r in self.recipients if r.strip()],
            notify_owners=self.notify_owners,
        )


class RuleOut(ApiModel):
    id: uuid.UUID
    name: str
    enabled: bool
    event_types: list[str]
    contract_types: list[str]
    department_id: uuid.UUID | None
    department_name: str | None
    min_value: str | None
    max_value: str | None
    value_currency: str | None
    days_before: list[int]
    channels: list[str]
    recipients: list[str]
    notify_owners: bool
    updated_at: datetime
    etag: str


class RuleList(ApiModel):
    items: list[RuleOut]
    max_rules: int


class RunIn(ApiModel):
    run_date: date | None = None


class RunAccepted(ApiModel):
    job_id: uuid.UUID


class QueueItemOut(ApiModel):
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
    annual_value: MoneyModel | None


class QueueList(ApiModel):
    items: list[QueueItemOut]


def _money(value: dict[str, str] | None) -> MoneyModel | None:
    return MoneyModel(amount=value["amount"], currency=value["currency"]) if value else None


def alert_out(a: alerts.Alert) -> AlertOut:
    return AlertOut(
        id=a.id,
        rule_id=a.rule_id,
        rule_name=a.rule_name,
        contract_id=a.contract_id,
        department_id=a.department_id,
        department_name=a.department_name,
        event_type=a.event_type,
        event_date=a.event_date,
        days_before=a.days_before,
        fire_on=a.fire_on,
        run_date=a.run_date,
        caught_up=a.caught_up,
        status=a.status,
        contract_title=a.contract_title,
        vendor_name=a.vendor_name,
        annual_value=_money(a.annual_value),
        deliveries=[DeliveryOut.model_validate(d) for d in a.deliveries],
        acknowledged_by=a.acknowledged_by,
        acknowledged_by_name=a.acknowledged_by_name,
        acknowledged_at=a.acknowledged_at,
        created_at=a.created_at,
        etag=a.etag,
    )


def rule_out(r: alerts.NotificationRule) -> RuleOut:
    return RuleOut(
        id=r.id,
        name=r.name,
        enabled=r.enabled,
        event_types=r.event_types,
        contract_types=r.contract_types,
        department_id=r.department_id,
        department_name=r.department_name,
        min_value=f"{r.min_value:.4f}" if r.min_value is not None else None,
        max_value=f"{r.max_value:.4f}" if r.max_value is not None else None,
        value_currency=r.value_currency,
        days_before=r.days_before,
        channels=r.channels,
        recipients=r.recipients,
        notify_owners=r.notify_owners,
        updated_at=r.updated_at,
        etag=r.etag,
    )


@router.get(
    "/alerts",
    dependencies=[require_permission("alerts:read")],
    summary="Renewal and notice-deadline alerts in your departments, soonest first",
)
def list_alerts(
    uow: UoW,
    status: Literal["open", "acknowledged"] | None = "open",
    event_type: Annotated[EventType | None, Query(alias="eventType")] = None,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> AlertList:
    items, nxt = alerts.list_alerts(
        uow.conn,
        status=status,
        event_type=event_type,
        department_id=department_id,
        after=decode_position(cursor),
        limit=limit,
    )
    return AlertList(
        items=[alert_out(a) for a in items],
        next_cursor=encode_position(nxt),
        open=alerts.open_alert_count(uow.conn),
    )


@router.post(
    "/alerts/{alert_id}/acknowledgements",
    dependencies=[require_permission("alerts:acknowledge")],
    summary="Acknowledge an alert (If-Match required)",
    responses=IF_MATCH_RESPONSES,
)
def acknowledge_alert(
    alert_id: uuid.UUID,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> AlertOut:
    alert = alerts.acknowledge(uow, alert_id, if_match=if_match)
    response.headers["ETag"] = alert.etag
    return alert_out(alert)


@router.get(
    "/notification-rules",
    dependencies=[require_permission("alerts:read")],
    summary="Notification rules",
)
def list_rules(request: Request, uow: UoW) -> RuleList:
    return RuleList(
        items=[rule_out(r) for r in alerts.list_rules(uow.conn)],
        max_rules=request.app.state.settings.alerts_max_rules,
    )


@router.post(
    "/notification-rules",
    status_code=201,
    dependencies=[require_permission("alerts:manage")],
    summary="Create a notification rule (at most 25)",
)
def create_rule(body: RuleIn, request: Request, uow: UoW, response: Response) -> RuleOut:
    rule = alerts.create_rule(
        uow, body.to_input(), max_rules=request.app.state.settings.alerts_max_rules
    )
    response.headers["ETag"] = rule.etag
    response.headers["Location"] = f"/api/v1/notification-rules/{rule.id}"
    return rule_out(rule)


@router.put(
    "/notification-rules/{rule_id}",
    dependencies=[require_permission("alerts:manage")],
    summary="Replace a notification rule (If-Match required)",
    responses=IF_MATCH_RESPONSES,
)
def update_rule(
    rule_id: uuid.UUID,
    body: RuleIn,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> RuleOut:
    rule = alerts.update_rule(uow, rule_id, body.to_input(), if_match=if_match)
    response.headers["ETag"] = rule.etag
    return rule_out(rule)


@router.delete(
    "/notification-rules/{rule_id}",
    status_code=204,
    dependencies=[require_permission("alerts:manage")],
    summary="Archive a notification rule (If-Match required; nothing is deleted)",
    responses=IF_MATCH_RESPONSES,
)
def archive_rule(
    rule_id: uuid.UUID,
    uow: UoW,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Response:
    alerts.archive_rule(uow, rule_id, if_match=if_match)
    return Response(status_code=204)


@router.post(
    "/alert-runs",
    status_code=202,
    dependencies=[require_permission("alerts:manage")],
    summary="Run the alert check now (it also runs every day)",
)
def run_alerts(body: RunIn, uow: UoW, response: Response) -> RunAccepted:
    job_id = alerts.enqueue_run(uow, body.run_date or system_clock.now().date())
    response.headers["Location"] = f"/api/v1/jobs/{job_id}"
    return RunAccepted(job_id=job_id)


@router.get(
    "/alert-queues/{queue}",
    dependencies=[require_permission("alerts:read")],
    summary="Contracts that need an end date, or that roll on with no end date (evergreen)",
)
def date_queue(queue: Literal["needs-date", "evergreen"], uow: UoW) -> QueueList:
    items = alerts.date_queue(uow.conn, queue, system_clock.now().date())
    return QueueList(
        items=[
            QueueItemOut(
                contract_id=i.contract_id,
                department_id=i.department_id,
                department_name=i.department_name,
                title=i.title,
                vendor_name=i.vendor_name,
                contract_type=i.contract_type,
                effective_date=i.effective_date,
                auto_renew=i.auto_renew,
                renewal_term_months=i.renewal_term_months,
                notice_period_days=i.notice_period_days,
                initial_term_months=i.initial_term_months,
                suggested_end_date=i.suggested_end_date,
                annual_value=_money(i.annual_value),
            )
            for i in items
        ]
    )
