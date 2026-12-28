"""Contracts API: list with filters and cursor pagination, detail, fields with provenance, field
edits and confirmations with If-Match, clauses, version timeline, history and the review queue."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Path, Query
from fastapi.responses import Response
from pydantic import Field

from ledgerlens.core.authz import require_permission
from ledgerlens.core.errors import BadRequest
from ledgerlens.core.time import system_clock
from ledgerlens.core.web import (
    MAX_PAGE_LIMIT,
    ApiModel,
    MoneyModel,
    UoW,
    decode_cursor,
    encode_cursor,
)
from ledgerlens.modules.contracts import service as contracts

router = APIRouter(prefix="/api/v1", tags=["contracts"])

FieldName = Annotated[str, Path(pattern=r"^[a-z_]{2,40}$")]
FieldValue = bool | int | str | MoneyModel | None
SortField = Literal["title", "vendor", "annualValue", "endDate", "renewalDate", "updatedAt"]


class BoxOut(ApiModel):
    x0: float
    top: float
    x1: float
    bottom: float


class SourceBoxOut(BoxOut):
    lines: list[BoxOut] = Field(default_factory=list)
    page_width: float | None = None
    page_height: float | None = None


class ContractOut(ApiModel):
    id: uuid.UUID
    document_id: uuid.UUID
    department_id: uuid.UUID
    department_code: str
    department_name: str
    filename: str
    page_count: int | None
    family_id: uuid.UUID
    version_no: int
    version_count: int
    is_head: bool
    status: str = Field(description="in_review, ready or superseded")
    term_status: str = Field(description="active, expiring, expired or unknown (today)")
    title: str | None
    contract_number: str | None
    contract_type: str | None
    document_kind: str | None
    vendor_name: str | None
    customer_name: str | None
    effective_date: date | None
    end_date: date | None
    renewal_date: date | None
    notice_deadline: date | None
    auto_renew: bool | None
    renewal_term_months: int | None
    notice_period_days: int | None
    annual_value: MoneyModel | None
    payment_terms_days: int | None
    governing_law: str | None
    min_confidence: float | None
    review_count: int
    model_id: str | None
    prompt_version: str | None
    extraction_schema_version: str
    created_at: datetime
    updated_at: datetime


class ContractList(ApiModel):
    items: list[ContractOut]
    next_cursor: str | None


class InheritedOut(ApiModel):
    contract_id: uuid.UUID
    version_no: int
    value: FieldValue


class FieldOut(ApiModel):
    id: uuid.UUID
    contract_id: uuid.UUID
    name: str
    label: str
    value_type: str
    key: bool
    value: FieldValue
    page: int | None
    quote: str | None
    bbox: SourceBoxOut | None
    confidence: float
    confidence_factors: dict[str, Any]
    model_id: str | None
    prompt_version: str | None
    input_hash: str | None
    source: str = Field(description="ai or manual")
    status: str = Field(description="verified, needs_review, not_found, edited or confirmed")
    review_reasons: list[str]
    proposed_value: str | None
    proposed_page: int | None
    proposed_quote: str | None
    inherited: InheritedOut | None
    updated_at: datetime
    etag: str


class FieldList(ApiModel):
    items: list[FieldOut]


class FieldUpdate(ApiModel):
    value: FieldValue = Field(description="Typed value for the field; null clears it")
    page: int | None = Field(default=None, ge=1)
    quote: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=1000)


class ClauseOut(ApiModel):
    id: uuid.UUID
    clause_type: str
    title: str
    summary: str
    page: int | None
    quote: str | None
    bbox: SourceBoxOut | None
    verified: bool
    model_id: str | None
    prompt_version: str | None


class ClauseList(ApiModel):
    items: list[ClauseOut]


class VersionList(ApiModel):
    items: list[ContractOut]


class HistoryEntryOut(ApiModel):
    id: uuid.UUID
    occurred_at: datetime
    action: str
    actor_id: uuid.UUID | None
    actor_name: str | None
    before: Any
    after: Any
    request_id: str | None


class HistoryList(ApiModel):
    items: list[HistoryEntryOut]


class ReviewItemOut(ApiModel):
    field: FieldOut
    contract_id: uuid.UUID
    contract_title: str | None
    vendor_name: str | None
    version_no: int
    document_id: uuid.UUID
    department_id: uuid.UUID
    department_name: str
    filename: str
    created_at: datetime


class ReviewList(ApiModel):
    items: list[ReviewItemOut]
    next_cursor: str | None
    total: int


def _money(value: dict[str, str] | None) -> MoneyModel | None:
    return MoneyModel(amount=value["amount"], currency=value["currency"]) if value else None


def contract_out(c: contracts.ContractSummary) -> ContractOut:
    return ContractOut(
        id=c.id,
        document_id=c.document_id,
        department_id=c.department_id,
        department_code=c.department_code,
        department_name=c.department_name,
        filename=c.filename,
        page_count=c.page_count,
        family_id=c.family_id,
        version_no=c.version_no,
        version_count=c.version_count,
        is_head=c.is_head,
        status=c.status,
        term_status=c.term_status,
        title=c.title,
        contract_number=c.contract_number,
        contract_type=c.contract_type,
        document_kind=c.document_kind,
        vendor_name=c.vendor_name,
        customer_name=c.customer_name,
        effective_date=c.effective_date,
        end_date=c.end_date,
        renewal_date=c.renewal_date,
        notice_deadline=c.notice_deadline,
        auto_renew=c.auto_renew,
        renewal_term_months=c.renewal_term_months,
        notice_period_days=c.notice_period_days,
        annual_value=_money(c.annual_value),
        payment_terms_days=c.payment_terms_days,
        governing_law=c.governing_law,
        min_confidence=float(c.min_confidence) if c.min_confidence is not None else None,
        review_count=c.review_count,
        model_id=c.model_id,
        prompt_version=c.prompt_version,
        extraction_schema_version=c.extraction_schema_version,
        created_at=c.created_at,
        updated_at=c.updated_at,
    )


def _value_out(value_type: str, value: Any) -> FieldValue:
    if value is None:
        return None
    if value_type == "money" and isinstance(value, dict):
        return MoneyModel(amount=value["amount"], currency=value["currency"])
    if isinstance(value, bool | int | str):
        return value
    return str(value)


def _bbox(value: dict[str, Any] | None) -> SourceBoxOut | None:
    return SourceBoxOut.model_validate(value) if value else None


def field_out(f: contracts.ContractField) -> FieldOut:
    proposed = f.proposed_value
    return FieldOut(
        id=f.id,
        contract_id=f.contract_id,
        name=f.name,
        label=f.label,
        value_type=f.value_type,
        key=f.key,
        value=_value_out(f.value_type, f.value),
        page=f.page,
        quote=f.quote,
        bbox=_bbox(f.bbox),
        confidence=float(f.confidence),
        confidence_factors=f.confidence_factors,
        model_id=f.model_id,
        prompt_version=f.prompt_version,
        input_hash=f.input_hash,
        source=f.source,
        status=f.status,
        review_reasons=f.review_reasons,
        proposed_value=str(proposed) if proposed is not None else None,
        proposed_page=f.proposed_page,
        proposed_quote=f.proposed_quote,
        inherited=(
            InheritedOut(
                contract_id=f.inherited.contract_id,
                version_no=f.inherited.version_no,
                value=_value_out(f.value_type, f.inherited.value),
            )
            if f.inherited
            else None
        ),
        updated_at=f.updated_at,
        etag=f.etag,
    )


def _today() -> date:
    return system_clock.now().date()


# --------------------------------------------------------------------------- contracts


@router.get(
    "/contracts",
    dependencies=[require_permission("contracts:read")],
    summary="List contracts (latest version of each family, effective values)",
)
def list_contracts(
    uow: UoW,
    q: Annotated[str | None, Query(max_length=200)] = None,
    vendor: Annotated[str | None, Query(max_length=200)] = None,
    contract_type: Annotated[
        Literal["saas", "services", "licence", "maintenance", "lease", "other"] | None,
        Query(alias="contractType"),
    ] = None,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    term_status: Annotated[
        Literal["active", "expiring", "expired", "unknown"] | None, Query(alias="termStatus")
    ] = None,
    review_status: Annotated[
        Literal["in_review", "ready"] | None, Query(alias="reviewStatus")
    ] = None,
    renewal_within_days: Annotated[
        int | None, Query(alias="renewalWithinDays", ge=0, le=3650)
    ] = None,
    sort: SortField = "renewalDate",
    order: Literal["asc", "desc"] = "asc",
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> ContractList:
    position = decode_cursor(cursor)
    after = None
    if position is not None:
        if position.get("s") != sort or position.get("o") != order:
            raise BadRequest(
                "the cursor belongs to another sort order", code="pagination.invalid_cursor"
            )
        try:
            after = (str(position["k"]), uuid.UUID(position["id"]))
        except (KeyError, ValueError) as exc:
            raise BadRequest("invalid cursor", code="pagination.invalid_cursor") from exc
    items, next_position = contracts.list_contracts(
        uow.conn,
        contracts.ContractFilters(
            q=q,
            vendor=vendor,
            contract_type=contract_type,
            department_id=department_id,
            term_status=term_status,
            review_status=review_status,
            renewal_within_days=renewal_within_days,
        ),
        sort=sort,
        descending=order == "desc",
        after=after,
        limit=limit,
        today=_today(),
    )
    next_cursor = (
        encode_cursor({"k": next_position[0], "id": str(next_position[1]), "s": sort, "o": order})
        if next_position
        else None
    )
    return ContractList(items=[contract_out(c) for c in items], next_cursor=next_cursor)


@router.get(
    "/contracts/{contract_id}",
    dependencies=[require_permission("contracts:read")],
    summary="Get one contract version with its effective values",
)
def get_contract(contract_id: uuid.UUID, uow: UoW, response: Response) -> ContractOut:
    contract = contracts.get_contract(uow.conn, contract_id, _today())
    response.headers["ETag"] = contract.etag
    return contract_out(contract)


@router.get(
    "/contracts/{contract_id}/fields",
    dependencies=[require_permission("contracts:read")],
    summary="Extracted fields with page, quote, bounding box, confidence and source",
)
def list_fields(contract_id: uuid.UUID, uow: UoW) -> FieldList:
    return FieldList(
        items=[field_out(f) for f in contracts.fields(uow.conn, contract_id, _today())]
    )


@router.patch(
    "/contracts/{contract_id}/fields/{field_name}",
    dependencies=[require_permission("contracts:edit")],
    summary="Correct a field value (If-Match required; 412 when changed by someone else)",
    responses={
        412: {"description": "Changed by someone else"},
        428: {"description": "If-Match missing"},
    },
)
def update_field(
    contract_id: uuid.UUID,
    field_name: FieldName,
    body: FieldUpdate,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> FieldOut:
    value: Any = body.value.model_dump() if isinstance(body.value, MoneyModel) else body.value
    updated = contracts.update_field(
        uow,
        contract_id,
        field_name,
        if_match=if_match,
        value=value,
        page=body.page,
        quote=body.quote,
        reason=body.reason,
    )
    response.headers["ETag"] = updated.etag
    return field_out(updated)


@router.post(
    "/contracts/{contract_id}/fields/{field_name}/confirmations",
    dependencies=[require_permission("contracts:edit")],
    summary="Confirm a field value and its source (If-Match required)",
    responses={
        412: {"description": "Changed by someone else"},
        428: {"description": "If-Match missing"},
    },
)
def confirm_field(
    contract_id: uuid.UUID,
    field_name: FieldName,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> FieldOut:
    confirmed = contracts.confirm_field(uow, contract_id, field_name, if_match=if_match)
    response.headers["ETag"] = confirmed.etag
    return field_out(confirmed)


@router.get(
    "/contracts/{contract_id}/clauses",
    dependencies=[require_permission("contracts:read")],
    summary="Notable clauses with their source",
)
def list_clauses(contract_id: uuid.UUID, uow: UoW) -> ClauseList:
    rows = contracts.clauses(uow.conn, contract_id, _today())
    return ClauseList(
        items=[
            ClauseOut(
                id=r["id"],
                clause_type=r["clause_type"],
                title=r["title"],
                summary=r["summary"],
                page=r["page"],
                quote=r["quote"],
                bbox=_bbox(r["bbox"]),
                verified=r["verified"],
                model_id=r["model_id"],
                prompt_version=r["prompt_version"],
            )
            for r in rows
        ]
    )


@router.get(
    "/contracts/{contract_id}/versions",
    dependencies=[require_permission("contracts:read")],
    summary="Version timeline of the contract family",
)
def list_versions(contract_id: uuid.UUID, uow: UoW) -> VersionList:
    return VersionList(
        items=[contract_out(c) for c in contracts.versions(uow.conn, contract_id, _today())]
    )


@router.get(
    "/contracts/{contract_id}/history",
    dependencies=[require_permission("contracts:read")],
    summary="Audit history of the contract (extraction, edits, confirmations)",
)
def list_history(contract_id: uuid.UUID, uow: UoW) -> HistoryList:
    entries = contracts.history(uow.conn, contract_id, _today())
    return HistoryList(
        items=[
            HistoryEntryOut(
                id=e.id,
                occurred_at=e.occurred_at,
                action=e.action,
                actor_id=e.actor_user_id,
                actor_name=e.actor_name,
                before=e.before,
                after=e.after,
                request_id=e.request_id,
            )
            for e in entries
        ]
    )


# --------------------------------------------------------------------------- summaries


class SummaryLineOut(ApiModel):
    text: str
    page: int | None
    quote: str | None
    verified: bool = Field(description="The quote was found on the page (faithfulness check)")
    bbox: SourceBoxOut | None


class SummarySectionOut(ApiModel):
    key: str
    label: str
    lines: list[SummaryLineOut]


class SummaryOut(ApiModel):
    id: uuid.UUID
    contract_id: uuid.UUID
    status: str = Field(description="ready, or needs_review when too few quotes were verified")
    source: str = Field(description="model, or offline (built from verified values)")
    sections: list[SummarySectionOut]
    faithfulness: float | None
    verified_lines: int
    total_lines: int
    truncated: bool
    model_id: str | None
    prompt_version: str | None
    generated_at: datetime


class SummaryRequested(ApiModel):
    job_id: uuid.UUID


@router.get(
    "/contracts/{contract_id}/summary",
    dependencies=[require_permission("contracts:read")],
    summary="The latest page-cited summary of the contract",
    responses={404: {"description": "No summary yet"}},
)
def get_summary(contract_id: uuid.UUID, uow: UoW) -> SummaryOut:
    s = contracts.latest_summary(uow.conn, contract_id, _today())
    return SummaryOut(
        id=s.id,
        contract_id=s.contract_id,
        status=s.status,
        source=s.source,
        sections=[SummarySectionOut.model_validate(x) for x in s.sections],
        faithfulness=float(s.faithfulness) if s.faithfulness is not None else None,
        verified_lines=s.verified_lines,
        total_lines=s.total_lines,
        truncated=s.truncated,
        model_id=s.model_id,
        prompt_version=s.prompt_version,
        generated_at=s.generated_at,
    )


@router.post(
    "/contracts/{contract_id}/summaries",
    status_code=202,
    dependencies=[require_permission("contracts:summarize")],
    summary="Generate a new summary (runs in a job)",
)
def request_summary(contract_id: uuid.UUID, uow: UoW, response: Response) -> SummaryRequested:
    job_id = contracts.request_summary(uow, contract_id)
    response.headers["Location"] = f"/api/v1/jobs/{job_id}"
    return SummaryRequested(job_id=job_id)


# --------------------------------------------------------------------------- review queue


@router.get(
    "/review-queue",
    dependencies=[require_permission("review:read")],
    summary="Extracted values waiting for review, lowest confidence first",
)
def review_queue(
    uow: UoW,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    field: Annotated[str | None, Query(pattern=r"^[a-z_]{2,40}$")] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> ReviewList:
    position = decode_cursor(cursor)
    after = None
    if position is not None:
        try:
            after = (str(Decimal(str(position["k"]))), uuid.UUID(position["id"]))
        except (KeyError, ValueError, ArithmeticError) as exc:
            raise BadRequest("invalid cursor", code="pagination.invalid_cursor") from exc
    items, next_position = contracts.review_queue(
        uow.conn, department_id=department_id, field_name=field, q=q, after=after, limit=limit
    )
    return ReviewList(
        items=[
            ReviewItemOut(
                field=field_out(i.field),
                contract_id=i.field.contract_id,
                contract_title=i.contract_title,
                vendor_name=i.vendor_name,
                version_no=i.version_no,
                document_id=i.document_id,
                department_id=i.department_id,
                department_name=i.department_name,
                filename=i.filename,
                created_at=i.created_at,
            )
            for i in items
        ],
        next_cursor=(
            encode_cursor({"k": next_position[0], "id": str(next_position[1])})
            if next_position
            else None
        ),
        total=contracts.review_total(uow.conn),
    )
