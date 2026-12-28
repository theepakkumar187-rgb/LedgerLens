from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from ledgerlens.modules.alerts.domain import (
    ContractEvent,
    ContractTerms,
    Rule,
    alert_key,
    contract_events,
    due_alert,
    due_alerts,
    is_evergreen,
    needs_date,
    next_renewal,
    notice_deadline,
    previous_business_day,
    rule_matches,
    suggested_end_date,
    validate_rule,
)

HOLIDAYS = frozenset({date(2026, 12, 25), date(2026, 12, 28), date(2027, 1, 1)})
dates = st.dates(min_value=date(2000, 1, 1), max_value=date(2060, 12, 31))


def terms(**overrides: object) -> ContractTerms:
    values: dict[str, object] = {
        "contract_id": "c1",
        "department_id": "d1",
        "title": "Agreement",
        "vendor_name": "Vendor",
        "contract_type": "saas",
        "effective_date": date(2024, 3, 1),
        "end_date": date(2027, 2, 28),
        "auto_renew": True,
        "renewal_term_months": 12,
        "notice_period_days": 90,
        "initial_term_months": 36,
        "annual_value": Decimal("48000"),
        "currency": "EUR",
    }
    values.update(overrides)
    return ContractTerms(**values)  # type: ignore[arg-type]


def rule(**overrides: object) -> Rule:
    values: dict[str, object] = {
        "id": "r1",
        "event_types": ("renewal", "notice_deadline"),
        "contract_types": (),
        "department_id": None,
        "min_value": None,
        "max_value": None,
        "value_currency": None,
        "days_before": (90, 60, 30),
    }
    values.update(overrides)
    return Rule(**values)  # type: ignore[arg-type]


@given(end=dates, today=dates, months=st.integers(min_value=1, max_value=36))
def test_auto_renewing_terms_roll_forward_past_today(end: date, today: date, months: int) -> None:
    renewal = next_renewal(end, True, months, today)
    assert renewal is not None
    assert renewal >= min(today, renewal)
    if end < today:
        assert renewal >= today
    else:
        assert renewal == end


@given(end=dates, today=dates)
def test_fixed_terms_never_move(end: date, today: date) -> None:
    assert next_renewal(end, False, 12, today) == end
    assert next_renewal(end, True, None, today) == end
    assert next_renewal(None, True, 12, today) is None


@given(renewal=dates, days=st.integers(min_value=0, max_value=400))
def test_notice_deadline_is_a_business_day_on_or_before_the_raw_date(
    renewal: date, days: int
) -> None:
    deadline = notice_deadline(renewal, days, HOLIDAYS)
    assert deadline is not None
    raw = renewal - timedelta(days=days)
    assert deadline <= raw
    assert raw - deadline <= timedelta(days=6)
    assert deadline.weekday() < 5
    assert deadline not in HOLIDAYS


def test_notice_deadline_skips_weekends_and_holidays() -> None:
    # 28 Dec 2026 is a bank holiday (Monday); 26/27 are the weekend; 25 is Christmas Day.
    assert previous_business_day(date(2026, 12, 28), HOLIDAYS) == date(2026, 12, 24)
    assert notice_deadline(date(2027, 1, 31), 34, HOLIDAYS) == date(2026, 12, 24)
    assert notice_deadline(None, 30, HOLIDAYS) is None
    assert notice_deadline(date(2027, 1, 31), None, HOLIDAYS) is None


def test_due_alert_uses_the_smallest_reached_threshold() -> None:
    event = ContractEvent("renewal", date(2027, 2, 28))
    r = rule(days_before=(90, 60, 30))
    assert due_alert(r, terms(), event, date(2026, 11, 29)) is None  # 91 days before
    first = due_alert(r, terms(), event, date(2026, 11, 30))
    assert first is not None
    assert first.days_before == 90
    late = due_alert(r, terms(), event, date(2027, 2, 10))
    assert late is not None
    assert late.days_before == 30
    assert late.fire_on == date(2027, 1, 29)
    assert due_alert(r, terms(), event, date(2027, 3, 1)) is None  # the event has passed


@given(run=dates)
def test_alert_keys_are_stable_for_the_same_day(run: date) -> None:
    a = due_alerts([rule()], [terms()], run, HOLIDAYS)
    b = due_alerts([rule()], [terms()], run, HOLIDAYS)
    assert [x.key for x in a] == [x.key for x in b]
    assert len({x.key for x in a}) == len(a)


def test_contract_events_include_the_adjusted_notice_deadline() -> None:
    events = contract_events(terms(), date(2026, 12, 1), HOLIDAYS)
    assert [e.event_type for e in events] == ["renewal", "notice_deadline"]
    assert events[0].event_date == date(2027, 2, 28)
    assert events[1].event_date == date(2026, 11, 30)  # 30 Nov 2026 is a Monday
    assert alert_key("r", "c", events[0], 30) == "r:c:renewal:2027-02-28:30"


def test_rule_filters_by_type_department_and_value_band() -> None:
    assert rule_matches(rule(), terms())
    assert not rule_matches(rule(contract_types=("lease",)), terms())
    assert not rule_matches(rule(department_id="other"), terms())
    band = rule(min_value=Decimal("40000"), max_value=Decimal("50000"), value_currency="EUR")
    assert rule_matches(band, terms())
    assert not rule_matches(band, terms(currency="GBP"))
    assert not rule_matches(band, terms(annual_value=Decimal("60000")))
    assert not rule_matches(band, terms(annual_value=None))


def test_queues() -> None:
    assert is_evergreen(terms(end_date=None, auto_renew=True))
    assert needs_date(terms(end_date=None, auto_renew=False))
    assert not needs_date(terms())
    assert suggested_end_date(terms(end_date=None)) == date(2027, 2, 28)
    assert suggested_end_date(terms(effective_date=None)) is None


def test_rule_validation() -> None:
    ok = validate_rule(
        event_types=["renewal"],
        contract_types=[],
        days_before=[30],
        channels=["email"],
        recipients=[],
        notify_owners=True,
        min_value=None,
        max_value=None,
        value_currency=None,
    )
    assert ok == []
    errors = validate_rule(
        event_types=["birthday"],
        contract_types=["spaceship"],
        days_before=[30, 30, -1],
        channels=["fax"],
        recipients=[],
        notify_owners=False,
        min_value=Decimal(10),
        max_value=Decimal(5),
        value_currency=None,
    )
    pointers = {e["pointer"] for e in errors}
    assert pointers == {
        "/eventTypes",
        "/contractTypes",
        "/daysBefore",
        "/channels",
        "/recipients",
        "/valueCurrency",
        "/maxValue",
    }
