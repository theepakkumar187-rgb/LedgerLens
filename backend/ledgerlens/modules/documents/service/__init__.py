"""Documents service: the interface other modules, the API and the worker use.

Upload checks run synchronously (size, real file type, PDF encryption and readability, exact
duplicate in the department) so the user gets an immediate answer; everything slower runs in
the `documents.process` pipeline (scan, normalise, layout, dedupe, sections, classify), whose
steps are defined here and composed with the contract steps by the worker.
"""

from __future__ import annotations

import io
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from sqlalchemy import Connection, RowMapping

from ledgerlens.ai.extraction import (
    BBox,
    ExtractedDocument,
    ExtractionError,
    PageText,
    Word,
    default_ocr,
    extract_pdf,
    find_quote,
    render_page_png,
)
from ledgerlens.ai.extraction.blocks import classify_inputs
from ledgerlens.ai.extraction.ocr import OcrEngine
from ledgerlens.ai.model_client import ModelClient
from ledgerlens.ai.prompts import load_prompt
from ledgerlens.core import jobs
from ledgerlens.core.audit import write_audit
from ledgerlens.core.auth.principal import Principal
from ledgerlens.core.authz import register_permission
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.errors import AppError, Conflict, NotFound, ValidationProblem
from ledgerlens.core.storage import ObjectStore
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import UnitOfWork
from ledgerlens.modules.documents import repository as repo
from ledgerlens.modules.documents.domain.intake import (
    IMAGE_KINDS,
    MIME_TYPES,
    NEAR_DUPLICATE_THRESHOLD,
    OFFICE_KINDS,
    check_english,
    safe_filename,
    sha256_hex,
    shingle_sketch,
    sketch_similarity,
    sniff,
)
from ledgerlens.modules.documents.domain.sections import detect_sections
from ledgerlens.modules.documents.service.tools import (
    ConversionUnavailable,
    VirusScanner,
    build_scanner,
    image_to_pdf,
    office_to_pdf,
)

register_permission(
    "documents:upload", "Upload documents to your departments", ["Admin", "Owner", "Finance"]
)
register_permission(
    "documents:read", "Open documents in your departments", ["Admin", "Owner", "Finance", "Viewer"]
)
register_permission(
    "documents:approve", "Approve the processing cost of very long documents", ["Admin"]
)

PROCESS_JOB_TYPE = "documents.process"
CLASSIFY_PROMPT = ("classify", "v1")


class DocumentRejected(AppError):
    status = 422
    code = "document.rejected"
    title = "The document cannot be processed"


class DuplicateDocument(Conflict):
    code = "document.duplicate"
    title = "This document was already uploaded"


@dataclass(frozen=True)
class Document:
    id: uuid.UUID
    department_id: uuid.UUID
    department_code: str
    department_name: str
    filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    storage_key: str
    pdf_storage_key: str | None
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
    sections: list[dict[str, Any]]
    flags: list[str]
    classification: dict[str, Any] | None
    uploaded_by: uuid.UUID | None
    job_id: uuid.UUID | None
    processed_at: datetime | None
    cost_estimate: dict[str, Any] | None
    cost_approved_by: uuid.UUID | None
    cost_approved_at: datetime | None
    parent_document_id: uuid.UUID | None
    parent_first_page: int | None
    created_at: datetime
    updated_at: datetime
    row_version: int

    @classmethod
    def from_row(cls, row: RowMapping) -> Document:
        score = row["near_duplicate_score"]
        return cls(
            id=row["id"],
            department_id=row["department_id"],
            department_code=row["department_code"],
            department_name=row["department_name"],
            filename=row["filename"],
            mime_type=row["mime_type"],
            size_bytes=row["size_bytes"],
            sha256=row["sha256"],
            storage_key=row["storage_key"],
            pdf_storage_key=row["pdf_storage_key"],
            source=row["source"],
            status=row["status"],
            status_reason=row["status_reason"],
            document_type=row["document_type"],
            language=row["language"],
            page_count=row["page_count"],
            has_text_layer=row["has_text_layer"],
            ocr_status=row["ocr_status"],
            scan_status=row["scan_status"],
            near_duplicate_of=row["near_duplicate_of"],
            near_duplicate_score=float(score) if score is not None else None,
            sections=list(row["sections"] or []),
            flags=list(row["flags"] or []),
            classification=row["classification"],
            uploaded_by=row["uploaded_by"],
            job_id=row["job_id"],
            processed_at=row["processed_at"],
            cost_estimate=row["cost_estimate"],
            cost_approved_by=row["cost_approved_by"],
            cost_approved_at=row["cost_approved_at"],
            parent_document_id=row["parent_document_id"],
            parent_first_page=row["parent_first_page"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            row_version=row["row_version"],
        )


@dataclass(frozen=True)
class UploadResult:
    document: Document
    job_id: uuid.UUID


# --------------------------------------------------------------------------- upload


def _reject(code: str, detail: str, status: int = 422) -> DocumentRejected:
    return DocumentRejected(detail, code=code, status=status)


def check_pdf(data: bytes, *, max_pages: int) -> int:
    """Raise DocumentRejected for encrypted (password needed), unreadable or oversized PDFs."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise _reject("document.encrypted", "The PDF is password protected.")
        pages = len(reader.pages)
    except DocumentRejected:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        raise _reject("document.unreadable", "The file is not a readable PDF.") from exc
    except Exception as exc:  # pypdf raises many types on damaged files
        raise _reject("document.unreadable", "The file is not a readable PDF.") from exc
    if pages == 0:
        raise _reject("document.empty", "The PDF has no pages.")
    if pages > max_pages:
        raise _reject(
            "document.too_many_pages", f"The PDF has {pages} pages; the limit is {max_pages}."
        )
    return pages


def upload_document(
    conn: Connection,
    *,
    store: ObjectStore,
    settings: Settings,
    principal: Principal | None,
    department_id: uuid.UUID,
    filename: str | None,
    data: bytes,
    source: str = "upload",
    clock: Clock = system_clock,
    parent_document_id: uuid.UUID | None = None,
    parent_first_page: int | None = None,
) -> UploadResult:
    """Store an uploaded file, create its document row and queue the processing job.

    `principal` None means a system actor (seed, connectors) that may use any department.
    """
    department = repo.department(conn, department_id)
    if department is None or (
        principal is not None and not principal.can_see_department(department_id)
    ):
        raise ValidationProblem(
            [{"pointer": "/departmentId", "detail": "Choose one of your departments."}],
            detail="The department is not available to you.",
        )
    if not data:
        raise _reject("document.empty", "The file is empty.")
    if len(data) > settings.upload_max_bytes:
        raise _reject(
            "document.too_large",
            f"The file is larger than {settings.upload_max_bytes // (1024 * 1024)} MB.",
            status=413,
        )
    kind = sniff(data)
    if kind == "unknown":
        raise _reject(
            "document.unsupported_type",
            "Upload a PDF, PNG, JPEG, TIFF, DOCX or XLSX file.",
            status=415,
        )
    if kind == "pdf":
        check_pdf(data, max_pages=settings.upload_max_pages)
    sha = sha256_hex(data)
    existing = repo.find_by_sha(conn, department_id, sha)
    if existing is not None:
        raise DuplicateDocument(
            f"{existing['filename']} with the same content is already in {department['name']}.",
            extra={"existingDocumentId": str(existing["id"])},
        )
    extension = "pdf" if kind == "pdf" else kind
    storage_key = f"documents/{sha[:2]}/{sha}.{extension}"
    if not store.exists(storage_key):
        store.put(storage_key, data, content_type=MIME_TYPES[kind])
    now = clock.now()
    actor = principal.user_id if principal else None
    document_id = repo.insert_document(
        conn,
        {
            "department_id": department_id,
            "filename": safe_filename(filename),
            "mime_type": MIME_TYPES[kind],
            "size_bytes": len(data),
            "sha256": sha,
            "storage_key": storage_key,
            "source": source,
            "uploaded_by": actor,
            "parent_document_id": parent_document_id,
            "parent_first_page": parent_first_page,
        },
        now,
    )
    if document_id is None:  # a concurrent upload of the same file won the race
        raise DuplicateDocument(f"The same file is already in {department['name']}.")
    job_id = jobs.enqueue(
        conn,
        PROCESS_JOB_TYPE,
        payload={"documentId": str(document_id)},
        idempotency_key=f"{PROCESS_JOB_TYPE}:{document_id}",
        requested_by=actor,
        department_id=department_id,
        max_attempts=4,
        clock=clock,
    )
    repo.update_document(conn, document_id, {"job_id": job_id}, now=now, actor=actor)
    document = get_document(conn, document_id)
    return UploadResult(document, job_id)


# --------------------------------------------------------------------------- reads


def get_document(conn: Connection, document_id: uuid.UUID) -> Document:
    row = repo.get_document(conn, document_id)
    if row is None:
        raise NotFound("document not found", code="document.not_found")
    return Document.from_row(row)


def find_document(conn: Connection, document_id: uuid.UUID) -> Document | None:
    row = repo.get_document(conn, document_id)
    return Document.from_row(row) if row else None


def list_documents(
    conn: Connection,
    *,
    status: str | None = None,
    document_type: str | None = None,
    uploaded_by: uuid.UUID | None = None,
    after: tuple[datetime, uuid.UUID] | None = None,
    limit: int = 50,
) -> list[Document]:
    rows = repo.list_documents(
        conn,
        status=status,
        document_type=document_type,
        uploaded_by=uploaded_by,
        after=after,
        limit=limit,
    )
    return [Document.from_row(r) for r in rows]


def department_id_for_code(conn: Connection, code: str) -> uuid.UUID | None:
    row = repo.department_by_code(conn, code)
    return row["id"] if row else None


def children_of(conn: Connection, document_id: uuid.UUID) -> list[Document]:
    """Documents split out of a bundle, in page order."""
    return [Document.from_row(r) for r in repo.children_of(conn, document_id)]


def load_pages(conn: Connection, document_id: uuid.UUID) -> list[PageText]:
    pages = []
    for row in repo.get_pages(conn, document_id):
        words = tuple(
            Word(w["text"], BBox(w["x0"], w["top"], w["x1"], w["bottom"])) for w in row["words"]
        )
        pages.append(
            PageText(
                page_number=row["page_number"],
                width=row["width"],
                height=row["height"],
                text=row["text"],
                words=words,
                has_text_layer=row["has_text_layer"],
                ocr_status=row["ocr_status"],
                ocr_confidence=row["ocr_confidence"],
            )
        )
    return pages


def load_extracted(conn: Connection, document_id: uuid.UUID) -> ExtractedDocument:
    return ExtractedDocument(tuple(load_pages(conn, document_id)))


def pdf_bytes(store: ObjectStore, document: Document) -> bytes:
    if not document.pdf_storage_key:
        raise NotFound("this document has no PDF rendition yet", code="document.no_pdf")
    return store.get(document.pdf_storage_key)


def page_png(store: ObjectStore, document: Document, page_number: int) -> bytes:
    if document.page_count is not None and not 1 <= page_number <= document.page_count:
        raise NotFound("page not found", code="document.page_not_found")
    try:
        return render_page_png(pdf_bytes(store, document), page_number, scale=1.5)
    except ExtractionError as exc:
        raise NotFound("page not found", code="document.page_not_found") from exc


def mark_document(
    conn: Connection,
    document_id: uuid.UUID,
    *,
    status: str,
    reason: str | None = None,
    clock: Clock = system_clock,
    **extra: Any,
) -> None:
    values: dict[str, Any] = {"status": status, "status_reason": reason, **extra}
    if status in ("processed", "needs_review", "rejected", "failed"):
        values["processed_at"] = clock.now()
    repo.update_document(conn, document_id, values, now=clock.now())


# --------------------------------------------------------------------------- long documents


class AwaitingApproval(Exception):
    """Raised by a pipeline step when an Admin must approve the processing cost first. The
    worker marks the run as waiting; `approve_cost` queues the document again."""

    def __init__(self, estimate: dict[str, Any]) -> None:
        super().__init__("cost approval required")
        self.estimate = estimate


class NotAwaitingApproval(Conflict):
    code = "document.not_awaiting_approval"
    title = "The document is not waiting for a cost approval"


def request_cost_approval(
    db: Database, document_id: uuid.UUID, estimate: dict[str, Any], clock: Clock = system_clock
) -> None:
    with db.transaction(DbContext.system()) as conn:
        document = get_document(conn, document_id)
        mark_document(
            conn,
            document_id,
            status="awaiting_approval",
            reason="cost_approval_required",
            clock=clock,
            cost_estimate=estimate,
        )
        write_audit(
            conn,
            actor_user_id=None,
            action="document.cost_approval_requested",
            entity_type="document",
            entity_id=document_id,
            department_id=document.department_id,
            after=estimate,
        )


def approve_cost(uow: UnitOfWork, document_id: uuid.UUID, clock: Clock = system_clock) -> uuid.UUID:
    """An Admin approves the estimated model cost of a very long document; processing resumes
    in a new job after the steps that already succeeded."""
    document = get_document(uow.conn, document_id)
    if document.status != "awaiting_approval":
        raise NotAwaitingApproval("Only documents waiting for a cost approval can be approved.")
    now = clock.now()
    repo.update_document(
        uow.conn,
        document_id,
        {
            "cost_approved_by": uow.actor_id,
            "cost_approved_at": now,
            "status": "received",
            "status_reason": "cost_approved",
        },
        now=now,
        actor=uow.actor_id,
    )
    job_id = jobs.enqueue(
        uow.conn,
        PROCESS_JOB_TYPE,
        payload={"documentId": str(document_id)},
        idempotency_key=f"{PROCESS_JOB_TYPE}:{document_id}:approved:{now.isoformat()}",
        requested_by=uow.actor_id,
        department_id=document.department_id,
        max_attempts=4,
        clock=clock,
    )
    repo.update_document(uow.conn, document_id, {"job_id": job_id}, now=now, actor=uow.actor_id)
    uow.audit(
        "document.cost_approved",
        "document",
        document_id,
        department_id=document.department_id,
        before={"status": document.status},
        after={"estimate": document.cost_estimate, "jobId": str(job_id)},
    )
    return job_id


def split_pdf_pages(data: bytes, first: int, last: int) -> bytes:
    """Pages first..last (1-based, inclusive) of a PDF as a new PDF."""
    reader = PdfReader(io.BytesIO(data))
    writer = PdfWriter()
    for index in range(first - 1, last):
        writer.add_page(reader.pages[index])
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@dataclass(frozen=True)
class PageRange:
    first: int
    last: int


def split_document(
    db: Database,
    store: ObjectStore,
    settings: Settings,
    document_id: uuid.UUID,
    ranges: list[PageRange],
    clock: Clock = system_clock,
) -> list[uuid.UUID]:
    """Split a bundle of agreements into one child document per agreement. Each child runs the
    whole pipeline on its own. Safe to run twice: existing children are returned."""
    with db.transaction(DbContext.system()) as conn:
        document = get_document(conn, document_id)
        existing = repo.children_of(conn, document_id)
    if existing:
        return [row["id"] for row in existing]
    data = pdf_bytes(store, document)
    stem = document.filename.removesuffix(".pdf").removesuffix(".PDF")
    children = []
    with db.transaction(DbContext.system()) as conn:
        for number, page_range in enumerate(ranges, start=1):
            part = split_pdf_pages(data, page_range.first, page_range.last)
            result = upload_document(
                conn,
                store=store,
                settings=settings,
                principal=None,
                department_id=document.department_id,
                filename=f"{stem}-agreement-{number}.pdf",
                data=part,
                source="split",
                clock=clock,
                parent_document_id=document.id,
                parent_first_page=page_range.first,
            )
            children.append(result.document.id)
        write_audit(
            conn,
            actor_user_id=None,
            action="document.split",
            entity_type="document",
            entity_id=document.id,
            department_id=document.department_id,
            after={
                "children": [str(c) for c in children],
                "ranges": [[r.first, r.last] for r in ranges],
            },
        )
    return children


# --------------------------------------------------------------------------- pipeline runs


def start_run(
    db: Database, document_id: uuid.UUID, job_id: uuid.UUID | None, pipeline_key: str, clock: Clock
) -> uuid.UUID:
    with db.transaction(DbContext.system()) as conn:
        document = get_document(conn, document_id)
        mark_document(conn, document_id, status="processing", clock=clock)
        return repo.insert_run(
            conn,
            document_id=document_id,
            department_id=document.department_id,
            job_id=job_id,
            pipeline_key=pipeline_key,
            now=clock.now(),
        )


def record_run(
    db: Database,
    run_id: uuid.UUID,
    *,
    status: str,
    current_step: str | None,
    steps: list[dict[str, Any]],
    error: str | None = None,
    clock: Clock = system_clock,
) -> None:
    with db.transaction(DbContext.system()) as conn:
        repo.update_run(
            conn,
            run_id,
            status=status,
            current_step=current_step,
            steps=steps,
            error=error,
            finished=clock.now() if status != "running" else None,
            now=clock.now(),
        )


def latest_run(conn: Connection, document_id: uuid.UUID) -> dict[str, Any] | None:
    row = repo.latest_run(conn, document_id)
    return dict(row) if row else None


# --------------------------------------------------------------------------- pipeline steps

StepFn = Callable[[dict[str, Any]], dict[str, Any]]


class DocumentSteps:
    """Document pipeline steps. Each takes the pipeline state and returns a small JSON output;
    `{"stop": true, ...}` ends the pipeline with the document's final status already set.

    Steps run outside a request with the system database context (the worker is trusted and
    the document id comes from the job, never from user input).
    """

    VERSIONS: ClassVar[dict[str, int]] = {
        "scan": 1,
        "normalise": 1,
        "layout": 1,
        "dedupe": 1,
        "sections": 1,
        # v2: invoices continue into the invoice steps instead of stopping here.
        "classify": 2,
    }

    def __init__(
        self,
        db: Database,
        store: ObjectStore,
        settings: Settings,
        model_client: ModelClient,
        *,
        scanner: VirusScanner | None = None,
        ocr: OcrEngine | None = None,
        clock: Clock = system_clock,
    ) -> None:
        self.db = db
        self.store = store
        self.settings = settings
        self.model_client = model_client
        self.scanner = scanner or build_scanner(settings)
        self.ocr = ocr if ocr is not None else default_ocr()
        self.clock = clock

    def steps(self) -> list[tuple[str, int, StepFn]]:
        return [
            ("scan", self.VERSIONS["scan"], self.scan),
            ("normalise", self.VERSIONS["normalise"], self.normalise),
            ("layout", self.VERSIONS["layout"], self.layout),
            ("dedupe", self.VERSIONS["dedupe"], self.dedupe),
            ("sections", self.VERSIONS["sections"], self.sections),
            ("classify", self.VERSIONS["classify"], self.classify),
        ]

    # helpers
    def _document(self, state: dict[str, Any]) -> Document:
        with self.db.transaction(DbContext.system()) as conn:
            return get_document(conn, uuid.UUID(state["input"]["documentId"]))

    def _update(self, document_id: uuid.UUID, **values: Any) -> None:
        with self.db.transaction(DbContext.system()) as conn:
            repo.update_document(conn, document_id, values, now=self.clock.now())

    def _stop(self, document: Document, status: str, reason: str, **extra: Any) -> dict[str, Any]:
        with self.db.transaction(DbContext.system()) as conn:
            mark_document(
                conn, document.id, status=status, reason=reason, clock=self.clock, **extra
            )
        return {"stop": True, "status": status, "reason": reason}

    def _add_flag(self, document: Document, flag: str) -> list[str]:
        return sorted({*document.flags, flag})

    # steps
    def scan(self, state: dict[str, Any]) -> dict[str, Any]:
        document = self._document(state)
        result = self.scanner.scan(self.store.get(document.storage_key))
        if result.status == "infected":
            return self._stop(document, "rejected", "infected", scan_status="infected") | {
                "signature": result.signature
            }
        flags = document.flags
        if result.status == "not_scanned":
            flags = self._add_flag(document, "not_virus_scanned")
        self._update(document.id, scan_status=result.status, flags=flags)
        return {"scanStatus": result.status, "engine": result.engine}

    def normalise(self, state: dict[str, Any]) -> dict[str, Any]:
        document = self._document(state)
        kind = next((k for k, v in MIME_TYPES.items() if v == document.mime_type), "unknown")
        if kind == "pdf":
            self._update(document.id, pdf_storage_key=document.storage_key)
            return {"pdfKey": document.storage_key, "converted": False}
        data = self.store.get(document.storage_key)
        try:
            if kind in IMAGE_KINDS:
                pdf = image_to_pdf(data)
            elif kind in OFFICE_KINDS:
                pdf = office_to_pdf(data, kind, self.settings)
            else:
                return self._stop(document, "rejected", "unsupported_type")
        except ConversionUnavailable:
            return self._stop(
                document,
                "needs_review",
                "conversion_unavailable",
                flags=self._add_flag(document, "unsupported_format"),
            )
        except (OSError, ValueError):
            return self._stop(document, "rejected", "unreadable")
        key = f"documents/{document.sha256[:2]}/{document.sha256}.normalised.pdf"
        if not self.store.exists(key):
            self.store.put(key, pdf, content_type="application/pdf")
        self._update(document.id, pdf_storage_key=key)
        return {"pdfKey": key, "converted": True, "from": kind}

    def layout(self, state: dict[str, Any]) -> dict[str, Any]:
        document = self._document(state)
        data = self.store.get(state["normalise"]["pdfKey"])
        try:
            extracted = extract_pdf(data, ocr=self.ocr, max_pages=self.settings.upload_max_pages)
        except ExtractionError as exc:
            reason = exc.code.removeprefix("extraction.")
            return self._stop(document, "rejected", reason)
        pages = [
            {
                "page_number": p.page_number,
                "width": p.width,
                "height": p.height,
                "text": p.text,
                "words": [w.to_json() for w in p.words],
                "has_text_layer": p.has_text_layer,
                "ocr_status": p.ocr_status,
                "ocr_confidence": p.ocr_confidence,
            }
            for p in extracted.pages
        ]
        statuses = {p.ocr_status for p in extracted.pages}
        ocr_status = next(
            (s for s in ("failed", "unavailable", "applied") if s in statuses), "not_needed"
        )
        text_pages = sum(1 for p in extracted.pages if p.words)
        all_text = "\n".join(p.text for p in extracted.pages)
        language = check_english(all_text)
        flags = set(document.flags)
        if language.is_english is False:
            flags.add("non_english")
        if ocr_status in ("unavailable", "failed"):
            flags.add("pages_without_text")
        with self.db.transaction(DbContext.system()) as conn:
            repo.replace_pages(conn, document.id, document.department_id, pages, self.clock.now())
            repo.update_document(
                conn,
                document.id,
                {
                    "page_count": extracted.page_count,
                    "has_text_layer": all(p.has_text_layer for p in extracted.pages),
                    "ocr_status": ocr_status,
                    "language": "en" if language.is_english else None,
                    "flags": sorted(flags),
                },
                now=self.clock.now(),
            )
        output = {
            "pageCount": extracted.page_count,
            "textPages": text_pages,
            "ocrStatus": ocr_status,
            "english": language.is_english,
        }
        if text_pages == 0:
            reason = "ocr_unavailable" if ocr_status == "unavailable" else "no_text"
            return output | self._stop(document, "needs_review", reason)
        return output

    def dedupe(self, state: dict[str, Any]) -> dict[str, Any]:
        document = self._document(state)
        with self.db.transaction(DbContext.system()) as conn:
            pages = repo.get_pages(conn, document.id)
            sketch = shingle_sketch("\n".join(p["text"] for p in pages))
            best: tuple[float, uuid.UUID | None] = (0.0, None)
            for candidate in repo.near_duplicate_candidates(
                conn, document.department_id, document.id
            ):
                score = sketch_similarity(sketch, candidate["shingle_sketch"] or [])
                if score > best[0]:
                    best = (score, candidate["id"])
            values: dict[str, Any] = {"shingle_sketch": sketch}
            if best[1] is not None and best[0] >= NEAR_DUPLICATE_THRESHOLD:
                values |= {
                    "near_duplicate_of": best[1],
                    "near_duplicate_score": round(best[0], 4),
                    "flags": self._add_flag(document, "near_duplicate"),
                }
            repo.update_document(conn, document.id, values, now=self.clock.now())
        near = best[1] if best[0] >= NEAR_DUPLICATE_THRESHOLD else None
        return {"nearDuplicateOf": str(near) if near else None, "score": round(best[0], 4)}

    def sections(self, state: dict[str, Any]) -> dict[str, Any]:
        document = self._document(state)
        with self.db.transaction(DbContext.system()) as conn:
            pages = [(p.page_number, p.text) for p in load_pages(conn, document.id)]
            found = [s.to_json() for s in detect_sections(pages)]
            repo.update_document(conn, document.id, {"sections": found}, now=self.clock.now())
        kinds: dict[str, int] = {}
        for section in found:
            kinds[str(section["kind"])] = kinds.get(str(section["kind"]), 0) + 1
        return {"sections": len(found), "kinds": kinds}

    def classify(self, state: dict[str, Any]) -> dict[str, Any]:
        document = self._document(state)
        with self.db.transaction(DbContext.system()) as conn:
            extracted = load_extracted(conn, document.id)
        inputs = classify_inputs(extracted.pages)
        job_id = state["input"].get("jobId")
        result = self.model_client.complete(
            load_prompt(*CLASSIFY_PROMPT),
            inputs.variables,
            inputs.documents,
            job_id=uuid.UUID(job_id) if job_id else None,
        )
        data = result.data
        evidence_quote = data.get("evidence_quote")
        evidence = (
            find_quote(extracted, evidence_quote, page_hint=data.get("evidence_page"))
            if evidence_quote
            else None
        )
        classification = {
            "documentType": data["document_type"],
            "contractType": data.get("contract_type"),
            "documentKind": data.get("document_kind"),
            "language": data.get("language"),
            "title": data.get("title"),
            "evidencePage": evidence.page_number if evidence else None,
            "evidenceQuote": evidence_quote if evidence else None,
            "evidenceVerified": evidence is not None,
            "modelId": result.model_id,
            "promptVersion": result.prompt_version,
            "promptName": result.prompt_name,
            "inputHash": result.input_hash,
        }
        flags = set(document.flags)
        language = str(data.get("language") or "").lower()[:8] or document.language
        if language and language != "en":
            flags.add("non_english")
        self._update(
            document.id,
            document_type=data["document_type"],
            classification=classification,
            language=language,
            flags=sorted(flags),
        )
        output = {
            "documentType": data["document_type"],
            "contractType": data.get("contract_type"),
            "documentKind": data.get("document_kind"),
        }
        if data["document_type"] not in ("contract", "invoice"):
            # Purchase orders and other documents are kept as processed documents.
            return output | self._stop(document, "processed", f"classified_{data['document_type']}")
        return output


__all__ = [
    "PROCESS_JOB_TYPE",
    "AwaitingApproval",
    "Document",
    "DocumentRejected",
    "DocumentSteps",
    "DuplicateDocument",
    "NotAwaitingApproval",
    "PageRange",
    "UploadResult",
    "approve_cost",
    "archive_document",
    "check_pdf",
    "children_of",
    "count_retention_candidates",
    "department_id_for_code",
    "find_document",
    "get_document",
    "latest_run",
    "list_documents",
    "load_extracted",
    "load_pages",
    "mark_document",
    "page_png",
    "pdf_bytes",
    "record_run",
    "request_cost_approval",
    "retention_candidates",
    "split_document",
    "split_pdf_pages",
    "start_run",
    "upload_document",
]


# --------------------------------------------------------------------------- retention


def retention_candidates(
    conn: Connection,
    document_type: str,
    cutoff: datetime,
    limit: int = 200,
    department_ids: list[uuid.UUID] | None = None,
) -> list[RowMapping]:
    """Live documents of a type uploaded before the cutoff (oldest first)."""
    return repo.retention_candidates(conn, document_type, cutoff, limit, department_ids)


def count_retention_candidates(conn: Connection, document_type: str, cutoff: datetime) -> int:
    return repo.count_retention_candidates(conn, document_type, cutoff)


def archive_document(
    conn: Connection,
    document_id: uuid.UUID,
    *,
    reason: str,
    retention_rule_id: uuid.UUID | None = None,
    actor: uuid.UUID | None = None,
    now: datetime,
) -> bool:
    """Archive (never delete) a document. The stored file is kept. Returns False if it was
    already archived."""
    return repo.archive_document(
        conn, document_id, reason=reason, retention_rule_id=retention_rule_id, actor=actor, now=now
    )
