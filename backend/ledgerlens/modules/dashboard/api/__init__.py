"""Dashboard API: contracts by vendor, renewals due in 30/60/90 days, annual value at risk,
upcoming dates, budget burn by department and the work waiting for the caller."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import Field

from ledgerlens.core.auth.principal import Principal
from ledgerlens.core.authz import require_permission
from ledgerlens.core.time import system_clock
from ledgerlens.core.web import ApiModel, MoneyModel, UoW
from ledgerlens.modules.dashboard import service as dashboard

router = APIRouter(prefix="/api/v1", tags=["dashboard"])


class VendorStat(ApiModel):
    vendor_name: str
    count: int
    annual_value: list[MoneyModel]


class RenewalWindow(ApiModel):
    within_days: int
    count: int
    annual_value: list[MoneyModel]


class RiskItem(ApiModel):
    contract_id: uuid.UUID
    title: str | None
    vendor_name: str | None
    notice_deadline: date
    renewal_date: date | None
    annual_value: MoneyModel | None


class ValueAtRisk(ApiModel):
    window_days: int
    count: int
    amounts: list[MoneyModel] = Field(
        description="Annual value of auto-renewing contracts whose notice deadline is near"
    )
    items: list[RiskItem]


class UpcomingEvent(ApiModel):
    contract_id: uuid.UUID
    title: str | None
    vendor_name: str | None
    event_type: str
    event_date: date
    days_left: int


class BurnItem(ApiModel):
    department_id: uuid.UUID
    department_code: str
    department_name: str
    budget: MoneyModel
    spent: MoneyModel
    remaining: MoneyModel
    burn_percent: float


class WorkCounts(ApiModel):
    review_queue: int | None
    open_exceptions: int | None
    open_alerts: int | None
    vendor_proposals: int


class DashboardOut(ApiModel):
    as_of: date
    fiscal_year: str | None
    contract_count: int
    contracts_in_review: int
    contracts_by_vendor: list[VendorStat]
    renewals: list[RenewalWindow]
    value_at_risk: ValueAtRisk
    upcoming: list[UpcomingEvent]
    budget_burn: list[BurnItem] | None = Field(description="Null without budget access")
    work: WorkCounts


def _money(amount: object, currency: str) -> MoneyModel:
    return MoneyModel(amount=f"{amount:.4f}", currency=currency)


@router.get(
    "/dashboard",
    summary="Dashboard figures for the caller's departments",
)
def get_dashboard(
    request: Request,
    uow: UoW,
    principal: Annotated[Principal, require_permission("dashboard:read")],
) -> DashboardOut:
    data = dashboard.build(
        uow.conn, principal, request.app.state.settings, system_clock.now().date()
    )
    return DashboardOut.model_validate(
        {
            "asOf": data.as_of,
            "fiscalYear": data.fiscal_year,
            "contractCount": data.contract_count,
            "contractsInReview": data.contracts_in_review,
            "contractsByVendor": data.by_vendor,
            "renewals": data.renewals,
            "valueAtRisk": data.value_at_risk,
            "upcoming": data.upcoming,
            "budgetBurn": (
                [
                    {
                        "departmentId": b.department_id,
                        "departmentCode": b.department_code,
                        "departmentName": b.department_name,
                        "budget": _money(b.budget, b.currency),
                        "spent": _money(b.spent, b.currency),
                        "remaining": _money(b.remaining, b.currency),
                        "burnPercent": round(float(b.spent / b.budget * 100), 1)
                        if b.budget
                        else 0.0,
                    }
                    for b in data.budget_burn
                ]
                if data.budget_burn is not None
                else None
            ),
            "work": data.work,
        }
    )
