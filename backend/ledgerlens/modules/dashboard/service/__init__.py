"""Dashboard service: one read model composed from the contracts, alerts, allocations and
vendors services. Sections the caller may not see (budget, exceptions, alerts) are left out."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection

from ledgerlens.core.auth.principal import Principal
from ledgerlens.core.authz import permission_scope, principal_has_permission
from ledgerlens.core.config import Settings
from ledgerlens.modules.alerts import service as alerts_service
from ledgerlens.modules.allocations import service as allocations_service
from ledgerlens.modules.budget import service as budget_service
from ledgerlens.modules.contracts import service as contracts_service
from ledgerlens.modules.vendors import service as vendors_service

RENEWAL_WINDOWS = (30, 60, 90)
RISK_WINDOW_DAYS = 90
TOP_VENDORS = 8


def _money_list(sums: dict[str, Decimal]) -> list[dict[str, str]]:
    return [{"amount": f"{v:.4f}", "currency": c} for c, v in sorted(sums.items())]


@dataclass
class Dashboard:
    as_of: date
    fiscal_year: str | None
    contract_count: int
    contracts_in_review: int
    by_vendor: list[dict[str, Any]]
    renewals: list[dict[str, Any]]
    value_at_risk: dict[str, Any]
    upcoming: list[dict[str, Any]]
    budget_burn: list[allocations_service.DepartmentBurn] | None
    work: dict[str, int | None] = field(default_factory=dict)


def build(conn: Connection, principal: Principal, settings: Settings, today: date) -> Dashboard:
    heads = contracts_service.head_terms(conn, today)
    by_vendor: dict[str, dict[str, Any]] = {}
    for view in heads:
        name = view.vendor_name or "Unknown vendor"
        entry = by_vendor.setdefault(name, {"count": 0, "values": defaultdict(Decimal)})
        entry["count"] += 1
        if view.annual_value_amount is not None and view.annual_value_currency:
            entry["values"][view.annual_value_currency] += view.annual_value_amount
    vendors = sorted(by_vendor.items(), key=lambda kv: (-kv[1]["count"], kv[0]))[:TOP_VENDORS]

    events = alerts_service.upcoming_events(conn, today, settings)
    renewals = []
    for days in RENEWAL_WINDOWS:
        limit = today + timedelta(days=days)
        due = [v for v, kind, d in events if kind == "renewal" and d <= limit]
        sums: dict[str, Decimal] = defaultdict(Decimal)
        for view in due:
            if view.annual_value_amount is not None and view.annual_value_currency:
                sums[view.annual_value_currency] += view.annual_value_amount
        renewals.append({"withinDays": days, "count": len(due), "annualValue": _money_list(sums)})

    risk_limit = today + timedelta(days=RISK_WINDOW_DAYS)
    renewal_dates = {v.id: d for v, kind, d in events if kind == "renewal"}
    at_risk = sorted(
        (
            (view, d)
            for view, kind, d in events
            if kind == "notice_deadline" and view.auto_renew and d <= risk_limit
        ),
        key=lambda item: item[1],
    )
    risk_sums: dict[str, Decimal] = defaultdict(Decimal)
    for view, _ in at_risk:
        if view.annual_value_amount is not None and view.annual_value_currency:
            risk_sums[view.annual_value_currency] += view.annual_value_amount
    value_at_risk = {
        "windowDays": RISK_WINDOW_DAYS,
        "count": len(at_risk),
        "amounts": _money_list(risk_sums),
        "items": [
            {
                "contractId": view.id,
                "title": view.title,
                "vendorName": view.vendor_name,
                "noticeDeadline": d,
                "renewalDate": renewal_dates.get(view.id),
                "annualValue": (
                    {
                        "amount": f"{view.annual_value_amount:.4f}",
                        "currency": view.annual_value_currency,
                    }
                    if view.annual_value_amount is not None and view.annual_value_currency
                    else None
                ),
            }
            for view, d in at_risk[:5]
        ],
    }
    upcoming = [
        {
            "contractId": view.id,
            "title": view.title,
            "vendorName": view.vendor_name,
            "eventType": kind,
            "eventDate": d,
            "daysLeft": (d - today).days,
        }
        for view, kind, d in sorted(events, key=lambda e: (e[2], e[1]))[:8]
    ]

    fiscal_year = None
    burn = None
    # Each section runs with the RLS context of its own permission, so a role granted in one
    # department does not widen another section (Owner in IT, Viewer in OPS sees IT burn only).
    if principal_has_permission(principal, "budget:read"):
        with permission_scope(conn, principal, "budget:read"):
            years = budget_service.fiscal_years(conn)
            current = allocations_service.current_fiscal_year(
                today, settings.fiscal_year_start_month
            )
            fiscal_year = current if current in years or not years else years[0]
            burn = allocations_service.burn_by_department(conn, fiscal_year)

    can_exceptions = principal_has_permission(principal, "exceptions:read")
    can_alerts = principal_has_permission(principal, "alerts:read")
    review_total = open_exceptions = open_alerts = None
    if principal_has_permission(principal, "review:read"):
        with permission_scope(conn, principal, "review:read"):
            review_total = contracts_service.review_total(conn)
    if can_exceptions:
        with permission_scope(conn, principal, "exceptions:read"):
            open_exceptions = allocations_service.status_counts(conn).get("open", 0)
    if can_alerts:
        with permission_scope(conn, principal, "alerts:read"):
            open_alerts = alerts_service.open_alert_count(conn)
    work: dict[str, int | None] = {
        "reviewQueue": review_total,
        "openExceptions": open_exceptions,
        "openAlerts": open_alerts,
        "vendorProposals": vendors_service.pending_proposal_count(conn),
    }
    return Dashboard(
        as_of=today,
        fiscal_year=fiscal_year,
        contract_count=len(heads),
        contracts_in_review=sum(1 for h in heads if h.status == "in_review"),
        by_vendor=[
            {"vendorName": name, "count": e["count"], "annualValue": _money_list(e["values"])}
            for name, e in vendors
        ],
        renewals=renewals,
        value_at_risk=value_at_risk,
        upcoming=upcoming,
        budget_burn=burn,
        work=work,
    )


__all__ = ["Dashboard", "build"]
