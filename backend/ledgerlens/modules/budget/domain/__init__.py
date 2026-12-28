"""Budget import rules: header detection, column mapping, row validation, line keys and version
diffs. Pure functions over plain values (the service reads the workbook)."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any, Literal, Protocol

FIELDS: tuple[str, ...] = (
    "department",
    "cost_centre",
    "project_code",
    "vendor",
    "description",
    "fiscal_year",
    "amount",
    "currency",
)
REQUIRED_COLUMNS: tuple[str, ...] = ("department", "cost_centre", "project_code", "amount")
SYNONYMS: dict[str, tuple[str, ...]] = {
    "department": ("department", "dept", "department code", "business unit", "division"),
    "cost_centre": ("cost centre", "cost center", "cost centre code", "cc", "cost centre id"),
    "project_code": ("project code", "project", "project id", "wbs", "project number"),
    "vendor": ("vendor", "supplier", "vendor name", "supplier name"),
    "description": ("description", "line description", "item", "budget line", "category"),
    "fiscal_year": ("fiscal year", "fy", "financial year", "year", "budget year"),
    "amount": ("budget", "amount", "budget amount", "annual budget", "value", "total"),
    "currency": ("currency", "ccy", "currency code"),
}
SYMBOLS = {"€": "EUR", "£": "GBP", "$": "USD"}
SCALE = Decimal("0.0001")
MAX_AMOUNT = Decimal("999999999999999.9999")
PREVIEW_ROWS = 500

RowStatus = Literal["valid", "warning", "error", "skipped"]


def _label(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold().rstrip(":")


def _field_for(label: str) -> str | None:
    for name, synonyms in SYNONYMS.items():
        if label in synonyms:
            return name
    return None


def detect_header_row(rows: Sequence[Sequence[Any]], *, scan: int = 20) -> int | None:
    """1-based number of the first row that names at least three known columns."""
    for index, row in enumerate(rows[:scan], start=1):
        known = {_field_for(_label(c)) for c in row if c is not None} - {None}
        if len(known) >= 3:
            return index
    return None


def headers_of(rows: Sequence[Sequence[Any]], header_row: int) -> list[str]:
    if header_row < 1 or header_row > len(rows):
        return []
    return [str(c).strip() if c is not None else "" for c in rows[header_row - 1]]


def suggest_mapping(headers: Sequence[str]) -> dict[str, str | None]:
    mapping: dict[str, str | None] = dict.fromkeys(FIELDS)
    for header in headers:
        name = _field_for(_label(header))
        if name and mapping[name] is None:
            mapping[name] = header
    return mapping


# --------------------------------------------------------------------------- value parsing


def parse_amount(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Decimal(value).quantize(SCALE)
    if isinstance(value, float):
        # openpyxl returns floats for numeric cells; the shortest repr is the typed value.
        return Decimal(repr(value)).quantize(SCALE, rounding=ROUND_HALF_EVEN)
    if isinstance(value, Decimal):
        return value.quantize(SCALE, rounding=ROUND_HALF_EVEN)
    text = str(value).strip()
    negative = text.startswith("(") and text.endswith(")")
    text = re.sub(r"[€£$\s,]|[A-Za-z]{3}", "", text.strip("()"))
    if not text:
        return None
    try:
        amount = Decimal(text).quantize(SCALE, rounding=ROUND_HALF_EVEN)
    except InvalidOperation:
        return None
    return -amount if negative else amount


def parse_currency(value: Any, amount_cell: Any = None) -> str | None:
    text = str(value or "").strip().upper()
    if text in SYMBOLS:
        return SYMBOLS[text]
    if re.fullmatch(r"[A-Z]{3}", text):
        return text
    raw = str(amount_cell or "")
    for symbol, code in SYMBOLS.items():
        if symbol in raw:
            return code
    match = re.search(r"\b([A-Z]{3})\b", raw.upper())
    return match.group(1) if match else None


def parse_fiscal_year(value: Any) -> str | None:
    """FY2027, 2027, FY27, 2026/27 and 2026-2027 all mean FY2027 (named by the end year)."""
    if value is None:
        return None
    if isinstance(value, int | float) and not isinstance(value, bool):
        year = int(value)
        return f"FY{year}" if 1990 <= year <= 2100 else None
    text = str(value).strip().upper().replace(" ", "")
    match = re.fullmatch(r"(?:FY)?(\d{4})[/-](\d{2}|\d{4})", text)
    if match:
        end = match.group(2)
        year = int(end) if len(end) == 4 else int(match.group(1)[:2] + end)
        return f"FY{year}"
    match = re.fullmatch(r"(?:FY)?(\d{4})", text)
    if match:
        return f"FY{match.group(1)}"
    match = re.fullmatch(r"FY(\d{2})", text)
    if match:
        return f"FY20{match.group(1)}"
    return None


def clean_text(value: Any, max_length: int = 300) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    if isinstance(value, float) and value.is_integer():
        text = str(int(value))
    return text[:max_length] or None


def line_key(
    department_id: Any, fiscal_year: str, cost_centre: str, project_code: str, currency: str
) -> str:
    return "|".join(
        [str(department_id), fiscal_year, cost_centre.upper(), project_code.upper(), currency]
    )


# --------------------------------------------------------------------------- preview


@dataclass(frozen=True)
class SheetData:
    """One worksheet as plain values. Row numbers are 1-based like the spreadsheet."""

    name: str
    rows: list[list[Any]]
    hidden_rows: frozenset[int] = frozenset()
    merged_ranges: tuple[tuple[int, int, int, int], ...] = ()  # min_row, min_col, max_row, max_col
    hidden: bool = False


@dataclass(frozen=True)
class ImportOptions:
    default_fiscal_year: str | None = None
    default_currency: str | None = None
    include_hidden_rows: bool = False


@dataclass
class PreviewRow:
    row_number: int
    status: RowStatus
    messages: list[str]
    department_code: str | None = None
    department_id: Any = None
    cost_centre: str | None = None
    project_code: str | None = None
    vendor: str | None = None
    description: str | None = None
    fiscal_year: str | None = None
    amount: Decimal | None = None
    currency: str | None = None
    line_key: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "rowNumber": self.row_number,
            "status": self.status,
            "messages": self.messages,
            "departmentCode": self.department_code,
            "costCentre": self.cost_centre,
            "projectCode": self.project_code,
            "vendor": self.vendor,
            "description": self.description,
            "fiscalYear": self.fiscal_year,
            "amount": f"{self.amount:.4f}" if self.amount is not None else None,
            "currency": self.currency,
        }


@dataclass
class Preview:
    rows: list[PreviewRow] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)

    @property
    def valid_rows(self) -> list[PreviewRow]:
        return [r for r in self.rows if r.status in ("valid", "warning")]

    def counts(self) -> dict[str, int]:
        counts = {"total": len(self.rows), "valid": 0, "warning": 0, "error": 0, "skipped": 0}
        for row in self.rows:
            counts[row.status] += 1
        return counts

    def totals(self) -> list[dict[str, Any]]:
        sums: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
        lines: dict[tuple[str, str, str], int] = defaultdict(int)
        for row in self.valid_rows:
            key = (row.department_code or "", row.fiscal_year or "", row.currency or "")
            sums[key] += row.amount or Decimal(0)
            lines[key] += 1
        return [
            {
                "departmentCode": dep,
                "fiscalYear": fy,
                "amount": {"amount": f"{sums[(dep, fy, cur)]:.4f}", "currency": cur},
                "lines": lines[(dep, fy, cur)],
            }
            for dep, fy, cur in sorted(sums)
        ]

    def summary(self) -> dict[str, Any]:
        return {"counts": self.counts(), "totals": self.totals(), "issues": self.issues}


def _fill_merged(sheet: SheetData) -> tuple[list[list[Any]], set[int]]:
    """Copy each merged range's top-left value into the covered cells; returns rows touched."""
    rows = [list(r) for r in sheet.rows]
    touched: set[int] = set()
    for min_row, min_col, max_row, max_col in sheet.merged_ranges:
        if min_row - 1 >= len(rows):
            continue
        top = rows[min_row - 1]
        value = top[min_col - 1] if min_col - 1 < len(top) else None
        for r in range(min_row, min(max_row, len(rows)) + 1):
            row = rows[r - 1]
            while len(row) < max_col:
                row.append(None)
            for c in range(min_col, max_col + 1):
                if (r, c) != (min_row, min_col):
                    row[c - 1] = value
            touched.add(r)
    return rows, touched


def build_preview(
    sheet: SheetData,
    *,
    header_row: int,
    mapping: Mapping[str, str | None],
    options: ImportOptions,
    departments: Mapping[str, Any],
) -> Preview:
    """Validate every data row below the header. `departments` maps upper-cased department
    codes and names to department ids."""
    preview = Preview()
    headers = headers_of(sheet.rows, header_row)
    index: dict[str, int] = {}
    for name in FIELDS:
        label = mapping.get(name)
        if label:
            matches = [i for i, h in enumerate(headers) if _label(h) == _label(label)]
            if matches:
                index[name] = matches[0]
    missing = [n for n in REQUIRED_COLUMNS if n not in index]
    if "fiscal_year" not in index and not options.default_fiscal_year:
        missing.append("fiscal_year")
    if "currency" not in index and not options.default_currency:
        missing.append("currency")
    if missing:
        preview.issues.append(
            {
                "code": "mapping.missing_columns",
                "detail": "Map these columns: " + ", ".join(missing),
                "fields": missing,
            }
        )
        return preview
    rows, merged_rows = _fill_merged(sheet)
    seen: dict[str, int] = {}
    hidden_skipped = 0
    for number in range(header_row + 1, len(rows) + 1):
        raw = rows[number - 1]
        if not any(str(c).strip() for c in raw if c is not None):
            continue

        def cell(name: str, raw: list[Any] = raw) -> Any:
            i = index.get(name)
            return raw[i] if i is not None and i < len(raw) else None

        messages: list[str] = []
        if number in sheet.hidden_rows and not options.include_hidden_rows:
            hidden_skipped += 1
            preview.rows.append(PreviewRow(number, "skipped", ["Hidden row (not imported)."]))
            continue
        if number in sheet.hidden_rows:
            messages.append("Hidden row included.")
        if number in merged_rows:
            messages.append("Merged cells were filled from the first cell.")
        department_raw = clean_text(cell("department"), 100)
        department_id = departments.get((department_raw or "").upper())
        cost_centre = clean_text(cell("cost_centre"), 50)
        project_code = clean_text(cell("project_code"), 50)
        amount = parse_amount(cell("amount"))
        currency = (
            parse_currency(cell("currency"), cell("amount"))
            if "currency" in index
            else parse_currency(None, cell("amount"))
        ) or (options.default_currency or None)
        fiscal_year = (
            parse_fiscal_year(cell("fiscal_year")) if "fiscal_year" in index else None
        ) or (parse_fiscal_year(options.default_fiscal_year))
        errors: list[str] = []
        if not department_raw:
            errors.append("Department is empty.")
        elif department_id is None:
            errors.append(f"Unknown department {department_raw}.")
        if not cost_centre:
            errors.append("Cost centre is empty.")
        if not project_code:
            errors.append("Project code is empty.")
        if amount is None:
            errors.append("Amount is not a number.")
        elif amount < 0:
            errors.append("Amount is negative.")
        elif abs(amount) > MAX_AMOUNT:
            errors.append("Amount is too large.")
        if not currency:
            errors.append("Currency is missing.")
        if not fiscal_year:
            errors.append("Fiscal year is missing or not recognised.")
        key = None
        if (
            not errors
            and department_id is not None
            and cost_centre
            and project_code
            and currency
            and fiscal_year
        ):
            key = line_key(department_id, fiscal_year, cost_centre, project_code, currency)
            if key in seen:
                errors.append(f"Duplicate of row {seen[key]} (same cost centre and project).")
            else:
                seen[key] = number
        status: RowStatus = "error" if errors else ("warning" if messages else "valid")
        preview.rows.append(
            PreviewRow(
                row_number=number,
                status=status,
                messages=errors + messages,
                department_code=department_raw.upper() if department_raw else None,
                department_id=department_id,
                cost_centre=cost_centre,
                project_code=project_code,
                vendor=clean_text(cell("vendor")),
                description=clean_text(cell("description"), 500) or project_code,
                fiscal_year=fiscal_year,
                amount=amount,
                currency=currency,
                line_key=key if not errors else None,
            )
        )
    counts = preview.counts()
    if hidden_skipped:
        preview.issues.append(
            {
                "code": "rows.hidden_skipped",
                "detail": f"{hidden_skipped} hidden row(s) skipped.",
                "count": hidden_skipped,
            }
        )
    if merged_rows & set(range(header_row + 1, len(rows) + 1)):
        preview.issues.append(
            {"code": "cells.merged", "detail": "Merged cells in data rows were filled down."}
        )
    duplicates = sum(1 for r in preview.rows if any("Duplicate" in m for m in r.messages))
    if duplicates:
        preview.issues.append(
            {
                "code": "rows.duplicate",
                "detail": f"{duplicates} duplicate line(s) found.",
                "count": duplicates,
            }
        )
    if counts["error"]:
        preview.issues.append(
            {
                "code": "rows.invalid",
                "detail": f"{counts['error']} row(s) have errors.",
                "count": counts["error"],
            }
        )
    return preview


# --------------------------------------------------------------------------- versions and diffs


class LineLike(Protocol):
    @property
    def line_key(self) -> str: ...

    @property
    def amount(self) -> Decimal: ...


@dataclass(frozen=True)
class LineDiff:
    added: list[str]
    removed: list[str]
    changed: list[tuple[str, Decimal, Decimal]]
    unchanged: int


def diff_lines(base: Iterable[LineLike], target: Iterable[LineLike]) -> LineDiff:
    old = {line.line_key: line.amount for line in base}
    new = {line.line_key: line.amount for line in target}
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted(
        (key, old[key], new[key]) for key in set(old) & set(new) if old[key] != new[key]
    )
    unchanged = len(set(old) & set(new)) - len(changed)
    return LineDiff(added, removed, changed, unchanged)
