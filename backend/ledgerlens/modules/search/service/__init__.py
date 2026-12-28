"""Search service: index documents into chunks with embeddings, the search page query and
hybrid retrieval for chat.

Access: every query takes the caller's departments and filters on the chunk's department tag in
SQL (`departments_for`), on top of row-level security. Hybrid retrieval runs a vector leg
(cosine distance, top N) and a full-text leg (any query term, top N), fuses them with
reciprocal rank fusion and hands the best candidates to the Reranker.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any, Literal

from sqlalchemy import Connection

from ledgerlens.ai.embeddings import Embedder, Reranker
from ledgerlens.core import jobs
from ledgerlens.core.auth.principal import Principal
from ledgerlens.core.authz import register_permission
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.logging import get_logger
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import UnitOfWork
from ledgerlens.modules.contracts import service as contracts_service
from ledgerlens.modules.documents import service as documents_service
from ledgerlens.modules.invoices import service as invoices_service
from ledgerlens.modules.search import repository as repo
from ledgerlens.modules.search.domain import (
    CHUNKER_VERSION,
    DOCUMENT_TYPES,
    SECTION_KINDS,
    PageWords,
    SearchFilters,
    WordBox,
    chunk_pages,
    context_line,
    or_tsquery,
    parse_snippet,
    reciprocal_rank_fusion,
)

log = get_logger("search.service")

register_permission("search:manage", "Rebuild and re-embed the search index", ["Admin"])

REINDEX_JOB_TYPE = "search.reindex"
EMBED_BATCH = 64
#: Candidates handed to the reranker after fusion.
RERANK_POOL = 30

ReindexMode = Literal["reembed", "rebuild"]


def departments_for(principal: Principal) -> list[uuid.UUID] | None:
    """None for callers who see every department, else their department ids (may be empty)."""
    return None if principal.all_departments else list(principal.department_ids)


# --------------------------------------------------------------------------- indexing


def _page_words(pages: Sequence[Any]) -> list[PageWords]:
    return [
        PageWords(
            p.page_number,
            p.width,
            p.height,
            tuple(
                WordBox(w.text, w.bbox.x0, w.bbox.top, w.bbox.x1, w.bbox.bottom) for w in p.words
            ),
        )
        for p in pages
    ]


def _metadata(
    conn: Connection, document: documents_service.Document, today: date
) -> dict[str, Any]:
    contract_id = contracts_service.contract_for_document(conn, document.id)
    invoice_id = invoices_service.invoice_for_document(conn, document.id)
    title = (document.classification or {}).get("title")
    meta: dict[str, Any] = {
        "document_type": document.document_type
        if document.document_type in DOCUMENT_TYPES
        else "other",
        "title": title,
        "vendor_name": None,
        "contract_type": None,
        "document_date": None,
        "contract_id": contract_id,
        "invoice_id": invoice_id,
    }
    if contract_id is not None:
        contract = contracts_service.get_contract(conn, contract_id, today)
        meta |= {
            "title": contract.title or title,
            "vendor_name": contract.vendor_name,
            "contract_type": contract.contract_type,
            "document_date": contract.effective_date,
        }
    elif invoice_id is not None:
        invoice = invoices_service.find_invoice(conn, invoice_id)
        if invoice is not None:
            meta |= {
                "title": f"Invoice {invoice.invoice_number}" if invoice.invoice_number else title,
                "vendor_name": invoice.vendor_master_name or invoice.vendor_name,
                "document_date": invoice.invoice_date,
            }
    return meta


def index_document(
    db: Database,
    embedder: Embedder,
    document_id: uuid.UUID,
    *,
    clock: Clock = system_clock,
    force: bool = False,
) -> dict[str, Any]:
    """Chunk, embed and index one document (replacing its previous chunks). Unchanged
    documents with chunks from the same embedder and chunker are skipped."""
    with db.transaction(DbContext.system()) as conn:
        document = documents_service.find_document(conn, document_id)
        if document is None:
            return {"indexed": False, "reason": "document_not_found"}
        pages = documents_service.load_pages(conn, document_id)
        meta = _metadata(conn, document, clock.now().date())
        existing = repo.search_document_for(conn, document_id)
        existing_hash = repo.content_hash_for(conn, document_id) if existing else None
    chunks = chunk_pages(_page_words(pages))
    if not chunks:
        return {"indexed": False, "reason": "no_text", "chunks": 0}
    sizes = {p.page_number: (p.width, p.height) for p in pages}
    rows: list[dict[str, Any]] = []
    for chunk in chunks:
        context = context_line(
            title=meta["title"],
            filename=document.filename,
            document_type=meta["document_type"],
            vendor_name=meta["vendor_name"],
            section_title=chunk.section_title,
            page_start=chunk.page_start,
            page_end=chunk.page_end,
        )
        rows.append(
            {
                "document_id": document.id,
                "department_id": document.department_id,
                "chunk_no": chunk.chunk_no,
                "kind": chunk.kind,
                "section_title": chunk.section_title,
                "section_kind": chunk.section_kind,
                "page_start": chunk.page_start,
                "page_end": chunk.page_end,
                "context": context,
                "text": chunk.text,
                "page_spans": chunk.page_spans(),
                "boxes": chunk.boxes(sizes),
                "token_count": chunk.token_count,
                "content_hash": hashlib.sha256(f"{context}\n{chunk.text}".encode()).hexdigest(),
                "embed_model": embedder.model_id,
                "embed_dimensions": embedder.dimensions,
            }
        )
    content_hash = "".join(r["content_hash"] for r in rows)
    if (
        not force
        and existing is not None
        and existing["embed_model"] == embedder.model_id
        and existing["chunker_version"] == CHUNKER_VERSION
        and existing_hash == content_hash
    ):
        return {"indexed": False, "reason": "unchanged", "chunks": len(rows)}
    texts = [f"{r['context']}\n{r['text']}" for r in rows]
    vectors: list[list[float]] = []
    for start in range(0, len(texts), EMBED_BATCH):
        vectors.extend(embedder.embed(texts[start : start + EMBED_BATCH], "document"))
    for row, vector in zip(rows, vectors, strict=True):
        row["embedding"] = vector
    now = clock.now()
    with db.transaction(DbContext.system()) as conn:
        repo.archive_index(conn, document.id, now)
        repo.insert_search_document(
            conn,
            {
                **meta,
                "document_id": document.id,
                "department_id": document.department_id,
                "filename": document.filename,
                "uploaded_at": document.created_at,
                "page_count": document.page_count,
                "chunk_count": len(rows),
                "embed_model": embedder.model_id,
                "chunker_version": CHUNKER_VERSION,
            },
            now,
        )
        repo.insert_chunks(conn, rows, now)
    log.info("document_indexed", document_id=str(document.id), chunks=len(rows))
    return {"indexed": True, "chunks": len(rows), "embedModel": embedder.model_id}


def remove_from_index(db: Database, document_id: uuid.UUID, *, clock: Clock = system_clock) -> None:
    """Archive a document's chunks so search and chat no longer return it."""
    with db.transaction(DbContext.system()) as conn:
        repo.archive_index(conn, document_id, clock.now())


def reembed(
    db: Database,
    embedder: Embedder,
    *,
    clock: Clock = system_clock,
    progress: Callable[[int], None] | None = None,
    batch: int = EMBED_BATCH,
) -> int:
    """Re-embed every chunk stored with another embedding model (after a model switch)."""
    done = 0
    while True:
        with db.transaction(DbContext.system()) as conn:
            rows = repo.stale_chunks(conn, embedder.model_id, batch)
        if not rows:
            return done
        vectors = embedder.embed([f"{r['context']}\n{r['text']}" for r in rows], "document")
        with db.transaction(DbContext.system()) as conn:
            repo.update_embeddings(
                conn,
                [(r["id"], v) for r, v in zip(rows, vectors, strict=True)],
                embedder.model_id,
                embedder.dimensions,
                clock.now(),
            )
        done += len(rows)
        if progress:
            progress(done)


def request_reindex(uow: UnitOfWork, mode: ReindexMode, clock: Clock = system_clock) -> uuid.UUID:
    now = clock.now()
    job_id = jobs.enqueue(
        uow.conn,
        REINDEX_JOB_TYPE,
        payload={"mode": mode},
        idempotency_key=f"{REINDEX_JOB_TYPE}:{mode}:{now.isoformat()}",
        requested_by=uow.actor_id,
        max_attempts=3,
        clock=clock,
    )
    uow.audit(
        "search.reindex_requested", "search_index", None, after={"mode": mode, "jobId": str(job_id)}
    )
    return job_id


@dataclass(frozen=True)
class IndexStatus:
    documents: int
    chunks_by_model: dict[str, int]
    current_model: str
    chunker_version: int

    @property
    def stale_chunks(self) -> int:
        return sum(n for model, n in self.chunks_by_model.items() if model != self.current_model)


def index_status(conn: Connection, embedder_model: str) -> IndexStatus:
    return IndexStatus(
        documents=repo.indexed_document_count(conn),
        chunks_by_model=repo.model_counts(conn),
        current_model=embedder_model,
        chunker_version=CHUNKER_VERSION,
    )


# --------------------------------------------------------------------------- search page


@dataclass(frozen=True)
class Hit:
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
    kind: str
    section_title: str | None
    section_kind: str | None
    page_start: int
    page_end: int
    snippet: list[dict[str, Any]]
    boxes: list[dict[str, Any]]
    score: float


@dataclass(frozen=True)
class SearchResults:
    items: list[Hit]
    next_offset: int | None
    facets: dict[str, Any]


def _hit(row: Any, snippet: list[dict[str, Any]], score: float) -> Hit:
    return Hit(
        chunk_id=row["id"],
        document_id=row["document_id"],
        department_id=row["department_id"],
        department_name=row["department_name"],
        document_type=row["document_type"],
        title=row["title"],
        filename=row["filename"],
        vendor_name=row["vendor_name"],
        contract_type=row["contract_type"],
        document_date=row["document_date"],
        contract_id=row["contract_id"],
        invoice_id=row["invoice_id"],
        kind=row["kind"],
        section_title=row["section_title"],
        section_kind=row["section_kind"],
        page_start=row["page_start"],
        page_end=row["page_end"],
        snippet=snippet,
        boxes=list(row["boxes"] or []),
        score=round(score, 6),
    )


def _first_page_with_match(row: Any, snippet: list[dict[str, Any]]) -> int:
    """The page of the first highlighted term (falls back to the chunk's first page)."""
    words = [s["text"].casefold() for s in snippet if s["match"]]
    if not words:
        return int(row["page_start"])
    text = str(row["text"]).casefold()
    position = text.find(words[0])
    for span in row["page_spans"] or []:
        if span["start"] <= position <= span["end"]:
            return int(span["page"])
    return int(row["page_start"])


def search(
    conn: Connection,
    principal: Principal,
    *,
    query: str,
    filters: SearchFilters,
    limit: int,
    offset: int,
    settings: Settings,
    embedder: Embedder | None = None,
    mode: Literal["keyword", "hybrid"] = "keyword",
) -> SearchResults:
    """Full-text search with filters (web search syntax: "quoted phrases", OR, -exclude).
    `hybrid` adds semantically close chunks that do not contain the words."""
    departments = departments_for(principal)
    window = settings.search_max_results
    if offset >= window:
        return SearchResults([], None, {"total": 0, "documentTypes": {}, "departments": []})
    rows = repo.keyword_search(
        conn,
        query=query,
        filters=filters,
        departments=departments,
        limit=min(limit, window - offset) + 1,
        offset=offset,
    )
    facets = repo.keyword_facets(
        conn, query=query, filters=filters, departments=departments, cap=window
    )
    more = len(rows) > limit
    rows = rows[:limit]
    hits = []
    for row in rows:
        snippet = parse_snippet(row["headline"] or "")
        hit = _hit(row, snippet, float(row["rank"]))
        hits.append(_at_page(hit, _first_page_with_match(row, snippet)))
    if mode == "hybrid" and embedder is not None and offset == 0:
        seen = {h.chunk_id for h in hits}
        extra_ids = repo.vector_candidates(
            conn,
            vector=embedder.embed([query], "query")[0],
            embed_model=embedder.model_id,
            departments=departments,
            limit=10,
        )
        extra = repo.chunks_by_ids(conn, [i for i in extra_ids if i not in seen], departments)
        for chunk_id in extra_ids:
            extra_row = extra.get(chunk_id)
            if extra_row is None or not _matches(extra_row, filters):
                continue
            preview = [{"text": str(extra_row["text"])[:220], "match": False}]
            hits.append(_hit(extra_row, preview, 0.0))
    return SearchResults(hits, offset + limit if more else None, facets)


def _at_page(hit: Hit, page: int) -> Hit:
    """Results open at the page of the first match, not the chunk's first page."""
    boxes = [b for b in hit.boxes if b.get("page") == page] or hit.boxes
    return replace(hit, page_start=page, boxes=boxes)


def _matches(row: Any, filters: SearchFilters) -> bool:
    checks = [
        filters.department_id is None or row["department_id"] == filters.department_id,
        filters.document_type is None or row["document_type"] == filters.document_type,
        filters.contract_type is None or row["contract_type"] == filters.contract_type,
        filters.section_kind is None or row["section_kind"] == filters.section_kind,
        filters.chunk_kind is None or row["kind"] == filters.chunk_kind,
        not filters.vendor
        or (row["vendor_name"] or "").casefold().find(filters.vendor.casefold()) >= 0,
        filters.date_from is None
        or (row["document_date"] is not None and row["document_date"] >= filters.date_from),
        filters.date_to is None
        or (row["document_date"] is not None and row["document_date"] <= filters.date_to),
        filters.uploaded_from is None or row["uploaded_at"] >= filters.uploaded_from,
        filters.uploaded_to is None or row["uploaded_at"] <= filters.uploaded_to,
    ]
    return all(checks)


# --------------------------------------------------------------------------- retrieval


@dataclass(frozen=True)
class RetrievedChunk:
    ref: str
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    department_id: uuid.UUID
    document_type: str
    title: str | None
    filename: str
    contract_id: uuid.UUID | None
    invoice_id: uuid.UUID | None
    section_title: str | None
    page_start: int
    page_end: int
    text: str
    page_spans: list[dict[str, int]]
    boxes: list[dict[str, Any]]
    score: float

    @property
    def label(self) -> str:
        parts = [self.title or self.filename, self.filename]
        if self.section_title:
            parts.append(self.section_title)
        return " | ".join(dict.fromkeys(parts))

    def prompt_text(self) -> str:
        """The chunk text with "[page N]" markers, so answers can cite the exact page."""
        parts = []
        for span in self.page_spans:
            parts.append(f"[page {span['page']}]")
            parts.append(self.text[span["start"] : span["end"]])
        return "\n".join(parts) if parts else self.text

    def page_of(self, needle: str) -> int | None:
        position = self.text.casefold().find(needle.casefold())
        if position < 0:
            return None
        for span in self.page_spans:
            if span["start"] <= position <= span["end"]:
                return int(span["page"])
        return self.page_start


@dataclass(frozen=True)
class Retrieval:
    chunks: list[RetrievedChunk]
    vector_hits: int
    keyword_hits: int
    fused: int
    reranker: str


def retrieve(
    conn: Connection,
    departments: Sequence[uuid.UUID] | None,
    question: str,
    *,
    embedder: Embedder,
    reranker: Reranker,
    candidates_per_leg: int,
    top_k: int,
) -> Retrieval:
    """Hybrid retrieval with the access filter inside both SQL legs."""
    vector_ids = repo.vector_candidates(
        conn,
        vector=embedder.embed([question], "query")[0],
        embed_model=embedder.model_id,
        departments=departments,
        limit=candidates_per_leg,
    )
    tsquery = or_tsquery(question)
    keyword_ids = (
        repo.fts_candidates(
            conn, tsquery=tsquery, departments=departments, limit=candidates_per_leg
        )
        if tsquery
        else []
    )
    fused = reciprocal_rank_fusion([vector_ids, keyword_ids])[:RERANK_POOL]
    rows = repo.chunks_by_ids(conn, [chunk_id for chunk_id, _ in fused], departments)
    pool = [(rows[chunk_id], score) for chunk_id, score in fused if chunk_id in rows]
    ranked = reranker.rerank(
        question, [f"{row['context']}\n{row['text']}" for row, _ in pool], top_k
    )
    chunks = []
    for position, result in enumerate(ranked[:top_k], start=1):
        row, _score = pool[result.index]
        chunks.append(
            RetrievedChunk(
                ref=f"S{position}",
                chunk_id=row["id"],
                document_id=row["document_id"],
                department_id=row["department_id"],
                document_type=row["document_type"],
                title=row["title"],
                filename=row["filename"],
                contract_id=row["contract_id"],
                invoice_id=row["invoice_id"],
                section_title=row["section_title"],
                page_start=row["page_start"],
                page_end=row["page_end"],
                text=row["text"],
                page_spans=list(row["page_spans"] or []),
                boxes=list(row["boxes"] or []),
                score=round(float(result.score), 6),
            )
        )
    return Retrieval(chunks, len(vector_ids), len(keyword_ids), len(fused), reranker.model_id)


__all__ = [
    "DOCUMENT_TYPES",
    "REINDEX_JOB_TYPE",
    "SECTION_KINDS",
    "Hit",
    "IndexStatus",
    "Retrieval",
    "RetrievedChunk",
    "SearchFilters",
    "SearchResults",
    "archive_index_for",
    "departments_for",
    "index_document",
    "index_status",
    "reembed",
    "remove_from_index",
    "request_reindex",
    "retrieve",
    "search",
]


def archive_index_for(conn: Connection, document_id: uuid.UUID, now: datetime) -> None:
    """Archive a document's chunks inside the caller's transaction (retention)."""
    repo.archive_index(conn, document_id, now)
