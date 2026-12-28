"""SQL for the search index: indexed documents, chunks, full-text and vector queries.

Every read takes `departments`: None means all departments (Admin, Finance, system), otherwise
only chunks tagged with one of those departments are returned. The filter is part of each
query, so restricted chunks never leave the database; RLS is the backstop.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id
from ledgerlens.modules.search.domain import HIGHLIGHT_END, HIGHLIGHT_START, SearchFilters

CHUNK_COLUMNS = (
    "c.id, c.document_id, c.department_id, dep.name AS department_name, c.chunk_no, c.kind,"
    " c.section_title, c.section_kind, c.page_start, c.page_end, c.context, c.text,"
    " c.page_spans, c.boxes, c.token_count, c.embed_model, sd.document_type, sd.title,"
    " sd.filename, sd.vendor_name, sd.contract_type, sd.document_date, sd.contract_id,"
    " sd.invoice_id, sd.uploaded_at"
)
_FROM = (
    " FROM document_chunks c"
    " JOIN search_documents sd ON sd.document_id = c.document_id AND sd.archived_at IS NULL"
    " JOIN departments dep ON dep.id = c.department_id"
)


def vector_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(f"{v:.7g}" for v in vector) + "]"


def _access(departments: Sequence[uuid.UUID] | None, params: dict[str, Any]) -> str:
    """The access filter on the chunk's department tag."""
    if departments is None:
        return "TRUE"
    params["access_departments"] = list(departments)
    return "c.department_id = ANY(CAST(:access_departments AS uuid[]))"


def _filters(filters: SearchFilters, params: dict[str, Any]) -> list[str]:
    clauses = []
    if filters.department_id:
        clauses.append("c.department_id = :f_department")
        params["f_department"] = filters.department_id
    if filters.document_type:
        clauses.append("sd.document_type = :f_type")
        params["f_type"] = filters.document_type
    if filters.contract_type:
        clauses.append("sd.contract_type = :f_contract_type")
        params["f_contract_type"] = filters.contract_type
    if filters.vendor:
        clauses.append("sd.vendor_name ILIKE :f_vendor ESCAPE '\\'")
        escaped = filters.vendor.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params["f_vendor"] = f"%{escaped}%"
    if filters.date_from:
        clauses.append("sd.document_date >= :f_date_from")
        params["f_date_from"] = filters.date_from
    if filters.date_to:
        clauses.append("sd.document_date <= :f_date_to")
        params["f_date_to"] = filters.date_to
    if filters.uploaded_from:
        clauses.append("sd.uploaded_at >= :f_up_from")
        params["f_up_from"] = filters.uploaded_from
    if filters.uploaded_to:
        clauses.append("sd.uploaded_at <= :f_up_to")
        params["f_up_to"] = filters.uploaded_to
    if filters.section_kind:
        clauses.append("c.section_kind = :f_section")
        params["f_section"] = filters.section_kind
    if filters.chunk_kind:
        clauses.append("c.kind = :f_kind")
        params["f_kind"] = filters.chunk_kind
    return clauses


# --------------------------------------------------------------------------- writes


def search_document_for(conn: Connection, document_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text(
                "SELECT id, document_id, embed_model, chunker_version, chunk_count, indexed_at"
                " FROM search_documents WHERE document_id = :id AND archived_at IS NULL"
            ),
            {"id": document_id},
        )
        .mappings()
        .first()
    )


def content_hash_for(conn: Connection, document_id: uuid.UUID) -> str | None:
    value = conn.execute(
        text(
            "SELECT string_agg(content_hash, '' ORDER BY chunk_no) FROM document_chunks"
            " WHERE document_id = :id AND archived_at IS NULL"
        ),
        {"id": document_id},
    ).scalar_one_or_none()
    return str(value) if value is not None else None


def archive_index(conn: Connection, document_id: uuid.UUID, now: datetime) -> None:
    for table in ("document_chunks", "search_documents"):
        conn.execute(
            text(
                f"UPDATE {table} SET archived_at = :now, updated_at = :now,"  # noqa: S608
                " row_version = row_version + 1 WHERE document_id = :id AND archived_at IS NULL"
            ),
            {"id": document_id, "now": now},
        )


def insert_search_document(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    row_id = new_id()
    conn.execute(
        text(
            "INSERT INTO search_documents (id, document_id, department_id, document_type, title,"
            " filename, vendor_name, contract_type, document_date, contract_id, invoice_id,"
            " uploaded_at, page_count, chunk_count, embed_model, chunker_version, indexed_at,"
            " created_at, updated_at)"
            " VALUES (:id, :document_id, :department_id, :document_type, :title, :filename,"
            " :vendor_name, :contract_type, :document_date, :contract_id, :invoice_id,"
            " :uploaded_at, :page_count, :chunk_count, :embed_model, :chunker_version, :now,"
            " :now, :now)"
        ),
        {**values, "id": row_id, "now": now},
    )
    return row_id


def insert_chunks(conn: Connection, rows: list[dict[str, Any]], now: datetime) -> None:
    if not rows:
        return
    conn.execute(
        text(
            "INSERT INTO document_chunks (id, document_id, department_id, chunk_no, kind,"
            " section_title, section_kind, page_start, page_end, context, text, page_spans,"
            " boxes, token_count, content_hash, embed_model, embed_dimensions, embedding,"
            " created_at, updated_at)"
            " VALUES (:id, :document_id, :department_id, :chunk_no, :kind, :section_title,"
            " :section_kind, :page_start, :page_end, :context, :text, CAST(:page_spans AS jsonb),"
            " CAST(:boxes AS jsonb), :token_count, :content_hash, :embed_model,"
            " :embed_dimensions, CAST(:embedding AS vector), :now, :now)"
        ),
        [
            {
                **row,
                "id": new_id(),
                "page_spans": dumps(row["page_spans"]),
                "boxes": dumps(row["boxes"]),
                "embedding": vector_literal(row["embedding"]),
                "now": now,
            }
            for row in rows
        ],
    )


def stale_chunks(conn: Connection, embed_model: str, limit: int) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT id, document_id, context, text FROM document_chunks"
                " WHERE archived_at IS NULL AND embed_model <> :model ORDER BY id LIMIT :limit"
            ),
            {"model": embed_model, "limit": limit},
        )
        .mappings()
        .all()
    )


def update_embeddings(
    conn: Connection,
    rows: list[tuple[uuid.UUID, Sequence[float]]],
    embed_model: str,
    dimensions: int,
    now: datetime,
) -> None:
    if not rows:
        return
    conn.execute(
        text(
            "UPDATE document_chunks SET embedding = CAST(:embedding AS vector),"
            " embed_model = :model, embed_dimensions = :dims, updated_at = :now,"
            " row_version = row_version + 1 WHERE id = :id"
        ),
        [
            {
                "id": chunk_id,
                "embedding": vector_literal(vector),
                "model": embed_model,
                "dims": dimensions,
                "now": now,
            }
            for chunk_id, vector in rows
        ],
    )
    conn.execute(
        text(
            "UPDATE search_documents sd SET embed_model = :model, updated_at = :now,"
            " row_version = row_version + 1 WHERE sd.archived_at IS NULL"
            " AND sd.embed_model <> :model AND NOT EXISTS (SELECT 1 FROM document_chunks c"
            " WHERE c.document_id = sd.document_id AND c.archived_at IS NULL"
            " AND c.embed_model <> :model)"
        ),
        {"model": embed_model, "now": now},
    )


def model_counts(conn: Connection) -> dict[str, int]:
    rows = conn.execute(
        text(
            "SELECT embed_model, count(*) FROM document_chunks WHERE archived_at IS NULL"
            " GROUP BY embed_model ORDER BY embed_model"
        )
    ).all()
    return {str(r[0]): int(r[1]) for r in rows}


def indexed_document_count(conn: Connection) -> int:
    return int(
        conn.execute(
            text("SELECT count(*) FROM search_documents WHERE archived_at IS NULL")
        ).scalar_one()
    )


# --------------------------------------------------------------------------- search page


def keyword_search(
    conn: Connection,
    *,
    query: str,
    filters: SearchFilters,
    departments: Sequence[uuid.UUID] | None,
    limit: int,
    offset: int,
) -> list[RowMapping]:
    params: dict[str, Any] = {"q": query, "limit": limit, "offset": offset}
    where = [
        "c.archived_at IS NULL",
        "c.tsv @@ websearch_to_tsquery('english', :q)",
        _access(departments, params),
        *_filters(filters, params),
    ]
    sql = (
        f"SELECT {CHUNK_COLUMNS},"
        " ts_rank_cd(c.tsv, websearch_to_tsquery('english', :q)) AS rank,"
        " ts_headline('english', c.text, websearch_to_tsquery('english', :q),"
        f" 'StartSel={HIGHLIGHT_START}, StopSel={HIGHLIGHT_END}, MaxFragments=2, MaxWords=28,"
        ' MinWords=10, FragmentDelimiter=" ... "\') AS headline'
        f"{_FROM} WHERE {' AND '.join(where)}"
        " ORDER BY rank DESC, sd.filename, c.chunk_no LIMIT :limit OFFSET :offset"
    )
    return list(conn.execute(text(sql), params).mappings().all())


def keyword_facets(
    conn: Connection,
    *,
    query: str,
    filters: SearchFilters,
    departments: Sequence[uuid.UUID] | None,
    cap: int,
) -> dict[str, Any]:
    params: dict[str, Any] = {"q": query, "cap": cap}
    where = [
        "c.archived_at IS NULL",
        "c.tsv @@ websearch_to_tsquery('english', :q)",
        _access(departments, params),
        *_filters(filters, params),
    ]
    rows = (
        conn.execute(
            text(
                "SELECT sd.document_type, c.department_id, dep.name AS department_name,"
                f" count(*) AS n, count(DISTINCT c.document_id) AS docs{_FROM}"
                f" WHERE {' AND '.join(where)}"
                " GROUP BY sd.document_type, c.department_id, dep.name"
            ),
            params,
        )
        .mappings()
        .all()
    )
    by_type: dict[str, int] = {}
    by_department: dict[str, dict[str, Any]] = {}
    total = 0
    for row in rows:
        total += int(row["n"])
        by_type[row["document_type"]] = by_type.get(row["document_type"], 0) + int(row["n"])
        entry = by_department.setdefault(
            str(row["department_id"]),
            {"id": row["department_id"], "name": row["department_name"], "count": 0},
        )
        entry["count"] += int(row["n"])
    return {
        "total": min(total, cap),
        "totalCapped": total > cap,
        "documentTypes": by_type,
        "departments": sorted(by_department.values(), key=lambda d: str(d["name"])),
    }


# --------------------------------------------------------------------------- retrieval


def fts_candidates(
    conn: Connection,
    *,
    tsquery: str,
    departments: Sequence[uuid.UUID] | None,
    limit: int,
) -> list[uuid.UUID]:
    params: dict[str, Any] = {"q": tsquery, "limit": limit}
    sql = (  # the access filter is a fixed clause with bound parameters
        "SELECT c.id FROM document_chunks c"  # noqa: S608
        " JOIN search_documents sd ON sd.document_id = c.document_id AND sd.archived_at IS NULL"
        " WHERE c.archived_at IS NULL AND c.tsv @@ to_tsquery('english', :q)"
        f" AND {_access(departments, params)}"
        " ORDER BY ts_rank_cd(c.tsv, to_tsquery('english', :q)) DESC, sd.filename, c.chunk_no"
        " LIMIT :limit"
    )
    return [r[0] for r in conn.execute(text(sql), params).all()]


def vector_candidates(
    conn: Connection,
    *,
    vector: Sequence[float],
    embed_model: str,
    departments: Sequence[uuid.UUID] | None,
    limit: int,
) -> list[uuid.UUID]:
    """Nearest chunks by cosine distance. For callers limited to some departments the search
    is exact over their chunks (filter first, then sort), so an approximate index can never
    return fewer allowed chunks than exist; callers who see everything use the HNSW index."""
    params: dict[str, Any] = {"v": vector_literal(vector), "model": embed_model, "limit": limit}
    if departments is None:
        conn.execute(
            text("SELECT set_config('hnsw.ef_search', :ef, true)"),
            {"ef": str(max(100, limit * 4))},
        )
        sql = (  # the access filter is a fixed clause with bound parameters
            "SELECT c.id FROM document_chunks c"
            " JOIN search_documents sd ON sd.document_id = c.document_id"
            " AND sd.archived_at IS NULL"
            " WHERE c.archived_at IS NULL AND c.embed_model = :model"
            " ORDER BY c.embedding <=> CAST(:v AS vector), sd.filename, c.chunk_no LIMIT :limit"
        )
        return [r[0] for r in conn.execute(text(sql), params).all()]
    sql = (
        "WITH allowed AS MATERIALIZED ("  # noqa: S608
        " SELECT c.id, c.embedding, c.chunk_no, sd.filename FROM document_chunks c"
        " JOIN search_documents sd ON sd.document_id = c.document_id AND sd.archived_at IS NULL"
        " WHERE c.archived_at IS NULL AND c.embed_model = :model"
        f" AND {_access(departments, params)})"
        " SELECT id FROM allowed ORDER BY embedding <=> CAST(:v AS vector), filename, chunk_no"
        " LIMIT :limit"
    )
    return [r[0] for r in conn.execute(text(sql), params).all()]


def chunks_by_ids(
    conn: Connection, ids: Sequence[uuid.UUID], departments: Sequence[uuid.UUID] | None
) -> dict[uuid.UUID, RowMapping]:
    if not ids:
        return {}
    params: dict[str, Any] = {"ids": list(ids)}
    sql = (
        f"SELECT {CHUNK_COLUMNS}{_FROM} WHERE c.id = ANY(CAST(:ids AS uuid[]))"
        f" AND c.archived_at IS NULL AND {_access(departments, params)}"
    )
    return {r["id"]: r for r in conn.execute(text(sql), params).mappings().all()}
