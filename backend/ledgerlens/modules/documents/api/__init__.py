"""Documents API: upload (202 + job), list and detail, PDF and page image with access logging."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Path, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import Field

from ledgerlens.core.authz import require_permission
from ledgerlens.core.errors import BadRequest
from ledgerlens.core.storage import ObjectStore
from ledgerlens.core.web import (
    MAX_PAGE_LIMIT,
    ApiModel,
    UoW,
    decode_cursor,
    encode_cursor,
    make_etag,
)
from ledgerlens.modules.contracts import service as contracts
from ledgerlens.modules.documents import service as documents

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


class SectionOut(ApiModel):
    kind: str
    title: str
    page: int


class ClassificationOut(ApiModel):
    document_type: str
    contract_type: str | None
    document_kind: str | None
    language: str | None
    title: str | None
    evidence_page: int | None
    evidence_quote: str | None
    evidence_verified: bool
    model_id: str
    prompt_version: str
    input_hash: str


class PipelineStepOut(ApiModel):
    name: str
    status: str
    skipped: bool = False


class PipelineRunOut(ApiModel):
    status: str
    current_step: str | None
    steps: list[PipelineStepOut]
    error: str | None
    started_at: datetime
    finished_at: datetime | None


class CostEstimateOut(ApiModel):
    pages: int
    characters: int
    parts: int
    model_id: str
    input_tokens: int
    output_tokens: int
    cost_usd: str = Field(description="Estimated model cost in USD (decimal string)")
    approval_page_limit: int


class DocumentOut(ApiModel):
    id: uuid.UUID
    department_id: uuid.UUID
    department_code: str
    department_name: str
    filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    source: str
    status: str
    status_reason: str | None
    document_type: str | None
    language: str | None
    page_count: int | None
    has_text_layer: bool | None
    ocr_status: str | None
    scan_status: str
    near_duplicate_of: uuid.UUID | None
    near_duplicate_score: float | None
    flags: list[str]
    classification: ClassificationOut | None
    contract_id: uuid.UUID | None
    job_id: uuid.UUID | None
    uploaded_by: uuid.UUID | None
    processed_at: datetime | None
    cost_estimate: CostEstimateOut | None = None
    cost_approved_at: datetime | None = None
    parent_document_id: uuid.UUID | None = None
    parent_first_page: int | None = None
    created_at: datetime
    updated_at: datetime


class DocumentDetail(DocumentOut):
    sections: list[SectionOut]
    pipeline: PipelineRunOut | None
    children: list[DocumentOut] = Field(
        default_factory=list, description="Agreements split out of this bundle"
    )


class DocumentList(ApiModel):
    items: list[DocumentOut]
    next_cursor: str | None


class UploadAccepted(ApiModel):
    document: DocumentOut
    job_id: uuid.UUID


class CostApprovalAccepted(ApiModel):
    document: DocumentOut
    job_id: uuid.UUID


def _estimate(data: dict[str, Any] | None) -> CostEstimateOut | None:
    return CostEstimateOut.model_validate(data) if data else None


def _classification(data: dict[str, Any] | None) -> ClassificationOut | None:
    if not data:
        return None
    return ClassificationOut(
        document_type=data["documentType"],
        contract_type=data.get("contractType"),
        document_kind=data.get("documentKind"),
        language=data.get("language"),
        title=data.get("title"),
        evidence_page=data.get("evidencePage"),
        evidence_quote=data.get("evidenceQuote"),
        evidence_verified=bool(data.get("evidenceVerified")),
        model_id=data["modelId"],
        prompt_version=f"{data.get('promptName', 'classify')}.{data['promptVersion']}",
        input_hash=data["inputHash"],
    )


def to_out(document: documents.Document, contract_id: uuid.UUID | None) -> DocumentOut:
    return DocumentOut(
        id=document.id,
        department_id=document.department_id,
        department_code=document.department_code,
        department_name=document.department_name,
        filename=document.filename,
        mime_type=document.mime_type,
        size_bytes=document.size_bytes,
        sha256=document.sha256,
        source=document.source,
        status=document.status,
        status_reason=document.status_reason,
        document_type=document.document_type,
        language=document.language,
        page_count=document.page_count,
        has_text_layer=document.has_text_layer,
        ocr_status=document.ocr_status,
        scan_status=document.scan_status,
        near_duplicate_of=document.near_duplicate_of,
        near_duplicate_score=document.near_duplicate_score,
        flags=document.flags,
        classification=_classification(document.classification),
        contract_id=contract_id,
        job_id=document.job_id,
        uploaded_by=document.uploaded_by,
        processed_at=document.processed_at,
        cost_estimate=_estimate(document.cost_estimate),
        cost_approved_at=document.cost_approved_at,
        parent_document_id=document.parent_document_id,
        parent_first_page=document.parent_first_page,
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


def _store(request: Request) -> ObjectStore:
    store: ObjectStore = request.app.state.object_store
    return store


@router.post(
    "",
    status_code=202,
    dependencies=[require_permission("documents:upload")],
    summary="Upload a document (processing continues in a job)",
    responses={
        409: {"description": "The same file is already in this department"},
        413: {"description": "The file is too large"},
        415: {"description": "The file type is not supported"},
        422: {"description": "The file is empty, encrypted or unreadable"},
    },
)
def upload_document(
    request: Request,
    uow: UoW,
    response: Response,
    file: Annotated[UploadFile, File(description="PDF, PNG, JPEG, TIFF, DOCX or XLSX")],
    department_id: Annotated[uuid.UUID, Form(alias="departmentId")],
) -> UploadAccepted:
    settings = request.app.state.settings
    data = file.file.read(settings.upload_max_bytes + 1)
    result = documents.upload_document(
        uow.conn,
        store=_store(request),
        settings=settings,
        principal=uow.principal,
        department_id=department_id,
        filename=file.filename,
        data=data,
    )
    document = result.document
    uow.audit(
        "document.uploaded",
        "document",
        document.id,
        department_id=document.department_id,
        after={
            "filename": document.filename,
            "sha256": document.sha256,
            "sizeBytes": document.size_bytes,
            "mimeType": document.mime_type,
            "jobId": str(result.job_id),
        },
    )
    response.headers["Location"] = f"/api/v1/jobs/{result.job_id}"
    return UploadAccepted(document=to_out(document, None), job_id=result.job_id)


@router.get("", dependencies=[require_permission("documents:read")], summary="List documents")
def list_documents(
    uow: UoW,
    status: Annotated[str | None, Query(max_length=32)] = None,
    document_type: Annotated[str | None, Query(alias="documentType", max_length=32)] = None,
    mine: bool = False,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> DocumentList:
    position = decode_cursor(cursor)
    after = None
    if position is not None:
        try:
            after = (datetime.fromisoformat(position["t"]), uuid.UUID(position["id"]))
        except (KeyError, ValueError) as exc:
            raise BadRequest("invalid cursor", code="pagination.invalid_cursor") from exc
    items = documents.list_documents(
        uow.conn,
        status=status,
        document_type=document_type,
        uploaded_by=uow.principal.user_id if mine else None,
        after=after,
        limit=limit + 1,
    )
    page = items[:limit]
    next_cursor = (
        encode_cursor({"t": page[-1].created_at.isoformat(), "id": str(page[-1].id)})
        if len(items) > limit and page
        else None
    )
    return DocumentList(
        items=[to_out(d, contracts.contract_for_document(uow.conn, d.id)) for d in page],
        next_cursor=next_cursor,
    )


@router.get(
    "/{document_id}",
    dependencies=[require_permission("documents:read")],
    summary="Get a document with its processing status",
)
def get_document(document_id: uuid.UUID, uow: UoW, response: Response) -> DocumentDetail:
    document = documents.get_document(uow.conn, document_id)
    run = documents.latest_run(uow.conn, document_id)
    base = to_out(document, contracts.contract_for_document(uow.conn, document_id))
    response.headers["ETag"] = make_etag(document.id, document.row_version)
    return DocumentDetail(
        **base.model_dump(),
        sections=[SectionOut.model_validate(s) for s in document.sections],
        children=[
            to_out(c, contracts.contract_for_document(uow.conn, c.id))
            for c in documents.children_of(uow.conn, document_id)
        ],
        pipeline=(
            PipelineRunOut(
                status=run["status"],
                current_step=run["current_step"],
                steps=[PipelineStepOut.model_validate(s) for s in run["steps"] or []],
                error=run["error"],
                started_at=run["started_at"],
                finished_at=run["finished_at"],
            )
            if run
            else None
        ),
    )


@router.post(
    "/{document_id}/cost-approvals",
    status_code=202,
    dependencies=[require_permission("documents:approve")],
    summary="Approve the estimated model cost of a very long document (processing resumes)",
    responses={409: {"description": "The document is not waiting for an approval"}},
)
def approve_cost(document_id: uuid.UUID, uow: UoW, response: Response) -> CostApprovalAccepted:
    job_id = documents.approve_cost(uow, document_id)
    document = documents.get_document(uow.conn, document_id)
    response.headers["Location"] = f"/api/v1/jobs/{job_id}"
    return CostApprovalAccepted(document=to_out(document, None), job_id=job_id)


@router.get(
    "/{document_id}/file",
    dependencies=[require_permission("documents:read")],
    summary="Download the document as PDF (access is logged)",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "The PDF"}},
)
def get_document_file(document_id: uuid.UUID, request: Request, uow: UoW) -> Response:
    document = documents.get_document(uow.conn, document_id)
    data = documents.pdf_bytes(_store(request), document)
    uow.access(
        "document.viewed",
        "document",
        document.id,
        department_id=document.department_id,
        details={"bytes": len(data)},
    )
    safe = document.filename.replace('"', "").encode("ascii", "replace").decode()
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'inline; filename="{safe}"',
        },
    )


@router.get(
    "/{document_id}/pages/{page_number}/image",
    dependencies=[require_permission("documents:read")],
    summary="Render one page as PNG (access is logged)",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}, "description": "The page image"}},
)
def get_page_image(
    document_id: uuid.UUID,
    page_number: Annotated[int, Path(ge=1, le=10_000)],
    request: Request,
    uow: UoW,
) -> Response:
    document = documents.get_document(uow.conn, document_id)
    png = documents.page_png(_store(request), document, page_number)
    uow.access(
        "document.page_viewed",
        "document",
        document.id,
        department_id=document.department_id,
        details={"page": page_number},
    )
    return Response(
        content=png, media_type="image/png", headers={"Cache-Control": "private, no-store"}
    )
