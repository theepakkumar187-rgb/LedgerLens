"""Invoices API: list with filters and cursor pagination, and detail with lines, checks,
verified sources and the allocation."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import Field

from ledgerlens.core.authz import require_permission
from ledgerlens.core.web import (
    MAX_PAGE_LIMIT,
    ApiModel,
    MoneyModel,
    UoW,
    decode_position,
    encode_position,
)
from ledgerlens.modules.allocations import service as allocations
from ledgerlens.modules.invoices import service as invoices

router = APIRouter(prefix="/api/v1", tags=["invoices"])


class CheckOut(ApiModel):
    name: str
    ok: bool
    detail: str
    expected: str | None
    actual: str | None


class QuoteLineBoxOut(ApiModel):
    x0: float
    top: float
    x1: float
    bottom: float


class QuoteBoxOut(QuoteLineBoxOut):
    lines: list[QuoteLineBoxOut] = Field(default_factory=list)
    page_width: float | None = None
    page_height: float | None = None


class SourceOut(ApiModel):
    verified: bool
    quote: str
    page: int | None
    bbox: QuoteBoxOut | None = None


class AllocationBrief(ApiModel):
    id: uuid.UUID
    status: str
    confidence: float
    method: str
    exception_reasons: list[str]
    decision: str | None
    line_label: str | None = Field(description="Cost centre / project code of the posting")
    etag: str


class InvoiceOut(ApiModel):
    id: uuid.UUID
    document_id: uuid.UUID
    department_id: uuid.UUID
    department_code: str
    department_name: str
    filename: str
    page_count: int | None
    document_kind: str = Field(description="invoice, credit_note, quote or proforma")
    status: str = Field(description="ready, needs_review, duplicate or excluded")
    status_reason: str | None
    vendor_name: str | None = Field(description="As printed")
    vendor_id: uuid.UUID | None
    vendor_master_name: str | None
    vendor_match: str = Field(description="confirmed, proposed or unknown")
    vendor_score: float | None
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    subtotal: MoneyModel | None
    discount: MoneyModel | None
    tax: MoneyModel | None
    total: MoneyModel | None
    net_amount: MoneyModel | None
    project_code: str | None
    contract_reference: str | None
    contract_id: uuid.UUID | None
    fiscal_year: str | None
    flags: list[str]
    duplicate_of: uuid.UUID | None
    allocation: AllocationBrief | None
    created_at: datetime
    updated_at: datetime


class InvoiceList(ApiModel):
    items: list[InvoiceOut]
    next_cursor: str | None
    counts: dict[str, int]


class InvoiceLineOut(ApiModel):
    id: uuid.UUID
    line_no: int
    description: str
    quantity: str | None
    unit_price: MoneyModel | None
    amount: MoneyModel | None
    check_ok: bool


class InvoiceDetail(InvoiceOut):
    lines: list[InvoiceLineOut]
    checks: list[CheckOut]
    sources: dict[str, SourceOut]
    model_id: str | None
    prompt_version: str | None


def _m(invoice: invoices.Invoice, amount: Decimal | None) -> MoneyModel | None:
    value = invoice.money(amount)
    return MoneyModel(**value) if value else None


def _brief(a: allocations.Allocation | None) -> AllocationBrief | None:
    if a is None:
        return None
    label = None
    if a.postings:
        keys = [p.line_key.split("|") for p in a.postings]
        label = ", ".join(f"{k[2]} / {k[3]}" for k in keys if len(k) >= 4)
    elif a.proposed_line_id:
        chosen = next((c for c in a.candidates if c.line_id == a.proposed_line_id), None)
        label = f"{chosen.cost_centre} / {chosen.project_code}" if chosen else None
    return AllocationBrief(
        id=a.id,
        status=a.status,
        confidence=float(a.confidence),
        method=a.method,
        exception_reasons=a.exception_reasons,
        decision=a.decision,
        line_label=label,
        etag=a.etag,
    )


def _fields(i: invoices.Invoice, allocation: allocations.Allocation | None) -> dict[str, Any]:
    return {
        "id": i.id,
        "document_id": i.document_id,
        "department_id": i.department_id,
        "department_code": i.department_code,
        "department_name": i.department_name,
        "filename": i.filename,
        "page_count": i.page_count,
        "document_kind": i.document_kind,
        "status": i.status,
        "status_reason": i.status_reason,
        "vendor_name": i.vendor_name,
        "vendor_id": i.vendor_id,
        "vendor_master_name": i.vendor_master_name,
        "vendor_match": i.vendor_match,
        "vendor_score": i.vendor_score,
        "invoice_number": i.invoice_number,
        "invoice_date": i.invoice_date,
        "due_date": i.due_date,
        "subtotal": _m(i, i.subtotal),
        "discount": _m(i, i.discount),
        "tax": _m(i, i.tax),
        "total": _m(i, i.total),
        "net_amount": _m(i, i.net_amount),
        "project_code": i.project_code,
        "contract_reference": i.contract_reference,
        "contract_id": i.contract_id,
        "fiscal_year": i.fiscal_year,
        "flags": i.flags,
        "duplicate_of": i.duplicate_of,
        "allocation": _brief(allocation),
        "created_at": i.created_at,
        "updated_at": i.updated_at,
    }


@router.get(
    "/invoices",
    dependencies=[require_permission("invoices:read")],
    summary="Invoices in your departments, newest invoice date first",
)
def list_invoices(
    uow: UoW,
    q: Annotated[str | None, Query(max_length=200)] = None,
    status: Literal["ready", "needs_review", "duplicate", "excluded"] | None = None,
    document_kind: Annotated[
        Literal["invoice", "credit_note", "quote", "proforma"] | None,
        Query(alias="documentKind"),
    ] = None,
    vendor_id: Annotated[uuid.UUID | None, Query(alias="vendorId")] = None,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    fiscal_year: Annotated[str | None, Query(alias="fiscalYear", pattern=r"^FY\d{4}$")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> InvoiceList:
    items, nxt = invoices.list_invoices(
        uow.conn,
        invoices.InvoiceFilters(
            q=q,
            status=status,
            document_kind=document_kind,
            vendor_id=vendor_id,
            department_id=department_id,
            fiscal_year=fiscal_year,
        ),
        after=decode_position(cursor),
        limit=limit,
    )
    allocated = allocations.allocations_for_invoices(uow.conn, [i.id for i in items])
    return InvoiceList(
        items=[InvoiceOut.model_validate(_fields(i, allocated.get(i.id))) for i in items],
        next_cursor=encode_position(nxt),
        counts=invoices.status_counts(uow.conn),
    )


@router.get(
    "/invoices/{invoice_id}",
    dependencies=[require_permission("invoices:read")],
    summary="Invoice with lines, arithmetic checks, verified sources and allocation",
)
def get_invoice(invoice_id: uuid.UUID, uow: UoW, response: Response) -> InvoiceDetail:
    invoice = invoices.get_invoice(uow.conn, invoice_id)
    allocation = allocations.allocations_for_invoices(uow.conn, [invoice_id]).get(invoice_id)
    response.headers["ETag"] = invoice.etag
    uow.access("invoice.viewed", "invoice", invoice_id, department_id=invoice.department_id)
    return InvoiceDetail.model_validate(
        {
            **_fields(invoice, allocation),
            "lines": [
                InvoiceLineOut(
                    id=ln.id,
                    line_no=ln.line_no,
                    description=ln.description,
                    quantity=f"{ln.quantity.normalize():f}" if ln.quantity is not None else None,
                    unit_price=_m(invoice, ln.unit_price),
                    amount=_m(invoice, ln.amount),
                    check_ok=ln.check_ok,
                )
                for ln in invoices.invoice_lines(uow.conn, invoice_id)
            ],
            "checks": invoice.checks,
            "sources": invoice.sources,
            "model_id": invoice.model_id,
            "prompt_version": invoice.prompt_version,
        }
    )
