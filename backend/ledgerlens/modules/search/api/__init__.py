"""Search API: full-text search with filters (results link to the document page) and the
index status and rebuild for Admin."""

from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from pydantic import Field

from ledgerlens.ai.embeddings import Embedder, build_embedder
from ledgerlens.core.authz import require_permission
from ledgerlens.core.errors import BadRequest
from ledgerlens.core.web import MAX_PAGE_LIMIT, ApiModel, UoW, decode_cursor, encode_cursor
from ledgerlens.modules.search import service as search

router = APIRouter(prefix="/api/v1", tags=["search"])

DocumentType = Literal["contract", "invoice", "purchase_order", "other"]
SectionKind = Literal["cover", "body", "definitions", "schedule", "amendment", "signature"]


def embedder_for(request: Request) -> Embedder:
    """One embedder per API process (Voyage keeps an HTTP connection pool)."""
    embedder: Embedder | None = getattr(request.app.state, "embedder", None)
    if embedder is None:
        embedder = build_embedder(request.app.state.settings)
        request.app.state.embedder = embedder
    return embedder


class SnippetSegment(ApiModel):
    text: str
    match: bool


class HighlightBox(ApiModel):
    page: int
    x0: float
    top: float
    x1: float
    bottom: float
    page_width: float | None = None
    page_height: float | None = None


class SearchHitOut(ApiModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    department_id: uuid.UUID
    department_name: str
    document_type: str
    title: str | None
    filename: str
    vendor_name: str | None
    contract_type: str | None
    document_date: date | None
    contract_id: uuid.UUID | None
    invoice_id: uuid.UUID | None
    kind: str = Field(description="text or table")
    section_title: str | None
    section_kind: str | None
    page: int = Field(description="The page to open (where the first match is)")
    page_end: int
    snippet: list[SnippetSegment]
    highlight: HighlightBox | None
    score: float


class DepartmentFacet(ApiModel):
    id: uuid.UUID
    name: str
    count: int


class SearchFacets(ApiModel):
    total: int
    total_capped: bool = False
    document_types: dict[str, int]
    departments: list[DepartmentFacet]


class SearchResultsOut(ApiModel):
    items: list[SearchHitOut]
    next_cursor: str | None
    facets: SearchFacets
    filters_applied: int


class IndexStatusOut(ApiModel):
    documents: int
    chunks_by_model: dict[str, int]
    current_model: str
    stale_chunks: int
    chunker_version: int


class RebuildRequest(ApiModel):
    mode: Literal["reembed", "rebuild"] = Field(
        description="reembed: new vectors for chunks of another embedding model;"
        " rebuild: chunk and embed every processed document again"
    )


class RebuildAccepted(ApiModel):
    job_id: uuid.UUID


def _hit_out(hit: search.Hit) -> SearchHitOut:
    box = hit.boxes[0] if hit.boxes else None
    return SearchHitOut(
        chunk_id=hit.chunk_id,
        document_id=hit.document_id,
        department_id=hit.department_id,
        department_name=hit.department_name,
        document_type=hit.document_type,
        title=hit.title,
        filename=hit.filename,
        vendor_name=hit.vendor_name,
        contract_type=hit.contract_type,
        document_date=hit.document_date,
        contract_id=hit.contract_id,
        invoice_id=hit.invoice_id,
        kind=hit.kind,
        section_title=hit.section_title,
        section_kind=hit.section_kind,
        page=hit.page_start,
        page_end=hit.page_end,
        snippet=[SnippetSegment.model_validate(s) for s in hit.snippet],
        highlight=HighlightBox.model_validate(box) if box else None,
        score=hit.score,
    )


@router.get(
    "/search",
    dependencies=[require_permission("search:use")],
    summary="Search the text of every document you can see (up to 10 filters)",
)
def search_documents(
    request: Request,
    uow: UoW,
    q: Annotated[
        str,
        Query(
            min_length=2,
            max_length=300,
            description='Words, "quoted phrases", OR and -excluded words',
        ),
    ],
    mode: Literal["keyword", "hybrid"] = "keyword",
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    document_type: Annotated[DocumentType | None, Query(alias="documentType")] = None,
    contract_type: Annotated[
        Literal["saas", "services", "licence", "maintenance", "lease", "other"] | None,
        Query(alias="contractType"),
    ] = None,
    vendor: Annotated[str | None, Query(max_length=200)] = None,
    date_from: Annotated[date | None, Query(alias="dateFrom")] = None,
    date_to: Annotated[date | None, Query(alias="dateTo")] = None,
    uploaded_from: Annotated[datetime | None, Query(alias="uploadedFrom")] = None,
    uploaded_to: Annotated[datetime | None, Query(alias="uploadedTo")] = None,
    section_kind: Annotated[SectionKind | None, Query(alias="sectionKind")] = None,
    chunk_kind: Annotated[Literal["text", "table"] | None, Query(alias="chunkKind")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 25,
) -> SearchResultsOut:
    offset = 0
    position = decode_cursor(cursor)
    if position is not None:
        try:
            offset = int(position["o"])
        except (KeyError, ValueError, TypeError) as exc:
            raise BadRequest("invalid cursor", code="pagination.invalid_cursor") from exc
    filters = search.SearchFilters(
        department_id=department_id,
        document_type=document_type,
        contract_type=contract_type,
        vendor=vendor.strip() if vendor else None,
        date_from=date_from,
        date_to=date_to,
        uploaded_from=uploaded_from,
        uploaded_to=uploaded_to,
        section_kind=section_kind,
        chunk_kind=chunk_kind,
    )
    results = search.search(
        uow.conn,
        uow.principal,
        query=q.strip(),
        filters=filters,
        limit=limit,
        offset=offset,
        settings=request.app.state.settings,
        embedder=embedder_for(request) if mode == "hybrid" else None,
        mode=mode,
    )
    # The query itself is not logged (it may contain names); its hash and the count are.
    uow.access(
        "search.performed",
        "search",
        None,
        details={
            "queryHash": hashlib.sha256(q.encode()).hexdigest()[:16],
            "results": len(results.items),
            "filters": filters.active(),
            "mode": mode,
        },
    )
    facets: dict[str, Any] = results.facets
    return SearchResultsOut(
        items=[_hit_out(h) for h in results.items],
        next_cursor=encode_cursor({"o": results.next_offset}) if results.next_offset else None,
        facets=SearchFacets(
            total=facets.get("total", 0),
            total_capped=facets.get("totalCapped", False),
            document_types=facets.get("documentTypes", {}),
            departments=[DepartmentFacet.model_validate(d) for d in facets.get("departments", [])],
        ),
        filters_applied=filters.active(),
    )


@router.get(
    "/search-index",
    dependencies=[require_permission("search:manage")],
    summary="Search index status (documents, chunks per embedding model)",
)
def get_index_status(request: Request, uow: UoW) -> IndexStatusOut:
    status = search.index_status(uow.conn, embedder_for(request).model_id)
    return IndexStatusOut(
        documents=status.documents,
        chunks_by_model=status.chunks_by_model,
        current_model=status.current_model,
        stale_chunks=status.stale_chunks,
        chunker_version=status.chunker_version,
    )


@router.post(
    "/search-index/rebuilds",
    status_code=202,
    dependencies=[require_permission("search:manage")],
    summary="Re-embed or rebuild the search index (runs in a job)",
)
def rebuild_index(body: RebuildRequest, uow: UoW, response: Response) -> RebuildAccepted:
    job_id = search.request_reindex(uow, body.mode)
    response.headers["Location"] = f"/api/v1/jobs/{job_id}"
    return RebuildAccepted(job_id=job_id)
