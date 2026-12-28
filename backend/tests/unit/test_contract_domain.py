"""Contracts domain: quote verification, computed confidence, second reading, precedence and
renewal dates."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerlens.ai.extraction import BBox, ExtractedDocument, PageText, Word
from ledgerlens.modules.contracts.domain.fields import (
    FIELDS_BY_NAME,
    FieldValueError,
    auto_renew_in,
    dates_in,
    integers_in,
    money_in,
    parse_model_value,
    second_reading_agrees,
    validate_json_value,
)
from ledgerlens.modules.contracts.domain.precedence import (
    VersionValues,
    effective_values,
    family_key,
)
from ledgerlens.modules.contracts.domain.renewal import next_renewal, notice_deadline, term_status
from ledgerlens.modules.contracts.domain.verification import (
    REVIEW_THRESHOLD,
    Located,
    verify_extraction,
)
from ledgerlens.modules.contracts.service import locator_for

PAGE_1 = (
    "CLOUD CRM SUBSCRIPTION AGREEMENT Agreement Reference: BW-MSA-2024-001 This Agreement"
    " takes effect on 1 March 2024. The initial term is thirty-six (36) months from the"
    " Effective Date and ends on 28 February 2027. The annual fee is EUR 48,000.00, invoiced"
    " annually. This Agreement renews automatically for successive periods of twelve (12)"
    " months unless either party gives notice at least ninety (90) days before the end."
)


def _document(text: str = PAGE_1) -> ExtractedDocument:
    words = []
    x = 0.0
    for token in text.split():
        words.append(Word(token, BBox(x, 100, x + 10, 110)))
        x += 12
    page = PageText(1, 595, 842, text, tuple(words), True)
    return ExtractedDocument((page,))


def _raw(**fields: dict[str, Any]) -> dict[str, Any]:
    return {
        "fields": [
            {"name": name, "currency": None, "page": 1, **values} for name, values in fields.items()
        ],
        "clauses": [],
    }


def test_verified_value_gets_full_confidence_and_provenance() -> None:
    result = verify_extraction(
        _raw(
            effective_date={"value": "2024-03-01", "quote": "takes effect on 1 March 2024"},
            end_date={"value": "2027-02-28", "quote": "ends on 28 February 2027"},
            initial_term_months={
                "value": "36",
                "quote": "The initial term is thirty-six (36) months",
            },
        ),
        locator_for(_document()),
    )
    start = result.field("effective_date")
    assert start.status == "verified"
    assert start.value == "2024-03-01"
    assert start.confidence == Decimal("1.0000")
    assert start.page == 1
    assert start.bbox is not None
    assert start.bbox["pageWidth"] == 595
    assert start.factors == {
        "quoteFound": True,
        "quoteMatch": "exact",
        "valueParses": True,
        "rulesPass": True,
        "secondReadingAgrees": True,
    }


def test_unverifiable_quote_makes_the_value_null_and_sends_it_to_review() -> None:
    result = verify_extraction(
        _raw(governing_law={"value": "Germany", "quote": "governed by German law"}),
        locator_for(_document()),
    )
    law = result.field("governing_law")
    assert law.value is None
    assert law.quote is None
    assert law.page is None
    assert law.status == "needs_review"
    assert law.reasons == ("quote_not_found",)
    assert law.proposed_value == "Germany"
    assert law.proposed_quote == "governed by German law"
    assert law.confidence == 0


def test_value_without_quote_is_never_accepted() -> None:
    result = verify_extraction(
        _raw(vendor_name={"value": "Brightwave", "quote": None}), locator_for(_document())
    )
    assert result.field("vendor_name").value is None
    assert result.field("vendor_name").reasons == ("quote_missing",)


def test_key_term_whose_second_reading_disagrees_goes_to_review() -> None:
    result = verify_extraction(
        _raw(end_date={"value": "2027-02-27", "quote": "ends on 28 February 2027"}),
        locator_for(_document()),
    )
    end = result.field("end_date")
    assert end.value == "2027-02-27"
    assert end.status == "needs_review"
    assert "second_reading_disagrees" in end.reasons
    assert end.confidence == Decimal("0.8000")


def test_unparseable_value_is_null_with_reason() -> None:
    result = verify_extraction(
        _raw(notice_period_days={"value": "90 days", "quote": "at least ninety (90) days"}),
        locator_for(_document()),
    )
    notice = result.field("notice_period_days")
    assert notice.value is None
    assert notice.reasons == ("value_unparseable",)


def test_business_rule_failure_lowers_confidence() -> None:
    result = verify_extraction(
        _raw(
            effective_date={"value": "2024-03-01", "quote": "takes effect on 1 March 2024"},
            end_date={"value": "2027-02-28", "quote": "ends on 28 February 2027"},
            initial_term_months={
                "value": "12",
                "quote": "renews automatically for successive periods of twelve (12)",
            },
        ),
        locator_for(_document()),
    )
    end = result.field("end_date")
    assert "rule:term_matches_dates" in end.reasons
    assert end.confidence == Decimal("0.8500")
    assert end.status == "needs_review"


def test_missing_required_field_of_an_agreement_goes_to_review_but_not_for_amendments() -> None:
    agreement = verify_extraction(
        _raw(document_kind={"value": "agreement", "quote": "SUBSCRIPTION AGREEMENT"}),
        locator_for(_document()),
    )
    assert agreement.field("vendor_name").status == "needs_review"
    assert agreement.field("vendor_name").reasons == ("missing_required",)
    assert agreement.field("governing_law").status == "not_found"
    amendment = verify_extraction(_raw(), locator_for(_document()), document_kind_hint="amendment")
    assert amendment.field("vendor_name").status == "not_found"


def test_dehyphenated_match_scores_lower_than_exact() -> None:
    text = "The annual fee is EUR 48,000.00 and is payable by the Cus- tomer in advance."
    result = verify_extraction(
        _raw(customer_name={"value": "Customer", "quote": "payable by the Customer"}),
        locator_for(_document(text)),
    )
    customer = result.field("customer_name")
    assert customer.factors["quoteMatch"] == "dehyphenated"
    assert customer.confidence == Decimal("0.9500")
    assert customer.confidence >= REVIEW_THRESHOLD


def test_clauses_are_kept_only_with_verified_sources() -> None:
    data = {
        "fields": [],
        "clauses": [
            {
                "clause_type": "renewal",
                "title": "Renewal",
                "summary": "Renews yearly.",
                "page": 1,
                "quote": "This Agreement renews automatically",
            },
            {
                "clause_type": "made_up",
                "title": "Ghost",
                "summary": "Not there.",
                "page": 1,
                "quote": "The supplier owns the moon",
            },
        ],
    }
    clauses = verify_extraction(data, locator_for(_document())).clauses
    assert clauses[0].verified
    assert clauses[0].page == 1
    assert not clauses[1].verified
    assert clauses[1].quote is None
    assert clauses[1].clause_type == "other"


def test_locator_is_called_with_the_page_hint() -> None:
    calls: list[tuple[str, int | None]] = []

    def locate(quote: str, page: int | None) -> Located | None:
        calls.append((quote, page))
        return None

    verify_extraction(_raw(title={"value": "X", "quote": "CLOUD CRM", "page": 3}), locate)
    assert calls == [("CLOUD CRM", 3)]


# --------------------------------------------------------------------------- parsing


@pytest.mark.parametrize(
    ("name", "raw", "currency", "expected"),
    [
        ("effective_date", "2024-03-01", None, "2024-03-01"),
        ("initial_term_months", "36", None, 36),
        ("auto_renew", "true", None, True),
        ("auto_renew", "false", None, False),
        ("annual_value", "48000.00", "eur", {"amount": "48000.0000", "currency": "EUR"}),
        ("contract_type", "SaaS", None, "saas"),
    ],
)
def test_parse_model_values(name: str, raw: str, currency: str | None, expected: Any) -> None:
    assert parse_model_value(FIELDS_BY_NAME[name], raw, currency) == expected


@pytest.mark.parametrize(
    ("name", "raw", "currency"),
    [
        ("effective_date", "1 March 2024", None),
        ("effective_date", "2024-02-30", None),
        ("initial_term_months", "0", None),
        ("annual_value", "48000", None),
        ("contract_type", "rental", None),
        ("auto_renew", "maybe", None),
    ],
)
def test_parse_rejects_bad_values(name: str, raw: str, currency: str | None) -> None:
    with pytest.raises(FieldValueError):
        parse_model_value(FIELDS_BY_NAME[name], raw, currency)


def test_validate_json_value_for_manual_edits() -> None:
    money = FIELDS_BY_NAME["annual_value"]
    assert validate_json_value(money, {"amount": "1.5", "currency": "usd"}) == {
        "amount": "1.5000",
        "currency": "USD",
    }
    with pytest.raises(FieldValueError):
        validate_json_value(FIELDS_BY_NAME["initial_term_months"], True)
    with pytest.raises(FieldValueError):
        validate_json_value(FIELDS_BY_NAME["auto_renew"], "yes")
    assert validate_json_value(FIELDS_BY_NAME["title"], None) is None


def test_second_reading_extractors() -> None:
    assert dates_in("from 1st March, 2024 to March 31 2025 or 2026-01-02 or 05/06/2027") == {
        "2024-03-01",
        "2025-03-31",
        "2026-01-02",
        "2027-06-05",
    }
    assert {36, 90} <= integers_in("thirty-six (36) months and ninety days")
    assert 120 in integers_in("one hundred and twenty months")
    assert money_in("fee of EUR 48,000.00 or £1,200") == {
        ("EUR", "48000.0000"),
        ("GBP", "1200.0000"),
    }
    assert auto_renew_in("renews automatically for twelve months") is True
    assert auto_renew_in("This Agreement does not renew automatically") is False
    assert auto_renew_in("payment terms") is None
    assert second_reading_agrees(FIELDS_BY_NAME["contract_type"], "lease", "OFFICE LEASE")
    assert not second_reading_agrees(FIELDS_BY_NAME["contract_type"], "saas", "OFFICE LEASE")
    assert second_reading_agrees(
        FIELDS_BY_NAME["vendor_name"],
        "Brightwave Software Ltd",
        'Brightwave Software Ltd (the "S")',
    )


@given(st.dates(min_value=date(1990, 1, 1), max_value=date(2100, 12, 31)))
def test_iso_dates_read_back_from_long_form(day: date) -> None:
    months = "January February March April May June July August September October November December"
    text = f"takes effect on {day.day} {months.split()[day.month - 1]} {day.year}"
    assert second_reading_agrees(FIELDS_BY_NAME["effective_date"], day.isoformat(), text)


# --------------------------------------------------------------------------- precedence


def test_effective_values_latest_version_wins_and_identity_comes_from_the_base() -> None:
    base, amendment, renewal = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    versions = [
        VersionValues(
            base,
            1,
            {
                "title": "MSA",
                "annual_value": 1,
                "end_date": "2025-01-31",
                "effective_date": "2022-02-01",
                "document_kind": "agreement",
            },
        ),
        VersionValues(
            amendment,
            2,
            {
                "title": "Amendment 1",
                "annual_value": 2,
                "end_date": None,
                "effective_date": "2023-01-01",
                "document_kind": "amendment",
            },
        ),
        VersionValues(
            renewal,
            3,
            {
                "title": "Renewal",
                "annual_value": None,
                "end_date": "2027-01-31",
                "effective_date": "2025-02-01",
                "document_kind": "renewal",
            },
        ),
    ]
    effective = effective_values(versions)
    assert effective["title"].value == "MSA"
    assert effective["title"].contract_id == base
    assert effective["effective_date"].value == "2022-02-01"
    assert effective["annual_value"].value == 2
    assert effective["annual_value"].version_no == 2
    assert effective["end_date"].value == "2027-01-31"
    assert effective["document_kind"].value == "renewal"
    assert effective_values(versions[:1])["end_date"].value == "2025-01-31"
    assert effective_values([]) == {}


def test_family_key_prefers_the_parent_reference() -> None:
    assert family_key("BW-1-A1", " bw-1 ", "doc") == "BW-1"
    assert family_key("BW 1", None, "doc") == "BW1"
    assert family_key(None, None, "abc") == "DOC:abc"


# --------------------------------------------------------------------------- renewal


def test_next_renewal_rolls_auto_renewing_terms_forward() -> None:
    today = date(2026, 12, 28)
    assert next_renewal(date(2026, 8, 31), True, 12, today) == date(2027, 8, 31)
    assert next_renewal(date(2024, 2, 29), True, 12, today) == date(2027, 2, 28)
    assert next_renewal(date(2026, 8, 31), False, 12, today) == date(2026, 8, 31)
    assert next_renewal(None, True, 12, today) is None
    assert next_renewal(date(2027, 1, 31), True, None, today) == date(2027, 1, 31)


@given(
    st.dates(min_value=date(2000, 1, 1), max_value=date(2040, 12, 31)),
    st.integers(min_value=1, max_value=36),
    st.dates(min_value=date(2000, 1, 1), max_value=date(2040, 12, 31)),
)
def test_next_renewal_is_never_before_today_for_auto_renewals(
    end: date, months: int, today: date
) -> None:
    renewal = next_renewal(end, True, months, today)
    assert renewal is not None
    assert renewal >= min(today, end)
    assert renewal >= today or renewal == end


def test_term_status_and_notice_deadline() -> None:
    today = date(2026, 12, 28)
    assert term_status(None, today) == "unknown"
    assert term_status(today - timedelta(days=1), today) == "expired"
    assert term_status(today + timedelta(days=90), today) == "expiring"
    assert term_status(today + timedelta(days=91), today) == "active"
    assert notice_deadline(date(2027, 2, 14), 30) == date(2027, 1, 15)
    assert notice_deadline(None, 30) is None
