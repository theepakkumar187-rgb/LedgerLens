"""Invoices service: pipeline steps that turn a document classified as an invoice into an
invoice record, and queries for the API and the allocations module.

Steps (after the documents module's classify step):
    extract_invoice  ModelClient with `extract_invoice.v1` (strict schema)
    check_invoice    arithmetic checks and verification of the evidence quotes on the page
    persist_invoice  vendor resolution, duplicate and credit-note handling, quote and proforma
                     exclusion, fiscal year, contract link; writes the invoice and its lines
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import Connection, RowMapping

from ledgerlens.ai.extraction import find_quote
from ledgerlens.ai.extraction.blocks import extract_invoice_inputs
from ledgerlens.ai.model_client import ModelClient
from ledgerlens.ai.prompts import load_prompt
from ledgerlens.core.audit import write_audit
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.errors import NotFound
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import make_etag
from ledgerlens.modules.contracts import service as contracts_service
from ledgerlens.modules.documents import service as documents_service
from ledgerlens.modules.invoices import repository as repo
from ledgerlens.modules.invoices.domain import (
    ALLOCATABLE_KINDS,
    EXCLUDED_KINDS,
    KEY_EVIDENCE,
    amount_in_quote,
    fiscal_year,
    from_model,
    run_checks,
)
from ledgerlens.modules.invoices.repository import InvoiceFilters
from ledgerlens.modules.vendors import service as vendors_service

EXTRACT_PROMPT = ("extract_invoice", "v1")
StepFn = Callable[[dict[str, Any]], dict[str, Any]]


def _money(amount: Decimal | None, currency: str | None) -> dict[str, str] | None:
    if amount is None or not currency:
        return None
    return {"amount": f"{amount:.4f}", "currency": currency}


@dataclass(frozen=True)
class InvoiceLine:
    id: uuid.UUID
    line_no: int
    description: str
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    check_ok: bool


@dataclass(frozen=True)
class Invoice:
    id: uuid.UUID
    document_id: uuid.UUID
    department_id: uuid.UUID
    department_code: str
    department_name: str
    filename: str
    page_count: int | None
    document_kind: str
    status: str
    status_reason: str | None
    vendor_name: str | None
    vendor_id: uuid.UUID | None
    vendor_master_name: str | None
    vendor_match: str
    vendor_score: float | None
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    currency: str | None
    subtotal: Decimal | None
    discount: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    net_amount: Decimal | None
    project_code: str | None
    contract_reference: str | None
    contract_id: uuid.UUID | None
    fiscal_year: str | None
    checks: list[dict[str, Any]]
    flags: list[str]
    sources: dict[str, Any]
    duplicate_of: uuid.UUID | None
    model_id: str | None
    prompt_version: str | None
    created_at: datetime
    updated_at: datetime
    row_version: int

    @property
    def etag(self) -> str:
        return make_etag(self.id, self.row_version)

    @property
    def allocatable(self) -> bool:
        return self.document_kind in ALLOCATABLE_KINDS and self.status in ("ready", "needs_review")

    @property
    def signed_net(self) -> Decimal | None:
        if self.net_amount is None:
            return None
        return -self.net_amount if self.document_kind == "credit_note" else self.net_amount

    def money(self, amount: Decimal | None) -> dict[str, str] | None:
        return _money(amount, self.currency)

    @classmethod
    def from_row(cls, row: RowMapping, vendor_name: str | None = None) -> Invoice:
        score = row["vendor_score"]
        return cls(
            id=row["id"],
            document_id=row["document_id"],
            department_id=row["department_id"],
            department_code=row["department_code"],
            department_name=row["department_name"],
            filename=row["filename"],
            page_count=row["page_count"],
            document_kind=row["document_kind"],
            status=row["status"],
            status_reason=row["status_reason"],
            vendor_name=row["vendor_name"],
            vendor_id=row["vendor_id"],
            vendor_master_name=vendor_name,
            vendor_match=row["vendor_match"],
            vendor_score=float(score) if score is not None else None,
            invoice_number=row["invoice_number"],
            invoice_date=row["invoice_date"],
            due_date=row["due_date"],
            currency=row["currency"].strip() if row["currency"] else None,
            subtotal=row["subtotal"],
            discount=row["discount"],
            tax=row["tax"],
            total=row["total"],
            net_amount=row["net_amount"],
            project_code=row["project_code"],
            contract_reference=row["contract_reference"],
            contract_id=row["contract_id"],
            fiscal_year=row["fiscal_year"],
            checks=list(row["checks"] or []),
            flags=list(row["flags"] or []),
            sources=dict(row["sources"] or {}),
            duplicate_of=row["duplicate_of"],
            model_id=row["model_id"],
            prompt_version=row["prompt_version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            row_version=row["row_version"],
        )


def _with_vendor_names(conn: Connection, rows: list[RowMapping]) -> list[Invoice]:
    ids = [r["vendor_id"] for r in rows if r["vendor_id"]]
    names = vendors_service.vendor_names(conn, ids)
    return [Invoice.from_row(r, names.get(r["vendor_id"])) for r in rows]


# --------------------------------------------------------------------------- queries


def get_invoice(conn: Connection, invoice_id: uuid.UUID) -> Invoice:
    row = repo.get_invoice(conn, invoice_id)
    if row is None:
        raise NotFound("invoice not found", code="invoice.not_found")
    return _with_vendor_names(conn, [row])[0]


def find_invoice(conn: Connection, invoice_id: uuid.UUID) -> Invoice | None:
    row = repo.get_invoice(conn, invoice_id)
    return _with_vendor_names(conn, [row])[0] if row else None


def invoice_lines(conn: Connection, invoice_id: uuid.UUID) -> list[InvoiceLine]:
    return [
        InvoiceLine(
            id=r["id"],
            line_no=r["line_no"],
            description=r["description"],
            quantity=r["quantity"],
            unit_price=r["unit_price"],
            amount=r["amount"],
            check_ok=r["check_ok"],
        )
        for r in repo.lines_for(conn, invoice_id)
    ]


def invoices_by_id(conn: Connection, ids: list[uuid.UUID]) -> dict[uuid.UUID, Invoice]:
    return {i.id: i for i in _with_vendor_names(conn, repo.summaries(conn, ids))}


def invoice_for_document(conn: Connection, document_id: uuid.UUID) -> uuid.UUID | None:
    return repo.invoice_for_document(conn, document_id)


def list_invoices(
    conn: Connection,
    filters: InvoiceFilters,
    *,
    after: tuple[str, uuid.UUID] | None = None,
    limit: int = 50,
) -> tuple[list[Invoice], tuple[str, uuid.UUID] | None]:
    rows = repo.list_invoices(conn, filters, after=after, limit=limit + 1)
    page = rows[:limit]
    nxt = (str(page[-1]["sort_key"]), page[-1]["id"]) if len(rows) > limit and page else None
    return _with_vendor_names(conn, page), nxt


def status_counts(conn: Connection) -> dict[str, int]:
    return repo.counts_by_status(conn)


@dataclass(frozen=True)
class VendorSpend:
    vendor_id: uuid.UUID | None
    vendor_name: str
    currency: str
    amount: Decimal
    invoices: int


def spend_by_vendor(
    conn: Connection,
    *,
    fiscal_year: str | None = None,
    vendor: str | None = None,
    limit: int = 20,
) -> list[VendorSpend]:
    """Invoiced spend per vendor in the caller's departments (net of VAT and credit notes)."""
    rows = repo.spend_by_vendor(conn, fiscal_year=fiscal_year, vendor_like=vendor, limit=limit)
    names = vendors_service.vendor_names(conn, [r["vendor_id"] for r in rows if r["vendor_id"]])
    return [
        VendorSpend(
            vendor_id=r["vendor_id"],
            vendor_name=names.get(r["vendor_id"]) or r["vendor_name"] or "Unknown vendor",
            currency=str(r["currency"]).strip(),
            amount=Decimal(r["amount"]),
            invoices=int(r["invoices"]),
        )
        for r in rows
    ]


# --------------------------------------------------------------------------- pipeline steps


class InvoiceSteps:
    """Invoice pipeline steps after classification."""

    VERSIONS: ClassVar[dict[str, int]] = {
        "extract_invoice": 1,
        "check_invoice": 1,
        "persist_invoice": 1,
    }

    def __init__(
        self,
        db: Database,
        settings: Settings,
        model_client: ModelClient,
        *,
        clock: Clock = system_clock,
    ) -> None:
        self.db = db
        self.settings = settings
        self.model_client = model_client
        self.clock = clock

    def steps(self) -> list[tuple[str, int, StepFn]]:
        return [
            ("extract_invoice", self.VERSIONS["extract_invoice"], self.extract),
            ("check_invoice", self.VERSIONS["check_invoice"], self.check),
            ("persist_invoice", self.VERSIONS["persist_invoice"], self.persist),
        ]

    @staticmethod
    def _document_id(state: dict[str, Any]) -> uuid.UUID:
        return uuid.UUID(state["input"]["documentId"])

    def extract(self, state: dict[str, Any]) -> dict[str, Any]:
        document_id = self._document_id(state)
        with self.db.transaction(DbContext.system()) as conn:
            pages = documents_service.load_pages(conn, document_id)
        inputs = extract_invoice_inputs(pages, max_chars=self.settings.extraction_max_chars)
        job_id = state["input"].get("jobId")
        result = self.model_client.complete(
            load_prompt(*EXTRACT_PROMPT),
            inputs.variables,
            inputs.documents,
            job_id=uuid.UUID(job_id) if job_id else None,
        )
        return {
            "data": result.data,
            "modelId": result.model_id,
            "promptVersion": f"{result.prompt_name}.{result.prompt_version}",
            "inputHash": result.input_hash,
            "truncated": inputs.truncated,
        }

    def check(self, state: dict[str, Any]) -> dict[str, Any]:
        """Arithmetic checks, and each evidence quote verified on its page (with bbox)."""
        document_id = self._document_id(state)
        with self.db.transaction(DbContext.system()) as conn:
            document = documents_service.load_extracted(conn, document_id)
        data = state["extract_invoice"]["data"]
        invoice = from_model(data)
        checks = [c.to_json() for c in run_checks(invoice)]
        sources: dict[str, Any] = {}
        for item in invoice.evidence:
            quote = str(item.get("quote") or "").strip()
            name = str(item.get("field"))
            if not quote or name in sources:
                continue
            match = find_quote(document, quote, page_hint=item.get("page"))
            if match is None:
                sources[name] = {"verified": False, "quote": quote, "page": item.get("page")}
                continue
            page = document.page(match.page_number)
            sources[name] = {
                "verified": True,
                "quote": quote,
                "page": match.page_number,
                "bbox": {
                    **match.bbox.to_json(),
                    "lines": [b.to_json() for b in match.line_boxes],
                    "pageWidth": round(page.width, 2),
                    "pageHeight": round(page.height, 2),
                },
            }
        flags = []
        for name in KEY_EVIDENCE:
            if not sources.get(name, {}).get("verified"):
                flags.append(f"unverified_{name}")
        total_source = sources.get("total", {})
        if total_source.get("verified") and not amount_in_quote(
            invoice.total, total_source.get("quote")
        ):
            flags.append("total_not_in_quote")
        if state["extract_invoice"].get("truncated"):
            flags.append("truncated")
        return {"checks": checks, "sources": sources, "flags": flags}

    def persist(self, state: dict[str, Any]) -> dict[str, Any]:
        document_id = self._document_id(state)
        extract = state["extract_invoice"]
        checked = state["check_invoice"]
        invoice = from_model(extract["data"])
        now = self.clock.now()
        with self.db.transaction(DbContext.system()) as conn:
            existing = repo.invoice_for_document(conn, document_id)
            if existing is not None:  # persisted by an earlier attempt
                row = repo.get_invoice(conn, existing)
                if row is None:
                    raise NotFound("invoice not found", code="invoice.not_found")
                return {
                    "invoiceId": str(existing),
                    "status": row["status"],
                    "allocate": row["document_kind"] in ALLOCATABLE_KINDS
                    and row["status"] in ("ready", "needs_review"),
                    "created": False,
                }
            document = documents_service.get_document(conn, document_id)
            resolution = vendors_service.resolve_vendor(
                conn,
                invoice.vendor_name,
                source_type="invoice",
                source_id=document_id,
                clock=self.clock,
            )
            vendor_key = (
                str(resolution.vendor_id)
                if resolution.vendor_id and resolution.status == "confirmed"
                else vendors_service.normalize_name(invoice.vendor_name) or "unknown"
            )
            flags = list(checked["flags"])
            failed = [c["name"] for c in checked["checks"] if not c["ok"]]
            status, reason = "ready", "invoice_extracted"
            duplicate_of = None
            if invoice.document_kind in EXCLUDED_KINDS:
                status, reason = "excluded", f"{invoice.document_kind}_not_payable"
            elif invoice.invoice_number:
                repo.lock_duplicate_key(
                    conn, document.department_id, vendor_key, invoice.invoice_number
                )
                duplicate_of = repo.find_duplicate(
                    conn, document.department_id, vendor_key, invoice.invoice_number
                )
                if duplicate_of is not None:
                    status, reason = "duplicate", "same_vendor_and_number"
            if status == "ready" and (failed or flags):
                status, reason = "needs_review", ",".join(failed + flags)[:200]
            contract_id = contracts_service.contract_for_number(
                conn, document.department_id, invoice.contract_reference
            )
            if invoice.contract_reference and contract_id is None:
                flags.append("contract_not_found")
            net = invoice.net_amount
            invoice_id = repo.insert_invoice(
                conn,
                {
                    "document_id": document_id,
                    "department_id": document.department_id,
                    "document_kind": invoice.document_kind,
                    "status": status,
                    "status_reason": reason,
                    "vendor_name": invoice.vendor_name,
                    "vendor_key": vendor_key,
                    "vendor_id": resolution.vendor_id,
                    "vendor_match": resolution.status,
                    "vendor_score": resolution.score,
                    "invoice_number": invoice.invoice_number,
                    "invoice_date": invoice.invoice_date,
                    "due_date": invoice.due_date,
                    "currency": invoice.currency,
                    "subtotal": invoice.subtotal,
                    "discount": invoice.discount,
                    "tax": invoice.tax,
                    "total": invoice.total,
                    "net_amount": net,
                    "project_code": invoice.project_code,
                    "contract_reference": invoice.contract_reference,
                    "contract_id": contract_id,
                    "fiscal_year": fiscal_year(
                        invoice.invoice_date, self.settings.fiscal_year_start_month
                    ),
                    "checks": checked["checks"],
                    "flags": sorted(set(flags)),
                    "sources": checked["sources"],
                    "duplicate_of": duplicate_of,
                    "model_id": extract["modelId"],
                    "prompt_version": extract["promptVersion"],
                    "input_hash": extract["inputHash"],
                },
                now,
            )
            for line in invoice.lines:
                repo.insert_line(
                    conn,
                    invoice_id,
                    document.department_id,
                    {
                        "line_no": line.line_no,
                        "description": line.description,
                        "quantity": line.quantity,
                        "unit_price": line.unit_price,
                        "amount": line.amount,
                        "check_ok": line.check_ok,
                    },
                    now,
                )
            documents_service.mark_document(
                conn,
                document_id,
                status="needs_review" if status == "needs_review" else "processed",
                reason=f"invoice_{status}",
                clock=self.clock,
            )
            write_audit(
                conn,
                actor_user_id=None,
                action="invoice.extracted",
                entity_type="invoice",
                entity_id=invoice_id,
                department_id=document.department_id,
                after={
                    "documentId": str(document_id),
                    "kind": invoice.document_kind,
                    "status": status,
                    "reason": reason,
                    "vendorMatch": resolution.status,
                    "duplicateOf": str(duplicate_of) if duplicate_of else None,
                    "modelId": extract["modelId"],
                    "promptVersion": extract["promptVersion"],
                },
                occurred_at=now,
            )
        return {
            "invoiceId": str(invoice_id),
            "status": status,
            "allocate": invoice.document_kind in ALLOCATABLE_KINDS
            and status in ("ready", "needs_review"),
            "created": True,
        }


__all__ = [
    "Invoice",
    "InvoiceFilters",
    "InvoiceLine",
    "InvoiceSteps",
    "VendorSpend",
    "archive_for_document",
    "find_invoice",
    "get_invoice",
    "invoice_for_document",
    "invoice_lines",
    "invoices_by_id",
    "list_invoices",
    "spend_by_vendor",
    "status_counts",
]


def archive_for_document(
    conn: Connection, document_id: uuid.UUID, now: datetime, actor: uuid.UUID | None = None
) -> list[uuid.UUID]:
    """Archive the invoice read from a document. Ledger postings stay (budgets keep the spend)."""
    return repo.archive_by_document(conn, document_id, actor, now)
