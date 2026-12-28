"""Vendors API: vendor master list and detail, vendor master import, match proposals and
merges."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Header, Query, UploadFile
from fastapi.responses import Response
from pydantic import Field

from ledgerlens.core.authz import require_permission
from ledgerlens.core.web import (
    MAX_PAGE_LIMIT,
    ApiModel,
    UoW,
    decode_position,
    encode_position,
)
from ledgerlens.modules.vendors import service as vendors

router = APIRouter(prefix="/api/v1", tags=["vendors"])

IF_MATCH_RESPONSES: dict[int | str, dict[str, Any]] = {
    412: {"description": "Changed by someone else"},
    428: {"description": "If-Match missing"},
}


class VendorOut(ApiModel):
    id: uuid.UUID
    name: str
    status: str = Field(description="active or merged")
    merged_into_id: uuid.UUID | None
    country: str | None
    tax_id: str | None
    source: str
    alias_count: int
    pending_proposals: int
    created_at: datetime
    updated_at: datetime
    etag: str


class VendorList(ApiModel):
    items: list[VendorOut]
    next_cursor: str | None


class AliasOut(ApiModel):
    id: uuid.UUID
    alias: str
    source: str
    created_at: datetime


class VendorDetail(VendorOut):
    aliases: list[AliasOut]


class VendorCreate(ApiModel):
    name: str = Field(min_length=1, max_length=300)
    country: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")
    tax_id: str | None = Field(default=None, max_length=50)
    aliases: list[str] = Field(default_factory=list, max_length=50)


class VendorImportResult(ApiModel):
    created: int
    existing: int
    aliases_added: int
    errors: list[dict[str, Any]]


class ProposalOut(ApiModel):
    id: uuid.UUID
    alias: str
    vendor_id: uuid.UUID | None = Field(description="Proposed vendor; null proposes a new vendor")
    vendor_name: str | None
    score: float
    status: str = Field(description="pending, accepted or rejected")
    source_type: str
    source_id: uuid.UUID | None
    occurrences: int
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    resolved_vendor_id: uuid.UUID | None
    created_at: datetime
    etag: str


class ProposalList(ApiModel):
    items: list[ProposalOut]
    next_cursor: str | None
    pending: int


class ProposalAccept(ApiModel):
    vendor_id: uuid.UUID | None = Field(
        default=None, description="Accept as an alias of this vendor instead of the proposed one"
    )


class MergeRequest(ApiModel):
    source_vendor_id: uuid.UUID


def vendor_out(v: vendors.Vendor) -> VendorOut:
    return VendorOut(
        id=v.id,
        name=v.name,
        status=v.status,
        merged_into_id=v.merged_into_id,
        country=v.country,
        tax_id=v.tax_id,
        source=v.source,
        alias_count=v.alias_count,
        pending_proposals=v.pending_proposals,
        created_at=v.created_at,
        updated_at=v.updated_at,
        etag=v.etag,
    )


def proposal_out(p: vendors.Proposal) -> ProposalOut:
    return ProposalOut(
        id=p.id,
        alias=p.alias,
        vendor_id=p.vendor_id,
        vendor_name=p.vendor_name,
        score=p.score,
        status=p.status,
        source_type=p.source_type,
        source_id=p.source_id,
        occurrences=p.occurrences,
        decided_by=p.decided_by,
        decided_at=p.decided_at,
        resolved_vendor_id=p.resolved_vendor_id,
        created_at=p.created_at,
        etag=p.etag,
    )


def _detail(uow: UoW, vendor_id: uuid.UUID, response: Response) -> VendorDetail:
    vendor = vendors.get_vendor(uow.conn, vendor_id)
    response.headers["ETag"] = vendor.etag
    return VendorDetail(
        **vendor_out(vendor).model_dump(),
        aliases=[
            AliasOut(id=a.id, alias=a.alias, source=a.source, created_at=a.created_at)
            for a in vendors.aliases(uow.conn, vendor_id)
        ],
    )


@router.get("/vendors", dependencies=[require_permission("vendors:read")], summary="List vendors")
def list_vendors(
    uow: UoW,
    q: Annotated[str | None, Query(max_length=200)] = None,
    status: Literal["active", "merged"] | None = "active",
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> VendorList:
    items, nxt = vendors.list_vendors(
        uow.conn, q=q, status=status, after=decode_position(cursor), limit=limit
    )
    return VendorList(items=[vendor_out(v) for v in items], next_cursor=encode_position(nxt))


@router.post(
    "/vendors",
    status_code=201,
    dependencies=[require_permission("vendors:manage")],
    summary="Create a vendor",
)
def create_vendor(body: VendorCreate, uow: UoW, response: Response) -> VendorDetail:
    vendor = vendors.create_vendor(
        uow,
        name=body.name,
        country=body.country.upper() if body.country else None,
        tax_id=body.tax_id,
        aliases_=body.aliases,
    )
    response.headers["Location"] = f"/api/v1/vendors/{vendor.id}"
    return _detail(uow, vendor.id, response)


@router.get(
    "/vendors/{vendor_id}",
    dependencies=[require_permission("vendors:read")],
    summary="Get a vendor with its aliases",
)
def get_vendor(vendor_id: uuid.UUID, uow: UoW, response: Response) -> VendorDetail:
    return _detail(uow, vendor_id, response)


@router.post(
    "/vendors/{vendor_id}/merges",
    dependencies=[require_permission("vendors:manage")],
    summary="Merge another vendor into this one (If-Match of this vendor)",
    responses=IF_MATCH_RESPONSES,
)
def merge_vendor(
    vendor_id: uuid.UUID,
    body: MergeRequest,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> VendorDetail:
    vendors.merge_vendors(uow, vendor_id, source_id=body.source_vendor_id, if_match=if_match)
    return _detail(uow, vendor_id, response)


@router.post(
    "/vendor-imports",
    dependencies=[require_permission("vendors:manage")],
    summary="Import a vendor master (CSV or XLSX: name, aliases, country, tax id)",
)
def import_vendors(
    uow: UoW, file: Annotated[UploadFile, File(description="CSV or XLSX vendor master")]
) -> VendorImportResult:
    data = file.file.read(vendors.MAX_IMPORT_BYTES + 1)
    summary = vendors.import_vendors(uow, filename=file.filename, data=data)
    return VendorImportResult(
        created=summary.created,
        existing=summary.existing,
        aliases_added=summary.aliases_added,
        errors=summary.errors,
    )


@router.get(
    "/vendor-match-proposals",
    dependencies=[require_permission("vendors:read")],
    summary="Vendor names waiting for a person to confirm the match",
)
def list_proposals(
    uow: UoW,
    status: Literal["pending", "accepted", "rejected"] | None = "pending",
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> ProposalList:
    items, nxt = vendors.list_proposals(
        uow.conn, status=status, after=decode_position(cursor), limit=limit
    )
    return ProposalList(
        items=[proposal_out(p) for p in items],
        next_cursor=encode_position(nxt),
        pending=vendors.pending_proposal_count(uow.conn),
    )


@router.post(
    "/vendor-match-proposals/{proposal_id}/acceptances",
    dependencies=[require_permission("vendors:manage")],
    summary="Accept a match proposal (adds the alias, or creates the vendor)",
    responses=IF_MATCH_RESPONSES,
)
def accept_proposal(
    proposal_id: uuid.UUID,
    body: ProposalAccept,
    uow: UoW,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> ProposalOut:
    return proposal_out(
        vendors.accept_proposal(uow, proposal_id, if_match=if_match, vendor_id=body.vendor_id)
    )


@router.post(
    "/vendor-match-proposals/{proposal_id}/rejections",
    dependencies=[require_permission("vendors:manage")],
    summary="Reject a match proposal",
    responses=IF_MATCH_RESPONSES,
)
def reject_proposal(
    proposal_id: uuid.UUID,
    uow: UoW,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> ProposalOut:
    return proposal_out(vendors.reject_proposal(uow, proposal_id, if_match=if_match))
