"""Allocations API: the exceptions queue, allocation detail and ledger, the commands
(confirmations, rejections, reassignments, splits, reversals, bulk confirmations) and budget
balances computed from the ledger."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import Field

from ledgerlens.core.authz import require_permission
from ledgerlens.core.time import system_clock
from ledgerlens.core.web import (
    MAX_PAGE_LIMIT,
    ApiModel,
    MoneyModel,
    OpenApiModel,
    UoW,
    decode_position,
    encode_position,
)
from ledgerlens.modules.allocations import service as allocations
from ledgerlens.modules.allocations.domain.burn import CSV_COLUMNS
from ledgerlens.modules.budget import service as budget_service

router = APIRouter(prefix="/api/v1", tags=["allocations"])

COMMAND_RESPONSES: dict[int | str, dict[str, Any]] = {
    409: {"description": "Not allowed in the current status"},
    412: {"description": "Changed by someone else"},
    422: {"description": "Invalid, or over budget without a reason"},
    428: {"description": "If-Match missing"},
}
AMOUNT = r"^-?\d{1,15}(\.\d{1,4})?$"


def _money(amount: Decimal, currency: str) -> MoneyModel:
    return MoneyModel(amount=f"{amount:.4f}", currency=currency)


class CandidateOut(ApiModel):
    ref: str
    budget_line_id: uuid.UUID
    line_key: str
    cost_centre: str
    project_code: str
    vendor_name: str | None
    description: str
    budget: MoneyModel
    spent: MoneyModel
    remaining: MoneyModel
    score: float | None
    project_match: bool
    vendor_match: bool
    reason: str | None
    active: bool


class PostingOut(ApiModel):
    id: uuid.UUID
    budget_line_id: uuid.UUID
    line_key: str
    amount: MoneyModel
    posted_at: datetime
    posted_by_name: str | None
    method: str


class InvoiceSummaryOut(OpenApiModel):
    invoice_number: str | None = None
    vendor_name: str | None = None
    printed_vendor_name: str | None = None
    invoice_date: str | None = None
    project_code: str | None = None
    document_kind: str | None = None
    document_id: str | None = None
    vendor_match: str | None = None
    lines: list[str] = Field(default_factory=list)


class AllocationOut(ApiModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    department_id: uuid.UUID
    department_name: str
    status: str = Field(description="open, confirmed or rejected")
    amount: MoneyModel = Field(description="Net amount (negative for credit notes)")
    fiscal_year: str | None
    vendor_id: uuid.UUID | None
    invoice: InvoiceSummaryOut
    proposed_line_id: uuid.UUID | None
    candidates: list[CandidateOut]
    confidence: float
    confidence_factors: dict[str, Any]
    method: str = Field(description="rule, model, heuristic or none")
    exception_reasons: list[str]
    model_id: str | None
    prompt_version: str | None
    decision: str | None = Field(description="auto or user")
    decided_by: uuid.UUID | None
    decided_by_name: str | None
    decided_at: datetime | None
    reason: str | None
    postings: list[PostingOut]
    created_at: datetime
    updated_at: datetime
    etag: str


class AllocationList(ApiModel):
    items: list[AllocationOut]
    next_cursor: str | None
    reasons: dict[str, int]


class ConfirmIn(ApiModel):
    budget_line_id: uuid.UUID | None = Field(
        default=None, description="Another candidate line; default the proposed line"
    )
    reason: str | None = Field(default=None, max_length=1000)


class ReasonIn(ApiModel):
    reason: str = Field(min_length=1, max_length=1000)


class ReassignIn(ApiModel):
    budget_line_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=1000)


class SplitPartIn(ApiModel):
    budget_line_id: uuid.UUID
    amount: str = Field(pattern=AMOUNT)


class SplitIn(ApiModel):
    parts: list[SplitPartIn] = Field(min_length=2, max_length=20)
    reason: str | None = Field(default=None, max_length=1000)


class BulkItemIn(ApiModel):
    allocation_id: uuid.UUID
    etag: str = Field(min_length=1, max_length=200, description="ETag the user saw (If-Match)")
    budget_line_id: uuid.UUID | None = None
    reason: str | None = Field(default=None, max_length=1000)


class BulkConfirmIn(ApiModel):
    items: list[BulkItemIn] = Field(min_length=1, max_length=500)


class BulkResultOut(ApiModel):
    index: int
    status: int
    id: uuid.UUID | None = None
    etag: str | None = None
    problem: dict[str, Any] | None = None


class BulkOut(ApiModel):
    results: list[BulkResultOut]


class LedgerEntryOut(ApiModel):
    id: uuid.UUID
    allocation_id: uuid.UUID
    invoice_id: uuid.UUID
    budget_line_id: uuid.UUID
    line_key: str
    entry_no: int
    entry_type: str = Field(description="posting or reversal")
    amount: MoneyModel
    reverses_entry_id: uuid.UUID | None
    method: str
    reason: str | None
    posted_by: uuid.UUID | None
    posted_by_name: str | None
    posted_at: datetime


class LedgerList(ApiModel):
    items: list[LedgerEntryOut]
    next_cursor: str | None


class BalanceOut(ApiModel):
    budget_line_id: uuid.UUID
    line_key: str
    department_id: uuid.UUID
    department_code: str
    department_name: str
    fiscal_year: str
    cost_centre: str
    project_code: str
    vendor_name: str | None
    description: str
    version_no: int
    budget: MoneyModel
    spent: MoneyModel
    remaining: MoneyModel
    burn_percent: float
    postings: int


class BalanceList(ApiModel):
    items: list[BalanceOut]
    next_cursor: str | None


class BurnOut(ApiModel):
    department_id: uuid.UUID
    department_code: str
    department_name: str
    budget: MoneyModel
    spent: MoneyModel
    remaining: MoneyModel
    burn_percent: float
    lines: int


class BurnList(ApiModel):
    fiscal_year: str
    fiscal_years: list[str]
    items: list[BurnOut]


def _percent(spent: Decimal, budget: Decimal) -> float:
    return round(float(spent / budget * 100), 1) if budget else 0.0


def allocation_out(a: allocations.Allocation) -> AllocationOut:
    return AllocationOut(
        id=a.id,
        invoice_id=a.invoice_id,
        department_id=a.department_id,
        department_name=a.department_name,
        status=a.status,
        amount=_money(a.amount, a.currency),
        fiscal_year=a.fiscal_year,
        vendor_id=a.vendor_id,
        invoice=InvoiceSummaryOut.model_validate(a.invoice_summary),
        proposed_line_id=a.proposed_line_id,
        candidates=[
            CandidateOut(
                ref=c.ref,
                budget_line_id=c.line_id,
                line_key=c.line_key,
                cost_centre=c.cost_centre,
                project_code=c.project_code,
                vendor_name=c.vendor_name,
                description=c.description,
                budget=_money(c.budget, c.currency),
                spent=_money(c.spent, c.currency),
                remaining=_money(c.remaining, c.currency),
                score=c.score,
                project_match=c.project_match,
                vendor_match=c.vendor_match,
                reason=c.reason,
                active=c.active,
            )
            for c in a.candidates
        ],
        confidence=float(a.confidence),
        confidence_factors=a.confidence_factors,
        method=a.method,
        exception_reasons=a.exception_reasons,
        model_id=a.model_id,
        prompt_version=a.prompt_version,
        decision=a.decision,
        decided_by=a.decided_by,
        decided_by_name=a.decided_by_name,
        decided_at=a.decided_at,
        reason=a.reason,
        postings=[
            PostingOut(
                id=p.id,
                budget_line_id=p.budget_line_id,
                line_key=p.line_key,
                amount=_money(p.amount, p.currency),
                posted_at=p.posted_at,
                posted_by_name=p.posted_by_name,
                method=p.method,
            )
            for p in a.postings
        ],
        created_at=a.created_at,
        updated_at=a.updated_at,
        etag=a.etag,
    )


def entry_out(e: allocations.LedgerEntry) -> LedgerEntryOut:
    return LedgerEntryOut(
        id=e.id,
        allocation_id=e.allocation_id,
        invoice_id=e.invoice_id,
        budget_line_id=e.budget_line_id,
        line_key=e.line_key,
        entry_no=e.entry_no,
        entry_type=e.entry_type,
        amount=_money(e.amount, e.currency),
        reverses_entry_id=e.reverses_entry_id,
        method=e.method,
        reason=e.reason,
        posted_by=e.posted_by,
        posted_by_name=e.posted_by_name,
        posted_at=e.posted_at,
    )


def balance_out(b: allocations.LineBalance) -> BalanceOut:
    line = b.line
    return BalanceOut(
        budget_line_id=line.id,
        line_key=line.line_key,
        department_id=line.department_id,
        department_code=line.department_code,
        department_name=line.department_name,
        fiscal_year=line.fiscal_year,
        cost_centre=line.cost_centre,
        project_code=line.project_code,
        vendor_name=line.vendor_name,
        description=line.description,
        version_no=line.version_no,
        budget=_money(line.amount, line.currency),
        spent=_money(b.spent, line.currency),
        remaining=_money(b.remaining, line.currency),
        burn_percent=_percent(b.spent, line.amount),
        postings=b.postings,
    )


def _respond(response: Response, allocation: allocations.Allocation) -> AllocationOut:
    response.headers["ETag"] = allocation.etag
    return allocation_out(allocation)


# --------------------------------------------------------------------------- queries


@router.get(
    "/allocation-exceptions",
    dependencies=[require_permission("exceptions:read")],
    summary="Invoices waiting for an allocation decision, lowest confidence first",
)
def list_exceptions(
    uow: UoW,
    reason: Annotated[str | None, Query(pattern=r"^[a-z_]{2,40}$")] = None,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> AllocationList:
    items, nxt = allocations.list_allocations(
        uow.conn,
        allocations.AllocationFilters(
            status="open", department_id=department_id, reason=reason, q=q
        ),
        after=decode_position(cursor),
        limit=limit,
    )
    return AllocationList(
        items=[allocation_out(a) for a in items],
        next_cursor=encode_position(nxt),
        reasons=allocations.exception_reason_counts(uow.conn),
    )


@router.get(
    "/allocations",
    dependencies=[require_permission("invoices:read")],
    summary="Allocations in your departments",
)
def list_allocations(
    uow: UoW,
    status: Literal["open", "confirmed", "rejected"] | None = None,
    invoice_id: Annotated[uuid.UUID | None, Query(alias="invoiceId")] = None,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> AllocationList:
    items, nxt = allocations.list_allocations(
        uow.conn,
        allocations.AllocationFilters(
            status=status, invoice_id=invoice_id, department_id=department_id
        ),
        after=decode_position(cursor),
        limit=limit,
    )
    return AllocationList(
        items=[allocation_out(a) for a in items],
        next_cursor=encode_position(nxt),
        reasons=allocations.exception_reason_counts(uow.conn),
    )


@router.get(
    "/allocations/{allocation_id}",
    dependencies=[require_permission("invoices:read")],
    summary="Get an allocation with its candidates and current postings",
)
def get_allocation(allocation_id: uuid.UUID, uow: UoW, response: Response) -> AllocationOut:
    return _respond(response, allocations.get_allocation(uow.conn, allocation_id))


@router.get(
    "/allocations/{allocation_id}/ledger-entries",
    dependencies=[require_permission("invoices:read")],
    summary="Every ledger row of the allocation (postings and reversals)",
)
def allocation_ledger(allocation_id: uuid.UUID, uow: UoW) -> LedgerList:
    return LedgerList(
        items=[entry_out(e) for e in allocations.ledger_entries(uow.conn, allocation_id)],
        next_cursor=None,
    )


@router.get(
    "/allocations/{allocation_id}/candidate-lines",
    dependencies=[require_permission("invoices:read")],
    summary="Budget lines this allocation can be moved to, with remaining balance",
)
def candidate_lines(
    allocation_id: uuid.UUID,
    uow: UoW,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> BalanceList:
    items = allocations.candidate_lines_for(uow.conn, allocation_id, q=q)
    return BalanceList(items=[balance_out(b) for b in items], next_cursor=None)


# --------------------------------------------------------------------------- commands


@router.post(
    "/allocations/{allocation_id}/confirmations",
    dependencies=[require_permission("allocations:confirm")],
    summary="Confirm the allocation (If-Match, Idempotency-Key; idempotent when confirmed)",
    responses=COMMAND_RESPONSES,
)
def confirm(
    allocation_id: uuid.UUID,
    body: ConfirmIn,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> AllocationOut:
    return _respond(
        response,
        allocations.confirm(
            uow,
            allocation_id,
            if_match=if_match,
            budget_line_id=body.budget_line_id,
            reason=body.reason,
        ),
    )


@router.post(
    "/allocations/{allocation_id}/rejections",
    dependencies=[require_permission("allocations:confirm")],
    summary="Reject the allocation with a reason",
    responses=COMMAND_RESPONSES,
)
def reject(
    allocation_id: uuid.UUID,
    body: ReasonIn,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> AllocationOut:
    return _respond(
        response, allocations.reject(uow, allocation_id, if_match=if_match, reason=body.reason)
    )


@router.post(
    "/allocations/{allocation_id}/reassignments",
    dependencies=[require_permission("allocations:confirm")],
    summary="Move the allocation to another budget line (reverses and reposts)",
    responses=COMMAND_RESPONSES,
)
def reassign(
    allocation_id: uuid.UUID,
    body: ReassignIn,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> AllocationOut:
    return _respond(
        response,
        allocations.reassign(
            uow,
            allocation_id,
            if_match=if_match,
            budget_line_id=body.budget_line_id,
            reason=body.reason,
        ),
    )


@router.post(
    "/allocations/{allocation_id}/splits",
    dependencies=[require_permission("allocations:confirm")],
    summary="Split the allocation across budget lines (parts add up to the amount)",
    responses=COMMAND_RESPONSES,
)
def split(
    allocation_id: uuid.UUID,
    body: SplitIn,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> AllocationOut:
    return _respond(
        response,
        allocations.split(
            uow,
            allocation_id,
            if_match=if_match,
            parts=[allocations.SplitPart(p.budget_line_id, Decimal(p.amount)) for p in body.parts],
            reason=body.reason,
        ),
    )


@router.post(
    "/allocations/{allocation_id}/reversals",
    dependencies=[require_permission("allocations:confirm")],
    summary="Reverse every posting (reversal rows); the allocation returns to the exceptions",
    responses=COMMAND_RESPONSES,
)
def reverse(
    allocation_id: uuid.UUID,
    body: ReasonIn,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> AllocationOut:
    return _respond(
        response, allocations.reverse(uow, allocation_id, if_match=if_match, reason=body.reason)
    )


@router.post(
    "/allocations/bulk-confirmations",
    dependencies=[require_permission("allocations:confirm")],
    summary="Confirm up to 500 allocations; per-item results",
    responses={429: {"description": "Another bulk request is running"}},
)
def bulk_confirm(body: BulkConfirmIn, request: Request, uow: UoW) -> BulkOut:
    settings = request.app.state.settings
    outcome = allocations.bulk_confirm(
        uow,
        [
            allocations.BulkItem(i.allocation_id, i.etag, i.budget_line_id, i.reason)
            for i in body.items
        ],
        max_items=settings.bulk_max_items,
        max_concurrent=settings.bulk_max_concurrent,
    )
    return BulkOut(
        results=[
            BulkResultOut(
                index=r.index,
                status=r.status,
                id=r.allocation.id if r.allocation else None,
                etag=r.allocation.etag if r.allocation else None,
                problem=r.problem,
            )
            for r in outcome.results
        ]
    )


# --------------------------------------------------------------------------- balances


@router.get(
    "/budget-balances",
    dependencies=[require_permission("budget:read")],
    summary="Active budget lines with budget, spent and remaining (from the ledger only)",
)
def list_balances(
    uow: UoW,
    request: Request,
    fiscal_year: Annotated[str | None, Query(alias="fiscalYear", pattern=r"^FY\d{4}$")] = None,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    currency: Annotated[str | None, Query(pattern=r"^[A-Z]{3}$")] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> BalanceList:
    lines, nxt = budget_service.list_lines(
        uow.conn,
        active_only=True,
        fiscal_year=fiscal_year,
        department_id=department_id,
        currency=currency,
        q=q,
        after=decode_position(cursor),
        limit=limit,
    )
    return BalanceList(
        items=[balance_out(b) for b in allocations.balances(uow.conn, lines)],
        next_cursor=encode_position(nxt),
    )


@router.get(
    "/budget-balances/ledger-entries",
    dependencies=[require_permission("budget:read")],
    summary="Ledger rows of one budget line, newest first",
)
def line_ledger(
    uow: UoW,
    line_key: Annotated[str, Query(alias="lineKey", min_length=5, max_length=300)],
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> LedgerList:
    items, nxt = allocations.line_entries(
        uow.conn, line_key, after=decode_position(cursor), limit=limit
    )
    return LedgerList(items=[entry_out(e) for e in items], next_cursor=encode_position(nxt))


@router.get(
    "/budget-burn",
    dependencies=[require_permission("budget:read")],
    summary="Budget, spent and remaining per department and currency for a fiscal year",
)
def budget_burn(
    uow: UoW,
    request: Request,
    fiscal_year: Annotated[str | None, Query(alias="fiscalYear", pattern=r"^FY\d{4}$")] = None,
) -> BurnList:
    settings = request.app.state.settings
    years = budget_service.fiscal_years(uow.conn)
    current = allocations.current_fiscal_year(
        system_clock.now().date(), settings.fiscal_year_start_month
    )
    year = fiscal_year or (current if current in years or not years else years[0])
    return BurnList(
        fiscal_year=year,
        fiscal_years=years,
        items=[
            BurnOut(
                department_id=b.department_id,
                department_code=b.department_code,
                department_name=b.department_name,
                budget=_money(b.budget, b.currency),
                spent=_money(b.spent, b.currency),
                remaining=_money(b.remaining, b.currency),
                burn_percent=_percent(b.spent, b.budget),
                lines=b.lines,
            )
            for b in allocations.burn_by_department(uow.conn, year)
        ],
    )


@router.get(
    "/budget-burn/monthly-export",
    dependencies=[require_permission("budget:export")],
    summary="Monthly budget burn per line as CSV (streamed; only your departments; audited)",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def export_monthly_burn(
    uow: UoW,
    request: Request,
    fiscal_year: Annotated[str | None, Query(alias="fiscalYear", pattern=r"^FY\d{4}$")] = None,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
) -> StreamingResponse:
    settings = request.app.state.settings
    year = fiscal_year or allocations.current_fiscal_year(
        system_clock.now().date(), settings.fiscal_year_start_month
    )
    principal = uow.principal
    scope = "all" if principal.all_departments else [d.code for d in principal.departments]
    uow.audit(
        "budget.burn_exported",
        "budget_burn_export",
        None,
        department_id=department_id,
        after={"fiscalYear": year, "departmentId": department_id, "scope": scope},
    )
    uow.access(
        "budget.burn_exported",
        "budget_burn_export",
        None,
        department_id=department_id,
        details={"fiscalYear": year},
    )
    db = request.app.state.db
    start_month = settings.fiscal_year_start_month

    def rows() -> Iterator[str]:
        # A transaction of its own with the caller's RLS context: the request's unit of work
        # (with the audit row) has committed before the body streams.
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(CSV_COLUMNS)
        with db.transaction(principal.db_context()) as conn:
            for count, row in enumerate(
                allocations.monthly_burn_rows(
                    conn, year, start_month=start_month, department_id=department_id
                ),
                start=1,
            ):
                writer.writerow(row)
                if count % 200 == 0:
                    yield buffer.getvalue()
                    buffer.seek(0)
                    buffer.truncate()
        yield buffer.getvalue()

    return StreamingResponse(
        rows(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="monthly-burn-{year}.csv"',
            "Cache-Control": "no-store",
        },
    )
