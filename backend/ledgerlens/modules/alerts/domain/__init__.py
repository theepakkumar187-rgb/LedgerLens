"""Renewal and notice-deadline alerts: pure date logic and rule matching.

- `next_renewal`: the end of the current term on a given day; auto-renewing contracts roll
  forward by their renewal term from the original end date (no month-end drift).
- `notice_deadline`: the last day to give notice, `notice_days` before the renewal, moved back
  to the previous business day when it falls on a weekend or holiday (giving notice late is the
  expensive mistake, so the adjustment is always earlier).
- `due_alert`: for one rule and one contract event, the alert that should exist on `run_date`:
  the smallest "days before" threshold already reached, so a contract that appears late gets one
  alert, not every threshold at once. Alert keys are stable, so a run that repeats or catches up
  a missed day never creates duplicates.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from dateutil.relativedelta import relativedelta

EventType = Literal["renewal", "notice_deadline"]
EVENT_TYPES: tuple[EventType, ...] = ("renewal", "notice_deadline")
CHANNELS = ("email", "teams")
CONTRACT_TYPES = ("saas", "services", "licence", "maintenance", "lease", "other")
MAX_ROLLS = 600
MAX_DAYS_BEFORE = 730


def next_renewal(
    end_date: date | None, auto_renew: bool | None, renewal_term_months: int | None, today: date
) -> date | None:
    if end_date is None:
        return None
    if not auto_renew or not renewal_term_months or renewal_term_months <= 0:
        return end_date
    current = end_date
    rolls = 0
    while current < today and rolls < MAX_ROLLS:
        rolls += 1
        current = end_date + relativedelta(months=renewal_term_months * rolls)
    return current


def is_business_day(day: date, holidays: frozenset[date]) -> bool:
    return day.weekday() < 5 and day not in holidays


def previous_business_day(day: date, holidays: frozenset[date]) -> date:
    current = day
    for _ in range(30):
        if is_business_day(current, holidays):
            return current
        current -= timedelta(days=1)
    return current


def notice_deadline(
    renewal: date | None, notice_days: int | None, holidays: frozenset[date]
) -> date | None:
    if renewal is None or notice_days is None or notice_days < 0:
        return None
    return previous_business_day(renewal - timedelta(days=notice_days), holidays)


@dataclass(frozen=True)
class ContractTerms:
    contract_id: Any
    department_id: Any
    title: str | None
    vendor_name: str | None
    contract_type: str | None
    effective_date: date | None
    end_date: date | None
    auto_renew: bool | None
    renewal_term_months: int | None
    notice_period_days: int | None
    initial_term_months: int | None
    annual_value: Decimal | None
    currency: str | None


@dataclass(frozen=True)
class ContractEvent:
    event_type: EventType
    event_date: date


def contract_events(
    terms: ContractTerms, today: date, holidays: frozenset[date]
) -> list[ContractEvent]:
    renewal = next_renewal(terms.end_date, terms.auto_renew, terms.renewal_term_months, today)
    if renewal is None:
        return []
    events = [ContractEvent("renewal", renewal)]
    deadline = notice_deadline(renewal, terms.notice_period_days, holidays)
    if deadline is not None:
        events.append(ContractEvent("notice_deadline", deadline))
    return events


@dataclass(frozen=True)
class Rule:
    id: Any
    event_types: tuple[str, ...]
    contract_types: tuple[str, ...]
    department_id: Any | None
    min_value: Decimal | None
    max_value: Decimal | None
    value_currency: str | None
    days_before: tuple[int, ...]


def rule_matches(rule: Rule, terms: ContractTerms) -> bool:
    if rule.contract_types and (terms.contract_type or "other") not in rule.contract_types:
        return False
    if rule.department_id is not None and rule.department_id != terms.department_id:
        return False
    if rule.min_value is not None or rule.max_value is not None:
        if terms.annual_value is None or terms.currency != rule.value_currency:
            return False
        if rule.min_value is not None and terms.annual_value < rule.min_value:
            return False
        if rule.max_value is not None and terms.annual_value > rule.max_value:
            return False
    return True


@dataclass(frozen=True)
class DueAlert:
    key: str
    rule_id: Any
    contract_id: Any
    event_type: EventType
    event_date: date
    days_before: int
    fire_on: date


def alert_key(rule_id: Any, contract_id: Any, event: ContractEvent, days_before: int) -> str:
    return (
        f"{rule_id}:{contract_id}:{event.event_type}:{event.event_date.isoformat()}:{days_before}"
    )


def due_alert(
    rule: Rule, terms: ContractTerms, event: ContractEvent, run_date: date
) -> DueAlert | None:
    if event.event_type not in rule.event_types or event.event_date < run_date:
        return None
    reached = [d for d in rule.days_before if event.event_date - timedelta(days=d) <= run_date]
    if not reached:
        return None
    days = min(reached)
    return DueAlert(
        key=alert_key(rule.id, terms.contract_id, event, days),
        rule_id=rule.id,
        contract_id=terms.contract_id,
        event_type=event.event_type,
        event_date=event.event_date,
        days_before=days,
        fire_on=event.event_date - timedelta(days=days),
    )


def due_alerts(
    rules: Sequence[Rule],
    contracts: Iterable[ContractTerms],
    run_date: date,
    holidays: frozenset[date],
) -> list[DueAlert]:
    result: list[DueAlert] = []
    for terms in contracts:
        events = contract_events(terms, run_date, holidays)
        for rule in rules:
            if not rule_matches(rule, terms):
                continue
            for event in events:
                alert = due_alert(rule, terms, event, run_date)
                if alert is not None:
                    result.append(alert)
    return result


# --------------------------------------------------------------------------- queues


def is_evergreen(terms: ContractTerms) -> bool:
    """Rolls on with no end date (renews until someone gives notice)."""
    return terms.end_date is None and bool(terms.auto_renew)


def needs_date(terms: ContractTerms) -> bool:
    return terms.end_date is None and not is_evergreen(terms)


def suggested_end_date(terms: ContractTerms) -> date | None:
    """An end date computed from a relative term ("36 months from the effective date")."""
    if terms.effective_date is None or not terms.initial_term_months:
        return None
    return (
        terms.effective_date + relativedelta(months=terms.initial_term_months) - timedelta(days=1)
    )


def validate_rule(
    *,
    event_types: Sequence[str],
    contract_types: Sequence[str],
    days_before: Sequence[int],
    channels: Sequence[str],
    recipients: Sequence[str],
    notify_owners: bool,
    min_value: Decimal | None,
    max_value: Decimal | None,
    value_currency: str | None,
) -> list[dict[str, str]]:
    """Field errors as JSON pointers (empty when valid)."""
    errors: list[dict[str, str]] = []
    if not event_types or set(event_types) - set(EVENT_TYPES):
        errors.append({"pointer": "/eventTypes", "detail": "Choose renewal and/or notice."})
    if set(contract_types) - set(CONTRACT_TYPES):
        errors.append({"pointer": "/contractTypes", "detail": "Unknown contract type."})
    if not days_before or any(d < 0 or d > MAX_DAYS_BEFORE for d in days_before):
        errors.append({"pointer": "/daysBefore", "detail": f"Use 0 to {MAX_DAYS_BEFORE} days."})
    if len(set(days_before)) != len(days_before):
        errors.append({"pointer": "/daysBefore", "detail": "Each value once."})
    if not channels or set(channels) - set(CHANNELS):
        errors.append({"pointer": "/channels", "detail": "Choose email and/or Teams."})
    if not recipients and not notify_owners:
        errors.append({"pointer": "/recipients", "detail": "Add a recipient or notify the owners."})
    if (min_value is not None or max_value is not None) and not value_currency:
        errors.append({"pointer": "/valueCurrency", "detail": "Set the currency of the band."})
    if min_value is not None and max_value is not None and min_value > max_value:
        errors.append({"pointer": "/maxValue", "detail": "Must be at least the minimum."})
    return errors
