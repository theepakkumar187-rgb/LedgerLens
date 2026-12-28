"""SQL for documents, document pages and pipeline runs. No business rules here.

Every query runs in the caller's transaction, so row-level security applies to the caller.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id

_UPDATABLE = frozenset(
    {
        "pdf_storage_key",
        "status",
        "status_reason",
        "document_type",
        "language",
        "page_count",
        "has_text_layer",
        "ocr_status",
        "scan_status",
        "near_duplicate_of",
        "near_duplicate_score",
        "shingle_sketch",
        "sections",
        "flags",
        "classification",
        "job_id",
        "processed_at",
        "cost_estimate",
        "cost_approved_by",
        "cost_approved_at",
    }
)
_JSON_COLUMNS = frozenset({"sections", "flags", "classification", "cost_estimate"})

DOCUMENT_COLUMNS = (
    "d.id, d.department_id, dep.code AS department_code, dep.name AS department_name,"
    " d.filename, d.mime_type, d.size_bytes, d.sha256, d.storage_key, d.pdf_storage_key,"
    " d.source, d.status, d.status_reason, d.document_type, d.language, d.page_count,"
    " d.has_text_layer, d.ocr_status, d.scan_status, d.near_duplicate_of, d.near_duplicate_score,"
    " d.sections, d.flags, d.classification, d.uploaded_by, d.job_id, d.processed_at,"
    " d.cost_estimate, d.cost_approved_by, d.cost_approved_at, d.parent_document_id,"
    " d.parent_first_page, d.created_at, d.updated_at, d.row_version"
)
_FROM = " FROM documents d JOIN departments dep ON dep.id = d.department_id"


def department(conn: Connection, department_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text("SELECT id, code, name FROM departments WHERE id = :id AND archived_at IS NULL"),
            {"id": department_id},
        )
        .mappings()
        .first()
    )


def department_by_code(conn: Connection, code: str) -> RowMapping | None:
    return (
        conn.execute(
            text("SELECT id, code, name FROM departments WHERE code = :code"), {"code": code}
        )
        .mappings()
        .first()
    )


def insert_document(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID | None:
    """Insert a document; None when the department already has a live file with this hash."""
    document_id = new_id()
    values = {"parent_document_id": None, "parent_first_page": None, **values}
    inserted = conn.execute(
        text(
            "INSERT INTO documents (id, department_id, filename, mime_type, size_bytes, sha256,"
            " storage_key, source, status, scan_status, uploaded_by, parent_document_id,"
            " parent_first_page, created_at, updated_at, created_by, updated_by)"
            " VALUES (:id, :department_id, :filename, :mime_type, :size_bytes, :sha256,"
            " :storage_key, :source, 'received', 'pending', :uploaded_by, :parent_document_id,"
            " :parent_first_page, :now, :now, :uploaded_by, :uploaded_by)"
            " ON CONFLICT (department_id, sha256) WHERE archived_at IS NULL DO NOTHING"
            " RETURNING id"
        ),
        {**values, "id": document_id, "now": now},
    ).scalar_one_or_none()
    return document_id if inserted is not None else None


def get_document(conn: Connection, document_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text(f"SELECT {DOCUMENT_COLUMNS}{_FROM} WHERE d.id = :id AND d.archived_at IS NULL"),
            {"id": document_id},
        )
        .mappings()
        .first()
    )


def find_by_sha(conn: Connection, department_id: uuid.UUID, sha256: str) -> RowMapping | None:
    return (
        conn.execute(
            text(
                f"SELECT {DOCUMENT_COLUMNS}{_FROM} WHERE d.department_id = :dep"
                " AND d.sha256 = :sha AND d.archived_at IS NULL"
            ),
            {"dep": department_id, "sha": sha256},
        )
        .mappings()
        .first()
    )


def update_document(
    conn: Connection,
    document_id: uuid.UUID,
    values: dict[str, Any],
    *,
    now: datetime,
    actor: uuid.UUID | None = None,
) -> None:
    unknown = set(values) - _UPDATABLE
    if unknown:
        raise ValueError(f"not updatable: {sorted(unknown)}")
    if not values:
        return
    assignments = []
    params: dict[str, Any] = {"id": document_id, "now": now, "actor": actor}
    for index, (column, value) in enumerate(sorted(values.items())):
        key = f"v{index}"
        if column in _JSON_COLUMNS:
            assignments.append(f"{column} = CAST(:{key} AS jsonb)")
            params[key] = dumps(value) if value is not None else None
        else:
            assignments.append(f"{column} = :{key}")
            params[key] = value
    conn.execute(
        text(
            f"UPDATE documents SET {', '.join(assignments)}, updated_at = :now,"  # noqa: S608
            " updated_by = coalesce(:actor, updated_by), row_version = row_version + 1"
            " WHERE id = :id"
        ),
        params,
    )


def list_documents(
    conn: Connection,
    *,
    status: str | None,
    document_type: str | None,
    uploaded_by: uuid.UUID | None,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    clauses = ["d.archived_at IS NULL"]
    params: dict[str, Any] = {"limit": limit}
    if status:
        clauses.append("d.status = :status")
        params["status"] = status
    if document_type:
        clauses.append("d.document_type = :document_type")
        params["document_type"] = document_type
    if uploaded_by:
        clauses.append("d.uploaded_by = :uploaded_by")
        params["uploaded_by"] = uploaded_by
    if after:
        clauses.append("(d.created_at, d.id) < (:after_ts, :after_id)")
        params["after_ts"], params["after_id"] = after
    sql = (
        f"SELECT {DOCUMENT_COLUMNS}{_FROM} WHERE {' AND '.join(clauses)}"
        " ORDER BY d.created_at DESC, d.id DESC LIMIT :limit"
    )
    return list(conn.execute(text(sql), params).mappings().all())


def children_of(conn: Connection, document_id: uuid.UUID) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                f"SELECT {DOCUMENT_COLUMNS}{_FROM} WHERE d.parent_document_id = :id"
                " AND d.archived_at IS NULL ORDER BY d.parent_first_page, d.id"
            ),
            {"id": document_id},
        )
        .mappings()
        .all()
    )


def near_duplicate_candidates(
    conn: Connection, department_id: uuid.UUID, exclude_id: uuid.UUID, limit: int = 2000
) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT id, shingle_sketch FROM documents WHERE department_id = :dep"
                " AND id <> :id AND archived_at IS NULL AND shingle_sketch IS NOT NULL"
                " AND cardinality(shingle_sketch) > 0 ORDER BY created_at DESC LIMIT :limit"
            ),
            {"dep": department_id, "id": exclude_id, "limit": limit},
        )
        .mappings()
        .all()
    )


# --------------------------------------------------------------------------- pages


def replace_pages(
    conn: Connection,
    document_id: uuid.UUID,
    department_id: uuid.UUID,
    pages: list[dict[str, Any]],
    now: datetime,
) -> None:
    """Upsert page rows (re-running layout overwrites them; rows are never deleted)."""
    for page in pages:
        conn.execute(
            text(
                "INSERT INTO document_pages (id, document_id, department_id, page_number, width,"
                " height, text, words, has_text_layer, ocr_status, ocr_confidence, created_at,"
                " updated_at)"
                " VALUES (:id, :document_id, :department_id, :page_number, :width, :height, :text,"
                " CAST(:words AS jsonb), :has_text_layer, :ocr_status, :ocr_confidence, :now,"
                " :now)"
                " ON CONFLICT (document_id, page_number) DO UPDATE SET width = EXCLUDED.width,"
                " height = EXCLUDED.height, text = EXCLUDED.text, words = EXCLUDED.words,"
                " has_text_layer = EXCLUDED.has_text_layer, ocr_status = EXCLUDED.ocr_status,"
                " ocr_confidence = EXCLUDED.ocr_confidence, updated_at = EXCLUDED.updated_at,"
                " row_version = document_pages.row_version + 1"
            ),
            {
                **page,
                "words": dumps(page["words"]),
                "id": new_id(),
                "document_id": document_id,
                "department_id": department_id,
                "now": now,
            },
        )


def get_pages(conn: Connection, document_id: uuid.UUID) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT page_number, width, height, text, words, has_text_layer, ocr_status,"
                " ocr_confidence FROM document_pages WHERE document_id = :id"
                " ORDER BY page_number"
            ),
            {"id": document_id},
        )
        .mappings()
        .all()
    )


# --------------------------------------------------------------------------- pipeline runs


def insert_run(
    conn: Connection,
    *,
    document_id: uuid.UUID,
    department_id: uuid.UUID,
    job_id: uuid.UUID | None,
    pipeline_key: str,
    now: datetime,
) -> uuid.UUID:
    run_id = new_id()
    conn.execute(
        text(
            "INSERT INTO pipeline_runs (id, document_id, department_id, job_id, pipeline_key,"
            " status, started_at, created_at, updated_at)"
            " VALUES (:id, :document_id, :department_id, :job_id, :key, 'running', :now, :now,"
            " :now)"
        ),
        {
            "id": run_id,
            "document_id": document_id,
            "department_id": department_id,
            "job_id": job_id,
            "key": pipeline_key,
            "now": now,
        },
    )
    return run_id


def update_run(
    conn: Connection,
    run_id: uuid.UUID,
    *,
    status: str,
    current_step: str | None,
    steps: list[dict[str, Any]],
    error: str | None,
    finished: datetime | None,
    now: datetime,
) -> None:
    conn.execute(
        text(
            "UPDATE pipeline_runs SET status = :status, current_step = :step,"
            " steps = CAST(:steps AS jsonb), error = :error, finished_at = :finished,"
            " updated_at = :now, row_version = row_version + 1 WHERE id = :id"
        ),
        {
            "id": run_id,
            "status": status,
            "step": current_step,
            "steps": dumps(steps),
            "error": error,
            "finished": finished,
            "now": now,
        },
    )


def latest_run(conn: Connection, document_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text(
                "SELECT id, job_id, status, current_step, steps, error, started_at, finished_at"
                " FROM pipeline_runs WHERE document_id = :id ORDER BY started_at DESC LIMIT 1"
            ),
            {"id": document_id},
        )
        .mappings()
        .first()
    )


# --------------------------------------------------------------------------- retention


def retention_candidates(
    conn: Connection,
    document_type: str,
    cutoff: datetime,
    limit: int,
    department_ids: list[uuid.UUID] | None = None,
) -> list[RowMapping]:
    """Live documents of a type uploaded before the cutoff that are not being processed."""
    return list(
        conn.execute(
            text(
                "SELECT id, department_id, filename, created_at FROM documents"
                " WHERE archived_at IS NULL AND document_type = :type AND created_at < :cutoff"
                " AND status NOT IN ('received', 'processing', 'awaiting_approval')"
                " AND (CAST(:deps AS uuid[]) IS NULL OR department_id = ANY(CAST(:deps AS uuid[])))"
                " ORDER BY created_at, id LIMIT :limit"
            ),
            {"type": document_type, "cutoff": cutoff, "limit": limit, "deps": department_ids},
        )
        .mappings()
        .all()
    )


def count_retention_candidates(conn: Connection, document_type: str, cutoff: datetime) -> int:
    return int(
        conn.execute(
            text(
                "SELECT count(*) FROM documents"
                " WHERE archived_at IS NULL AND document_type = :type AND created_at < :cutoff"
                " AND status NOT IN ('received', 'processing', 'awaiting_approval')"
            ),
            {"type": document_type, "cutoff": cutoff},
        ).scalar_one()
    )


def archive_document(
    conn: Connection,
    document_id: uuid.UUID,
    *,
    reason: str,
    retention_rule_id: uuid.UUID | None,
    actor: uuid.UUID | None,
    now: datetime,
) -> bool:
    row = conn.execute(
        text(
            "UPDATE documents SET archived_at = :now, archived_by = :actor,"
            " archive_reason = :reason, retention_rule_id = :rule,"
            " updated_at = :now, updated_by = :actor,"
            " row_version = row_version + 1 WHERE id = :id AND archived_at IS NULL RETURNING id"
        ),
        {
            "id": document_id,
            "now": now,
            "actor": actor,
            "reason": reason,
            "rule": retention_rule_id,
        },
    ).first()
    return row is not None
