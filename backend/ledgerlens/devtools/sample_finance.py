"""Offline finance inputs for the sample invoices, built exactly like the pipeline builds them.

`make record-samples` and the allocation eval use these to produce the `match_allocation.v1`
input for every sample invoice without a database: vendor names are resolved against the sample
vendor master with the vendors module's normalisation and fuzzy matching, and candidate budget
lines are taken from the sample budget with the same rules as the SQL candidate query
(department, fiscal year, currency, and project code or vendor).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from ledgerlens.ai.prompts import DocumentBlock
from ledgerlens.modules.allocations.domain import Candidate, order_candidates
from ledgerlens.modules.allocations.service import invoice_block, ranking_inputs
from ledgerlens.modules.invoices.domain import InvoiceData, fiscal_year, from_model
from ledgerlens.modules.vendors.domain import (
    PROPOSE_THRESHOLD,
    NameCandidate,
    best_match,
    normalize_name,
)


@dataclass(frozen=True)
class SampleRanking:
    invoice: InvoiceData
    vendor: str | None
    vendor_status: str
    fiscal_year: str | None
    candidates: list[Candidate]
    variables: dict[str, str]
    documents: list[DocumentBlock]


def resolve_sample_vendor(key: dict[str, Any], printed: str | None) -> tuple[str | None, str]:
    """(vendor name, confirmed | proposed | unknown) like vendors.resolve_vendor."""
    normalized = normalize_name(printed)
    if not normalized:
        return None, "unknown"
    names: list[NameCandidate] = []
    for vendor in key["vendors"]["items"]:
        names.append(NameCandidate(vendor["name"], normalize_name(vendor["name"])))
        names += [NameCandidate(vendor["name"], normalize_name(a)) for a in vendor["aliases"]]
    for candidate in names:
        if candidate.normalized == normalized:
            return str(candidate.vendor_id), "confirmed"
    match = best_match(normalized, names)
    if match is not None and match.score >= PROPOSE_THRESHOLD:
        return str(match.vendor_id), "proposed"
    return None, "unknown"


def sample_candidates(
    key: dict[str, Any], invoice: InvoiceData, department: str, vendor: str | None, fy: str
) -> list[Candidate]:
    lines = []
    for line in key["budget"]["lines"]:
        if (
            line["department"] != department
            or line["fiscalYear"] != fy
            or line["currency"] != invoice.currency
        ):
            continue
        project = bool(invoice.project_code) and (
            line["projectCode"].upper() == (invoice.project_code or "").upper()
        )
        same_vendor = vendor is not None and line["vendor"] == vendor
        if not (project or same_vendor):
            continue
        lines.append(
            Candidate(
                ref="",
                line_id=line["projectCode"],
                line_key="|".join(
                    [department, fy, line["costCentre"], line["projectCode"], line["currency"]]
                ),
                cost_centre=line["costCentre"],
                project_code=line["projectCode"],
                vendor_id=line["vendor"],
                vendor_name=line["vendor"],
                description=line["description"],
                budget=Decimal(line["amount"]),
                currency=line["currency"],
            )
        )
    return order_candidates(lines)


def sample_ranking(
    key: dict[str, Any], entry: dict[str, Any], extracted: dict[str, Any], start_month: int
) -> SampleRanking:
    """The ranking request for one sample invoice, from its `extract_invoice.v1` output."""
    invoice = from_model(extracted)
    vendor, status = resolve_sample_vendor(key, invoice.vendor_name)
    fy = fiscal_year(invoice.invoice_date, start_month)
    candidates = sample_candidates(key, invoice, entry["department"], vendor, fy) if fy else []
    variables, documents = ranking_inputs(invoice_block(invoice, invoice.lines), candidates, [])
    return SampleRanking(invoice, vendor, status, fy, candidates, variables, documents)
