"""Synthetic model provider for the sample documents (no API key needed).

Produces the responses a careful model would give for `classify.v1` and `extract_contract.v1`
on the documents written by `samples/generate.py`, using `samples/answer_key.json` for values and
the page text in the request for page numbers. A few deliberate, realistic mistakes (a misread
date, a paraphrased quote, a quote for the wrong amount, a missed term, an unparseable value, a
wrong page hint) are injected so verification, the review queue and `make eval` have something
to catch.

Recordings written with this provider carry `"recordedWith": "synthetic-answer-key"`. With
ANTHROPIC_API_KEY set, `make record` replaces them with live Claude responses for the same inputs.
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from ledgerlens.ai.extraction.quotes import normalise
from ledgerlens.ai.types import ProviderRequest, ProviderResponse, Usage
from ledgerlens.core.config import REPO_ROOT
from ledgerlens.modules.contracts.domain.fields import FIELD_SPECS

PROVIDER_NAME = "synthetic-answer-key"
ANSWER_KEY_PATH = REPO_ROOT / "samples" / "answer_key.json"
_BLOCK = re.compile(r'<document id="[^"]*" page="(\d+)">\n(.*?)\n</document>', re.DOTALL)
_CANDIDATES = re.compile(r"Candidate budget lines \(JSON\):\n(.*?)\n\n<document", re.DOTALL)
TITLES = {"invoice": "INVOICE", "credit_note": "CREDIT NOTE", "proforma": "PROFORMA INVOICE"}
NUMBER_LABELS = {
    "invoice": "Invoice number",
    "credit_note": "Credit note number",
    "proforma": "Invoice number",
}
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]

#: Deliberate invoice mistakes: line index -> fields. I10's model reads the call-out line's
#: unit price as its amount, so the arithmetic checks catch it.
INVOICE_LINE_MISTAKES: dict[str, dict[int, dict[str, str]]] = {
    "I10": {1: {"amount": "450.00"}},
}

#: Deliberate model mistakes per sample and field (merged over the answer-key proposal).
MISTAKES: dict[str, dict[str, dict[str, Any]]] = {
    # Misreads the last day of the term by one day; the quote is right.
    "C04": {"end_date": {"value": "2025-01-30"}},
    # Paraphrases the governing-law clause instead of quoting it.
    "C07": {"governing_law": {"quote": "This Agreement is governed by German law"}},
    # Quotes the monthly instalment as evidence for the annual rent.
    "C09": {"annual_value": {"quote": "payable in equal monthly instalments of GBP 15,500.00"}},
    # Misses the notice period completely.
    "C10": {"notice_period_days": {"value": None, "quote": None, "page": None}},
    # Returns a value that is not in the requested format.
    "C06": {"payment_terms_days": {"value": "30 days"}},
    # Points at the wrong page; the quote is still on the document.
    "C02": {"annual_value": {"page": 2}},
}


def load_answer_key(path: Path = ANSWER_KEY_PATH) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"{path} not found; run `make samples` first")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _compact(text: str) -> str:
    return normalise(text).replace(" ", "")


class AnswerKeyProvider:
    name = PROVIDER_NAME
    billable = False

    def __init__(self, answer_key: dict[str, Any] | None = None) -> None:
        self.key = answer_key or load_answer_key()

    # ------------------------------------------------------------------ lookup
    def _entry(self, user: str) -> dict[str, Any]:
        contracts: list[dict[str, Any]] = self.key["contracts"]
        invoices: list[dict[str, Any]] = self.key["invoices"]
        for entry in contracts:
            marker = re.escape(entry["marker"])
            if re.search(rf"Reference: {marker}(?![\w-])", user):
                return entry
        for entry in invoices:
            marker = re.escape(entry["marker"])
            if re.search(rf"(?:Invoice|Credit note) number: {marker}(?![\w-])", user):
                return entry
        raise LookupError("the request is not about a known sample document")

    @staticmethod
    def _pages(user: str) -> list[tuple[int, str]]:
        return [(int(page), text) for page, text in _BLOCK.findall(user)]

    @staticmethod
    def _page_of(pages: list[tuple[int, str]], quote: str | None) -> int | None:
        if not quote:
            return None
        target = _compact(quote)
        for number, text in pages:
            if target in _compact(text):
                return number
        return None

    # ------------------------------------------------------------------ responses
    def complete(self, request: ProviderRequest) -> ProviderResponse:
        entry = self._entry(request.user)
        pages = self._pages(request.user)
        if request.prompt_name == "classify":
            data = self._classify(entry, pages)
        elif request.prompt_name == "extract_contract":
            data = self._extract(entry, pages)
        elif request.prompt_name == "extract_invoice":
            data = self._extract_invoice(entry, pages)
        elif request.prompt_name == "match_allocation":
            data = self._rank(entry, request.user)
        else:
            raise LookupError(f"no synthetic responses for {request.prompt_name}")
        output = json.dumps(data)
        return ProviderResponse(
            data=data,
            usage=Usage(
                input_tokens=(len(request.system) + len(request.user)) // 4,
                output_tokens=len(output) // 4,
            ),
            model_id=request.model_id,
            stop_reason="tool_use",
        )

    def _classify(self, entry: dict[str, Any], pages: list[tuple[int, str]]) -> dict[str, Any]:
        if entry["documentType"] == "invoice":
            label = NUMBER_LABELS[entry["invoice"].get("documentKind", "invoice")]
            quote = f"{label}: {entry['marker']}"
            return {
                "document_type": "invoice",
                "contract_type": None,
                "document_kind": None,
                "language": "en",
                "title": "Invoice",
                "evidence_page": self._page_of(pages, quote),
                "evidence_quote": quote,
            }
        fields = entry["fields"]
        title_quote = fields["title"]["quote"]
        return {
            "document_type": "contract",
            "contract_type": fields["contract_type"]["value"],
            "document_kind": fields["document_kind"]["value"],
            "language": "en",
            "title": fields["title"]["value"],
            "evidence_page": self._page_of(pages, title_quote),
            "evidence_quote": title_quote,
        }

    def _extract(self, entry: dict[str, Any], pages: list[tuple[int, str]]) -> dict[str, Any]:
        mistakes = MISTAKES.get(entry["sampleId"], {})
        out_fields = []
        for spec in FIELD_SPECS:
            expected = entry["fields"].get(spec.name, {"value": None, "quote": None})
            value = expected["value"]
            currency = None
            if value is None:
                proposal: dict[str, Any] = {"value": None, "currency": None, "quote": None}
            else:
                if spec.value_type == "money":
                    currency = value["currency"]
                    text_value = f"{float(value['amount']):.2f}"
                elif spec.value_type == "boolean":
                    text_value = "true" if value else "false"
                else:
                    text_value = str(value)
                proposal = {"value": text_value, "currency": currency, "quote": expected["quote"]}
            proposal["page"] = self._page_of(pages, proposal["quote"])
            proposal.update(mistakes.get(spec.name, {}))
            out_fields.append({"name": spec.name, **proposal})
        clauses = [
            {
                "clause_type": clause["clauseType"],
                "title": clause["title"],
                "summary": clause["quote"].rstrip("."),
                "page": self._page_of(pages, clause["quote"]),
                "quote": clause["quote"],
            }
            for clause in entry.get("clauses", [])
        ]
        return {"fields": out_fields, "clauses": clauses}

    def _extract_invoice(
        self, entry: dict[str, Any], pages: list[tuple[int, str]]
    ) -> dict[str, Any]:
        inv = entry["invoice"]
        kind = inv.get("documentKind", "invoice")
        currency = inv["currency"]
        issued = date.fromisoformat(inv["invoiceDate"])
        lines = []
        for item in inv["lines"]:
            price = Decimal(item["unitPrice"])
            lines.append(
                {
                    "description": item["description"],
                    "quantity": str(item["quantity"]),
                    "unit_price": f"{price:.2f}",
                    "amount": f"{price * item['quantity']:.2f}",
                }
            )
        for index, change in INVOICE_LINE_MISTAKES.get(entry["sampleId"], {}).items():
            lines[index] |= change
        evidence_quotes = {
            "document_kind": TITLES[kind],
            "vendor_name": inv["printedVendor"].upper(),
            "invoice_number": f"{NUMBER_LABELS[kind]}: {inv['invoiceNumber']}",
            "invoice_date": f"Invoice date: {issued.day} {MONTHS[issued.month - 1]} {issued.year}",
            "total": f"Total {currency} {Decimal(inv['total']):,.2f}",
        }
        if inv.get("projectCode"):
            evidence_quotes["project_code"] = f"Project code: {inv['projectCode']}"
        return {
            "document_kind": kind,
            "vendor_name": inv["printedVendor"],
            "invoice_number": inv["invoiceNumber"],
            "invoice_date": inv["invoiceDate"],
            "due_date": inv["dueDate"],
            "currency": currency,
            "project_code": inv.get("projectCode"),
            "contract_reference": inv.get("contractReference"),
            "purchase_order": None,
            "lines": lines,
            "subtotal": f"{Decimal(inv['subtotal']):.2f}",
            "discount": None,
            "tax": f"{Decimal(inv['tax']):.2f}",
            "total": f"{Decimal(inv['total']):.2f}",
            "evidence": [
                {"field": name, "page": self._page_of(pages, quote), "quote": quote}
                for name, quote in evidence_quotes.items()
            ],
        }

    def _rank(self, entry: dict[str, Any], user: str) -> dict[str, Any]:
        match = _CANDIDATES.search(user)
        candidates: list[dict[str, Any]] = json.loads(match.group(1)) if match else []
        expected = entry.get("expectedAllocation") or {}
        has_project = bool(entry["invoice"].get("projectCode"))
        ranking = []
        best = None
        for candidate in candidates:
            right = candidate["costCentre"] == expected.get("costCentre") and candidate[
                "projectCode"
            ] == expected.get("projectCode")
            same_project = candidate["projectCode"] == entry["invoice"].get("projectCode")
            if right:
                best = candidate["ref"]
                score = 0.95 if has_project else 0.8
                reason = (
                    "Project code and vendor match this line."
                    if has_project
                    else "The vendor's budget line; the invoice prints no project code."
                )
            elif same_project:
                score, reason = 0.35, "Same project code, but the line is for other costs."
            else:
                score, reason = 0.1, "Different project and vendor."
            ranking.append({"candidate": candidate["ref"], "score": score, "reason": reason})
        return {"ranking": ranking, "best_candidate": best}
