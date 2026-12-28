"""Contract summaries: sections, the offline summary built from verified values, and the
faithfulness score.

Every summary line carries a page and a verbatim quote. The service checks each quote on the
document (the faithfulness check); lines whose quote is not found are kept but marked
unverified, and the summary needs review when too few lines are verified.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

SUMMARY_SECTIONS: tuple[tuple[str, str], ...] = (
    ("parties", "Parties"),
    ("term_and_renewal", "Term and renewal"),
    ("money", "Money"),
    ("obligations", "Obligations"),
    ("risks", "Risks"),
    ("notable_clauses", "Notable clauses"),
)
SECTION_KEYS = tuple(key for key, _ in SUMMARY_SECTIONS)
#: A summary is ready when at least this share of its lines has a quote found on the page.
FAITHFULNESS_THRESHOLD = Decimal("0.90")

_FIELD_SECTIONS: dict[str, tuple[str, str]] = {
    "vendor_name": ("parties", "Supplier"),
    "customer_name": ("parties", "Customer"),
    "effective_date": ("term_and_renewal", "Starts on"),
    "end_date": ("term_and_renewal", "Ends on"),
    "initial_term_months": ("term_and_renewal", "Initial term (months)"),
    "auto_renew": ("term_and_renewal", "Renews automatically"),
    "renewal_term_months": ("term_and_renewal", "Renewal term (months)"),
    "notice_period_days": ("term_and_renewal", "Notice period (days)"),
    "annual_value": ("money", "Annual value"),
    "payment_terms_days": ("money", "Invoices payable within (days)"),
    "governing_law": ("notable_clauses", "Governing law"),
}
_CLAUSE_SECTIONS = {
    "sla": "obligations",
    "confidentiality": "obligations",
    "data_protection": "obligations",
    "warranty": "obligations",
    "payment": "obligations",
    "liability": "risks",
    "indemnity": "risks",
    "termination": "risks",
    "price_adjustment": "risks",
    "assignment": "risks",
}


@dataclass(frozen=True)
class SummaryLine:
    text: str
    page: int | None
    quote: str | None


def _format(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, Mapping) and "amount" in value:
        return f"{value.get('currency', '')} {Decimal(str(value['amount'])):,.2f}".strip()
    return str(value)


def offline_sections(
    fields: Iterable[Mapping[str, Any]], clauses: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """A summary from the contract's own verified values and clauses (no model needed).

    `fields` items have name, value, page, quote, status; `clauses` items have clause_type,
    title, summary, page, quote, verified.
    """
    lines: dict[str, list[SummaryLine]] = {key: [] for key in SECTION_KEYS}
    for item in fields:
        target = _FIELD_SECTIONS.get(str(item["name"]))
        if target is None or item.get("value") is None or not item.get("quote"):
            continue
        if item.get("status") in ("needs_review", "not_found"):
            continue
        section, label = target
        lines[section].append(
            SummaryLine(f"{label}: {_format(item['value'])}.", item.get("page"), item["quote"])
        )
    for clause in clauses:
        if not clause.get("verified") or not clause.get("quote"):
            continue
        section = _CLAUSE_SECTIONS.get(str(clause["clause_type"]), "notable_clauses")
        text = str(clause.get("summary") or clause.get("title") or "").strip()
        if text and not text.endswith("."):
            text += "."
        lines[section].append(
            SummaryLine(f"{clause['title']}: {text}", clause.get("page"), clause["quote"])
        )
    return [
        {
            "key": key,
            "lines": [
                {"text": line.text, "page": line.page, "quote": line.quote} for line in lines[key]
            ],
        }
        for key in SECTION_KEYS
    ]


def faithfulness(verified: Sequence[bool]) -> Decimal | None:
    if not verified:
        return None
    return (Decimal(sum(verified)) / Decimal(len(verified))).quantize(Decimal("0.0001"))


def summary_status(score: Decimal | None) -> str:
    return "ready" if score is not None and score >= FAITHFULNESS_THRESHOLD else "needs_review"
