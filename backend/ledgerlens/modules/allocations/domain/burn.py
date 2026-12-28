"""Monthly budget burn for the CFO export: months of a fiscal year, per-line monthly rows and
CSV cell safety."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

CSV_COLUMNS = (
    "month",
    "fiscal_year",
    "department_code",
    "department_name",
    "cost_centre",
    "project_code",
    "vendor",
    "description",
    "currency",
    "budget",
    "spent_in_month",
    "spent_to_date",
    "remaining",
    "burn_percent",
)

#: Spreadsheet apps run cells that start with these as formulas (CSV injection).
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def fiscal_months(fiscal_year: str, start_month: int) -> list[date]:
    """First day of each month of a fiscal year named after the year it ends in."""
    end_year = int(fiscal_year.removeprefix("FY"))
    year = end_year if start_month == 1 else end_year - 1
    months: list[date] = []
    month = start_month
    for _ in range(12):
        months.append(date(year, month, 1))
        month += 1
        if month == 13:
            month, year = 1, year + 1
    return months


def month_of(value: date) -> date:
    return value.replace(day=1)


def csv_text(value: str | None) -> str:
    """Text cell safe to open in a spreadsheet: formula-like values get a leading apostrophe."""
    text = (value or "").replace("\r\n", " ").replace("\n", " ")
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


def money_text(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'))}"


@dataclass(frozen=True)
class BurnLine:
    line_key: str
    fiscal_year: str
    department_code: str
    department_name: str
    cost_centre: str
    project_code: str
    vendor: str | None
    description: str
    currency: str
    budget: Decimal | None


def monthly_rows(
    line: BurnLine,
    spend_by_month: Mapping[date, Decimal],
    months: Iterable[date],
) -> list[list[str]]:
    """One row per month with the month's spend, the spend to date and what is left."""
    rows: list[list[str]] = []
    to_date = Decimal(0)
    for month in months:
        spent = spend_by_month.get(month, Decimal(0))
        to_date += spent
        remaining = "" if line.budget is None else money_text(line.budget - to_date)
        percent = (
            "" if not line.budget else f"{(to_date / line.budget * 100).quantize(Decimal('0.1'))}"
        )
        rows.append(
            [
                month.strftime("%Y-%m"),
                line.fiscal_year,
                csv_text(line.department_code),
                csv_text(line.department_name),
                csv_text(line.cost_centre),
                csv_text(line.project_code),
                csv_text(line.vendor),
                csv_text(line.description),
                line.currency,
                "" if line.budget is None else money_text(line.budget),
                money_text(spent),
                money_text(to_date),
                remaining,
                percent,
            ]
        )
    return rows
