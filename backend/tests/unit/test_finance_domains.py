"""Budget import rules, invoice checks and vendor name matching."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from ledgerlens.modules.budget.domain import (
    ImportOptions,
    SheetData,
    build_preview,
    detect_header_row,
    diff_lines,
    parse_amount,
    parse_currency,
    parse_fiscal_year,
    suggest_mapping,
)
from ledgerlens.modules.invoices.domain import (
    amount_in_quote,
    fiscal_year,
    from_model,
    run_checks,
)
from ledgerlens.modules.vendors.domain import (
    PROPOSE_THRESHOLD,
    normalize_name,
    parse_vendor_rows,
    similarity,
)

HEADERS = [
    "Department",
    "Cost Centre",
    "Project Code",
    "Vendor",
    "Description",
    "Fiscal Year",
    "Budget",
    "Currency",
]
DEPARTMENTS = {"IT": "dep-it", "OPS": "dep-ops", "OPERATIONS": "dep-ops"}


def sheet(rows: list[list[object]], **kwargs: object) -> SheetData:
    return SheetData("Budget", [["Title"], [], HEADERS, *rows], **kwargs)  # type: ignore[arg-type]


def preview(data: SheetData, **options: object):  # type: ignore[no-untyped-def]
    return build_preview(
        data,
        header_row=3,
        mapping=suggest_mapping(HEADERS),
        options=ImportOptions(**options),  # type: ignore[arg-type]
        departments=DEPARTMENTS,
    )


# --------------------------------------------------------------------------- budget


def test_header_row_and_mapping_are_detected() -> None:
    rows = sheet([]).rows
    assert detect_header_row(rows) == 3
    mapping = suggest_mapping(HEADERS)
    assert mapping["amount"] == "Budget"
    assert mapping["cost_centre"] == "Cost Centre"
    assert suggest_mapping(["Dept", "CC", "WBS", "Amount", "CCY", "FY"])["project_code"] == "WBS"


def test_values_are_parsed_without_floats_leaking() -> None:
    assert parse_amount(60000.1) == Decimal("60000.1000")
    assert parse_amount("EUR 1,234.50") == Decimal("1234.5000")
    assert parse_amount("(10.00)") == Decimal("-10.0000")
    assert parse_amount("n/a") is None
    assert parse_currency("€") == "EUR"
    assert parse_currency(None, "£ 1,000") == "GBP"
    assert [parse_fiscal_year(v) for v in ("FY2027", "2027", "FY27", "2026/27", 2027)] == [
        "FY2027"
    ] * 5
    assert parse_fiscal_year("next year") is None


@given(st.decimals(min_value=0, max_value=10**12, places=2))
def test_amount_round_trips_through_text(value: Decimal) -> None:
    assert parse_amount(f"{value:,.2f}") == value.quantize(Decimal("0.0001"))


def test_preview_flags_duplicates_hidden_rows_merged_cells_and_bad_values() -> None:
    rows: list[list[object]] = [
        ["IT", "CC-1", "PRJ-1", None, "Licences", "FY2027", 1000.0, "EUR"],
        ["IT", "CC-1", "PRJ-1", None, "Again", "FY2027", 5.0, "EUR"],
        ["Operations", "CC-2", "PRJ-2", None, "Rent", "FY2027", "2,000", "GBP"],
        ["XX", "CC-3", "PRJ-3", None, "Unknown", "FY2027", 1.0, "EUR"],
        ["IT", "CC-4", "PRJ-4", None, "Negative", "FY2027", -1.0, "EUR"],
        ["IT", "CC-5", "PRJ-5", None, "Hidden", "FY2027", 1.0, "EUR"],
        ["IT", "CC-6", None, None, None, "FY2027", 7.0, "EUR"],
        ["IT", "CC-7", "PRJ-7", None, "Merged", "FY2027", 9.0, "EUR"],
        ["IT", "CC-8", "PRJ-8", None, None, "FY2027", 9.0, "EUR"],
    ]
    result = preview(sheet(rows, hidden_rows=frozenset({9}), merged_ranges=((11, 5, 12, 5),)))
    by_row = {r.row_number: r for r in result.rows}
    assert by_row[4].status == "valid"
    assert by_row[5].status == "error"
    assert "Duplicate of row 4" in by_row[5].messages[0]
    assert by_row[6].department_id == "dep-ops"
    assert by_row[6].amount == Decimal("2000.0000")
    assert by_row[7].messages == ["Unknown department XX."]
    assert by_row[8].messages == ["Amount is negative."]
    assert by_row[9].status == "skipped"
    assert "Project code is empty." in by_row[10].messages
    assert by_row[11].status == "warning"
    assert by_row[12].description == "Merged"  # filled down from the merged range
    codes = {i["code"] for i in result.issues}
    assert codes == {"rows.hidden_skipped", "cells.merged", "rows.duplicate", "rows.invalid"}
    counts = result.counts()
    assert counts == {"total": 9, "valid": 2, "warning": 2, "error": 4, "skipped": 1}
    totals = {(t["departmentCode"], t["amount"]["currency"]): t for t in result.totals()}
    assert totals[("IT", "EUR")]["amount"]["amount"] == "1018.0000"


def test_hidden_rows_can_be_included_and_defaults_fill_missing_columns() -> None:
    rows: list[list[object]] = [["IT", "CC-1", "PRJ-1", None, "X", None, 5.0, None]]
    data = sheet(rows, hidden_rows=frozenset({4}))
    included = preview(
        data, include_hidden_rows=True, default_fiscal_year="2027", default_currency="EUR"
    )
    [row] = included.rows
    assert row.status == "warning"
    assert (row.fiscal_year, row.currency) == ("FY2027", "EUR")


def test_missing_required_columns_are_reported() -> None:
    result = build_preview(
        sheet([]),
        header_row=3,
        mapping={"department": "Department"},
        options=ImportOptions(),
        departments=DEPARTMENTS,
    )
    [issue] = result.issues
    assert issue["code"] == "mapping.missing_columns"
    assert set(issue["fields"]) == {
        "cost_centre",
        "project_code",
        "amount",
        "fiscal_year",
        "currency",
    }


def test_version_diff() -> None:
    class Line:
        def __init__(self, key: str, amount: str) -> None:
            self.line_key, self.amount = key, Decimal(amount)

    diff = diff_lines(
        [Line("a", "1"), Line("b", "2"), Line("c", "3")],
        [Line("a", "1"), Line("b", "5"), Line("d", "4")],
    )
    assert diff.added == ["d"]
    assert diff.removed == ["c"]
    assert diff.changed == [("b", Decimal("2"), Decimal("5"))]
    assert diff.unchanged == 1


# --------------------------------------------------------------------------- invoices


def _invoice(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "document_kind": "invoice",
        "vendor_name": "Atlas Data Systems Ltd",
        "invoice_number": "INV-1",
        "invoice_date": "2026-04-15",
        "due_date": "2026-05-15",
        "currency": "GBP",
        "project_code": "PRJ-DC-02",
        "contract_reference": None,
        "purchase_order": None,
        "lines": [
            {
                "description": "Maintenance",
                "quantity": "1",
                "unit_price": "5400.00",
                "amount": "5400.00",
            },
            {
                "description": "Call-out",
                "quantity": "2",
                "unit_price": "450.00",
                "amount": "900.00",
            },
        ],
        "subtotal": "6300.00",
        "discount": None,
        "tax": "1260.00",
        "total": "7560.00",
        "evidence": [],
    }
    data.update(overrides)
    return data


def test_invoice_checks_pass_for_consistent_numbers() -> None:
    checks = {c.name: c.ok for c in run_checks(from_model(_invoice()))}
    assert checks == {
        "required_fields": True,
        "line_math": True,
        "lines_total": True,
        "total": True,
    }


def test_invoice_checks_catch_line_and_total_errors() -> None:
    broken = _invoice()
    broken["lines"][1]["amount"] = "450.00"  # type: ignore[index]
    checks = {c.name: c for c in run_checks(from_model(broken))}
    assert not checks["line_math"].ok
    assert not checks["lines_total"].ok
    missing = {c.name: c for c in run_checks(from_model(_invoice(invoice_number=None, total=None)))}
    assert not missing["required_fields"].ok
    assert "invoice number" in missing["required_fields"].detail


def test_net_amount_discount_and_credit_notes() -> None:
    data = from_model(_invoice(discount="300.00", total="7260.00"))
    assert data.net_amount == Decimal("6000.0000")
    assert {c.name: c.ok for c in run_checks(data)}["total"]
    credit = from_model(_invoice(document_kind="credit_note"))
    assert credit.sign == -1
    assert from_model(_invoice(document_kind="weird")).document_kind == "invoice"


@given(st.dates(min_value=date(2000, 1, 1), max_value=date(2100, 12, 31)))
def test_fiscal_year_is_named_by_the_year_it_ends(day: date) -> None:
    fy = fiscal_year(day, 4)
    assert fy == (f"FY{day.year + 1}" if day.month >= 4 else f"FY{day.year}")
    assert fiscal_year(day, 1) == f"FY{day.year}"
    assert fiscal_year(None, 4) is None


def test_second_reading_of_the_total() -> None:
    assert amount_in_quote(Decimal("16243.50"), "Total EUR 16,243.50")
    assert not amount_in_quote(Decimal("16243.50"), "Subtotal 13,650.00")
    assert not amount_in_quote(None, "x")


# --------------------------------------------------------------------------- vendors


def test_vendor_names_are_normalised() -> None:
    assert normalize_name("BrightWave Software Limited") == normalize_name(
        "Brightwave Software Ltd."
    )
    assert normalize_name("CoreLink Networks") == normalize_name("Corelink Networks Inc.")
    assert normalize_name("Ltd") == "ltd"  # a name made only of legal words is kept
    assert normalize_name(None) == ""


def test_fuzzy_matches_are_proposed_not_merged() -> None:
    assert (
        similarity(normalize_name("Atlas Data Sys. Ltd"), normalize_name("Atlas Data Systems Ltd"))
        >= PROPOSE_THRESHOLD
    )
    assert similarity(normalize_name("Harbourside"), normalize_name("Quantix Analytics")) < 50


def test_vendor_master_rows() -> None:
    parsed = parse_vendor_rows(
        [
            [None],
            ["Vendor Name", "Aliases", "Country", "VAT Number"],
            ["Brightwave Software Ltd", "Brightwave; BW", "gb", "GB1"],
            ["Brightwave Software Limited", "", "", ""],
            ["", "orphan alias", "", ""],
        ]
    )
    assert [r.name for r in parsed.rows] == ["Brightwave Software Ltd"]
    assert parsed.rows[0].aliases == ("Brightwave", "BW")
    assert parsed.rows[0].country == "GB"
    assert [e["row"] for e in parsed.errors] == [4, 5]
    assert parse_vendor_rows([["Something"], ["x"]]).errors[0]["detail"].startswith("No vendor")
