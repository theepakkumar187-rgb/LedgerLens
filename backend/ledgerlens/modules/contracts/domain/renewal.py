"""Renewal dates and term status. Mirrors the `contract_next_renewal` SQL function used by list
filters, so both always agree."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from dateutil.relativedelta import relativedelta

TermStatus = Literal["active", "expiring", "expired", "unknown"]
EXPIRING_WITHIN_DAYS = 90
MAX_ROLLS = 600


def next_renewal(
    end_date: date | None, auto_renew: bool | None, renewal_term_months: int | None, today: date
) -> date | None:
    """The end of the current term: auto-renewing contracts roll forward past `today`."""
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


def term_status(renewal_date: date | None, today: date) -> TermStatus:
    if renewal_date is None:
        return "unknown"
    if renewal_date < today:
        return "expired"
    if renewal_date <= today + timedelta(days=EXPIRING_WITHIN_DAYS):
        return "expiring"
    return "active"


def notice_deadline(renewal_date: date | None, notice_days: int | None) -> date | None:
    if renewal_date is None or notice_days is None:
        return None
    return renewal_date - timedelta(days=notice_days)
