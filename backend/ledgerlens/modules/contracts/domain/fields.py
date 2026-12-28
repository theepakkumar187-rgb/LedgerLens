"""Contract extraction schema (`contract.v1`): field definitions, value parsing and an
independent second reading of each value from its quote.

Values are stored and returned as JSON: text and enums as strings, dates as `YYYY-MM-DD`,
integers, booleans, and money as `{"amount": "48000.0000", "currency": "EUR"}`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

ValueType = Literal["text", "enum", "date", "integer", "boolean", "money"]

EXTRACTION_SCHEMA_VERSION = "contract.v1"

CONTRACT_TYPES = ("saas", "services", "licence", "maintenance", "lease", "other")
DOCUMENT_KINDS = ("agreement", "amendment", "renewal", "other")
CLAUSE_TYPES = (
    "termination",
    "liability",
    "indemnity",
    "confidentiality",
    "data_protection",
    "sla",
    "price_adjustment",
    "assignment",
    "governing_law",
    "renewal",
    "payment",
    "warranty",
    "other",
)


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    value_type: ValueType
    #: Key commercial terms: a second reading must agree, otherwise the value goes to review.
    key: bool = False
    #: Must be present in an original agreement (missing values go to review).
    required: bool = False
    choices: tuple[str, ...] = ()
    minimum: int | None = None
    maximum: int | None = None


FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("title", "Title", "text", required=True),
    FieldSpec("contract_number", "Contract number", "text"),
    FieldSpec("parent_reference", "Parent agreement", "text"),
    FieldSpec("document_kind", "Document kind", "enum", choices=DOCUMENT_KINDS),
    FieldSpec("contract_type", "Contract type", "enum", required=True, choices=CONTRACT_TYPES),
    FieldSpec("vendor_name", "Vendor", "text", required=True),
    FieldSpec("customer_name", "Customer", "text"),
    FieldSpec("effective_date", "Effective date", "date", key=True, required=True),
    FieldSpec("end_date", "End date", "date", key=True),
    FieldSpec("initial_term_months", "Term (months)", "integer", minimum=1, maximum=600),
    FieldSpec("auto_renew", "Auto-renews", "boolean", key=True),
    FieldSpec("renewal_term_months", "Renewal term (months)", "integer", minimum=1, maximum=120),
    FieldSpec(
        "notice_period_days", "Notice period (days)", "integer", key=True, minimum=0, maximum=730
    ),
    FieldSpec("annual_value", "Annual value", "money", key=True),
    FieldSpec("payment_terms_days", "Payment terms (days)", "integer", minimum=0, maximum=365),
    FieldSpec("governing_law", "Governing law", "text"),
)
FIELDS_BY_NAME = {f.name: f for f in FIELD_SPECS}
FIELD_NAMES = tuple(f.name for f in FIELD_SPECS)


class FieldValueError(ValueError):
    """A value does not fit its field type (message is safe to show)."""


# --------------------------------------------------------------------------- parsing


def parse_model_value(spec: FieldSpec, raw: str, currency: str | None) -> Any:
    """Parse a model-proposed string value into the field's JSON value."""
    text = raw.strip()
    if not text:
        raise FieldValueError("empty value")
    if spec.value_type == "text":
        if len(text) > 500:
            raise FieldValueError("text is longer than 500 characters")
        return text
    if spec.value_type == "enum":
        lowered = text.lower()
        if lowered not in spec.choices:
            raise FieldValueError(f"must be one of {', '.join(spec.choices)}")
        return lowered
    if spec.value_type == "date":
        return _parse_iso_date(text).isoformat()
    if spec.value_type == "integer":
        return _parse_int(spec, text.replace(",", ""))
    if spec.value_type == "boolean":
        if text.lower() in ("true", "yes"):
            return True
        if text.lower() in ("false", "no"):
            return False
        raise FieldValueError("must be true or false")
    return _money(text.replace(",", ""), currency)


def validate_json_value(spec: FieldSpec, value: Any) -> Any:
    """Validate a value entered by a person (API JSON); returns the normalised value."""
    if value is None:
        return None
    if spec.value_type in ("text", "enum"):
        if not isinstance(value, str):
            raise FieldValueError("must be a string")
        return parse_model_value(spec, value, None)
    if spec.value_type == "date":
        if not isinstance(value, str):
            raise FieldValueError("must be a date (YYYY-MM-DD)")
        return _parse_iso_date(value).isoformat()
    if spec.value_type == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise FieldValueError("must be a whole number")
        return _parse_int(spec, str(value))
    if spec.value_type == "boolean":
        if not isinstance(value, bool):
            raise FieldValueError("must be true or false")
        return value
    if not isinstance(value, dict) or set(value) != {"amount", "currency"}:
        raise FieldValueError("must be an object with amount and currency")
    return _money(str(value["amount"]), str(value["currency"]))


def _parse_iso_date(text: str) -> date:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise FieldValueError("must be a date (YYYY-MM-DD)")
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise FieldValueError("not a valid calendar date") from exc
    if not 1900 <= parsed.year <= 2200:
        raise FieldValueError("year out of range")
    return parsed


def _parse_int(spec: FieldSpec, text: str) -> int:
    if not re.fullmatch(r"-?\d{1,6}", text):
        raise FieldValueError("must be a whole number")
    number = int(text)
    if spec.minimum is not None and number < spec.minimum:
        raise FieldValueError(f"must be at least {spec.minimum}")
    if spec.maximum is not None and number > spec.maximum:
        raise FieldValueError(f"must be at most {spec.maximum}")
    return number


def _money(amount: str, currency: str | None) -> dict[str, str]:
    if not currency or not re.fullmatch(r"[A-Z]{3}", currency.strip().upper()):
        raise FieldValueError("currency must be a three-letter ISO code")
    if not re.fullmatch(r"-?\d{1,15}(\.\d{1,4})?", amount.strip()):
        raise FieldValueError("amount must be a decimal number")
    try:
        value = Decimal(amount.strip())
    except InvalidOperation as exc:
        raise FieldValueError("amount must be a decimal number") from exc
    return {"amount": f"{value:.4f}", "currency": currency.strip().upper()}


# --------------------------------------------------------------------------- second reading

_MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
}
_MONTH_RE = "|".join(_MONTHS)
_DAY_MONTH_YEAR = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_RE})\s*,?\s+(\d{{4}})\b")
_MONTH_DAY_YEAR = re.compile(rf"\b({_MONTH_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s+(\d{{4}})\b")
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_NUMERIC = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b")
_MONEY = re.compile(
    r"(?:\b([A-Z]{3})\s?|([€$£]))\s?(\d{1,3}(?:[,\s]\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
)
_SYMBOLS = {"€": "EUR", "$": "USD", "£": "GBP"}
_SMALL = {
    w: i
    for i, w in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
        ]
    )
}
_TENS = {
    w: i * 10
    for i, w in enumerate(
        ["_", "_", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
    )
    if w != "_"
}
_RENEWS = re.compile(r"\b(renews?|renewed|renewal)\s+automatically\b|\bautomatic(ally)?\s+renew")
_NEGATED = re.compile(r"\b(not|no|never|without)\b[^.]{0,30}\b(renew|automatic)")


def _fold(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    folded = folded.replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s+", " ", folded).strip()


def dates_in(text: str) -> set[str]:
    found: set[str] = set()
    folded = _fold(text)
    candidates: list[tuple[int, int, int]] = []
    for d, m, y in _DAY_MONTH_YEAR.findall(folded):
        candidates.append((int(y), _MONTHS[m], int(d)))
    for m, d, y in _MONTH_DAY_YEAR.findall(folded):
        candidates.append((int(y), _MONTHS[m], int(d)))
    for y, m, d in _ISO.findall(folded):
        candidates.append((int(y), int(m), int(d)))
    for d, m, y in _NUMERIC.findall(folded):  # day first (European style)
        candidates.append((int(y), int(m), int(d)))
    for y, m, d in candidates:
        try:
            found.add(date(y, m, d).isoformat())
        except ValueError:
            continue
    return found


def _word_number(phrase: str) -> int | None:
    total = 0
    seen = False
    for part in re.split(r"[\s-]+", phrase):
        if part in _SMALL:
            total += _SMALL[part]
            seen = True
        elif part in _TENS:
            total += _TENS[part]
            seen = True
        elif part == "hundred" and seen:
            total *= 100
        elif part == "and":
            continue
        else:
            return None
    return total if seen else None


def integers_in(text: str) -> set[int]:
    folded = _fold(text)
    numbers = {int(n) for n in re.findall(r"(?<![\d.,])(\d{1,4})(?![\d.,]\d)", folded)}
    for match in re.finditer(
        r"\b([a-z]+(?:[\s-][a-z]+){0,3})\s+(?:\(\d+\)\s+)?(?:months?|days?|years?)\b", folded
    ):
        words = match.group(1).split()
        for start in range(len(words)):
            value = _word_number(" ".join(words[start:]))
            if value is not None:
                numbers.add(value)
                break
    return numbers


def money_in(text: str) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for code, symbol, amount in _MONEY.findall(text):
        currency = code or _SYMBOLS.get(symbol, "")
        if not currency:
            continue
        cleaned = re.sub(r"[,\s]", "", amount)
        try:
            found.add((currency, f"{Decimal(cleaned):.4f}"))
        except InvalidOperation:
            continue
    return found


def auto_renew_in(text: str) -> bool | None:
    folded = _fold(text)
    if _NEGATED.search(folded):
        return False
    if _RENEWS.search(folded) or "auto-renew" in folded:
        return True
    return None


_TYPE_WORDS: dict[str, tuple[str, ...]] = {
    "saas": ("subscription", "software as a service", "saas", "cloud"),
    "services": ("services",),
    "licence": ("licence", "license"),
    "maintenance": ("maintenance", "support"),
    "lease": ("lease", "tenancy", "rent"),
}
_KIND_WORDS: dict[str, tuple[str, ...]] = {
    "amendment": ("amendment", "amend", "variation"),
    "renewal": ("renewal", "renew", "extension"),
    "agreement": ("agreement", "lease", "contract", "licence", "license"),
}


def second_reading_agrees(spec: FieldSpec, value: Any, quote: str) -> bool:
    """Read the value again from the quote with deterministic rules; True if both agree.

    This is the independent second pass on extracted values: it never trusts the model's value,
    it only checks that the quoted text says the same thing.
    """
    if value is None:
        return False
    if spec.value_type == "date":
        return str(value) in dates_in(quote)
    if spec.value_type == "integer":
        return int(value) in integers_in(quote)
    if spec.value_type == "money":
        return (value["currency"], value["amount"]) in money_in(quote)
    if spec.value_type == "boolean":
        return auto_renew_in(quote) is value
    if spec.value_type == "enum":
        words = (_KIND_WORDS if spec.name == "document_kind" else _TYPE_WORDS).get(str(value), ())
        folded = _fold(quote)
        return any(w in folded for w in words) if words else True
    return _compact(str(value)) in _compact(quote)


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _fold(text))


def display_value(spec: FieldSpec, value: Any) -> str:
    if value is None:
        return ""
    if spec.value_type == "money":
        return f"{value['currency']} {Decimal(value['amount']):,.2f}"
    if spec.value_type == "boolean":
        return "Yes" if value else "No"
    return str(value)
