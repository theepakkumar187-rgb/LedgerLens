"""Invoice rules: value parsing, arithmetic checks, document kinds and fiscal years. Pure."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any

SCALE = Decimal("0.0001")
#: Rounding tolerance for arithmetic checks (printed amounts have two decimals).
TOLERANCE = Decimal("0.01")
ALLOCATABLE_KINDS = frozenset({"invoice", "credit_note"})
EXCLUDED_KINDS = frozenset({"quote", "proforma"})
KEY_EVIDENCE = ("invoice_number", "total")


def parse_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    text = re.sub(r"[\s,]", "", str(value)).strip()
    text = re.sub(r"^[A-Z]{3}|[A-Z]{3}$|[€£$]", "", text)
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    try:
        amount = Decimal(text.strip("()")).quantize(SCALE, rounding=ROUND_HALF_EVEN)
    except InvalidOperation:
        return None
    return -amount if negative else amount


def parse_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def parse_currency(value: Any) -> str | None:
    text = str(value or "").strip().upper()
    return text if re.fullmatch(r"[A-Z]{3}", text) else None


def clean(value: Any, max_length: int = 300) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text[:max_length] or None


def fiscal_year(day: date | None, start_month: int) -> str | None:
    """Fiscal years are named after the calendar year they end in."""
    if day is None:
        return None
    if start_month == 1:
        return f"FY{day.year}"
    return f"FY{day.year + 1}" if day.month >= start_month else f"FY{day.year}"


@dataclass(frozen=True)
class Line:
    line_no: int
    description: str
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None

    @property
    def check_ok(self) -> bool:
        if self.quantity is None or self.unit_price is None or self.amount is None:
            return self.amount is not None
        return abs(self.quantity * self.unit_price - self.amount) <= TOLERANCE


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    expected: Decimal | None = None
    actual: Decimal | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "expected": f"{self.expected:.4f}" if self.expected is not None else None,
            "actual": f"{self.actual:.4f}" if self.actual is not None else None,
        }


@dataclass(frozen=True)
class InvoiceData:
    document_kind: str
    vendor_name: str | None
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    currency: str | None
    project_code: str | None
    contract_reference: str | None
    purchase_order: str | None
    lines: tuple[Line, ...]
    subtotal: Decimal | None
    discount: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    evidence: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def lines_total(self) -> Decimal:
        return sum((ln.amount or Decimal(0) for ln in self.lines), Decimal(0))

    @property
    def net_amount(self) -> Decimal | None:
        """Amount allocated to budget: subtotal (or the sum of lines) less discount, without
        tax (budgets are kept net of recoverable tax)."""
        base = (
            self.subtotal
            if self.subtotal is not None
            else (self.lines_total if self.lines else None)
        )
        if base is None:
            return None
        return base - (self.discount or Decimal(0))

    @property
    def sign(self) -> int:
        return -1 if self.document_kind == "credit_note" else 1


def from_model(data: dict[str, Any]) -> InvoiceData:
    lines = tuple(
        Line(
            line_no=i,
            description=clean(item.get("description"), 500) or f"Line {i}",
            quantity=parse_decimal(item.get("quantity")),
            unit_price=parse_decimal(item.get("unit_price")),
            amount=parse_decimal(item.get("amount")),
        )
        for i, item in enumerate(data.get("lines") or [], start=1)
    )
    kind = data.get("document_kind") or "invoice"
    return InvoiceData(
        document_kind=kind if kind in ALLOCATABLE_KINDS | EXCLUDED_KINDS else "invoice",
        vendor_name=clean(data.get("vendor_name")),
        invoice_number=clean(data.get("invoice_number"), 100),
        invoice_date=parse_date(data.get("invoice_date")),
        due_date=parse_date(data.get("due_date")),
        currency=parse_currency(data.get("currency")),
        project_code=clean(data.get("project_code"), 50),
        contract_reference=clean(data.get("contract_reference"), 100),
        purchase_order=clean(data.get("purchase_order"), 100),
        lines=lines,
        subtotal=parse_decimal(data.get("subtotal")),
        discount=parse_decimal(data.get("discount")),
        tax=parse_decimal(data.get("tax")),
        total=parse_decimal(data.get("total")),
        evidence=tuple(data.get("evidence") or ()),
    )


def run_checks(invoice: InvoiceData) -> list[Check]:
    """Arithmetic and completeness checks: qty x price = amount per line, lines = subtotal, and
    subtotal + tax - discount = total."""
    checks: list[Check] = []
    missing = [
        name
        for name, value in (
            ("invoice number", invoice.invoice_number),
            ("invoice date", invoice.invoice_date),
            ("currency", invoice.currency),
            ("total", invoice.total),
        )
        if value is None
    ]
    checks.append(
        Check(
            "required_fields",
            not missing,
            "All required fields found." if not missing else "Missing: " + ", ".join(missing),
        )
    )
    bad_lines = [ln.line_no for ln in invoice.lines if not ln.check_ok]
    checks.append(
        Check(
            "line_math",
            not bad_lines,
            "Every line: quantity x unit price = amount."
            if not bad_lines
            else "Lines where quantity x unit price differs from the amount: "
            + ", ".join(str(n) for n in bad_lines),
        )
    )
    if invoice.subtotal is not None and invoice.lines:
        ok = abs(invoice.lines_total - invoice.subtotal) <= TOLERANCE
        checks.append(
            Check(
                "lines_total",
                ok,
                "Lines add up to the subtotal." if ok else "Lines do not add up to the subtotal.",
                invoice.subtotal,
                invoice.lines_total,
            )
        )
    if invoice.total is not None:
        base = invoice.subtotal if invoice.subtotal is not None else invoice.lines_total
        expected = base + (invoice.tax or Decimal(0)) - (invoice.discount or Decimal(0))
        ok = abs(expected - invoice.total) <= TOLERANCE
        checks.append(
            Check(
                "total",
                ok,
                "Subtotal + tax - discount = total."
                if ok
                else "Subtotal + tax - discount does not equal the total.",
                invoice.total,
                expected,
            )
        )
    return checks


def amount_in_quote(amount: Decimal | None, quote: str | None) -> bool:
    """Second reading: the printed amount appears in its quote (thousands separators ignored)."""
    if amount is None or not quote:
        return False
    digits = re.sub(r"[,\s]", "", quote)
    return f"{abs(amount):.2f}" in digits
