"""SQL for contracts, contract fields, clauses, field edits and the review queue.

Queries run in the caller's transaction, so row-level security limits every result to the
caller's departments. Dynamic SQL fragments come only from fixed whitelists in this module.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id

CONTRACT_COLUMNS = (
    "c.id, c.document_id, c.department_id, dep.code AS department_code,"
    " dep.name AS department_name, d.filename, d.page_count, c.family_id, c.family_key,"
    " c.parent_id, c.version_no, c.is_head, c.extraction_schema_version, c.status, c.title,"
    " c.contract_number, c.contract_type, c.document_kind, c.vendor_name, c.customer_name,"
    " c.effective_date, c.end_date, c.auto_renew, c.renewal_term_months, c.notice_period_days,"
    " c.annual_value_amount, c.annual_value_currency, c.payment_terms_days, c.governing_law,"
    " c.min_confidence, c.review_count, c.model_id, c.prompt_version, c.input_hash,"
    " c.created_at, c.updated_at, c.row_version,"
    " contract_next_renewal(c.end_date, c.auto_renew, c.renewal_term_months,"
    " CAST(:today AS date))"
    " AS renewal_date,"
    " (SELECT count(*) FROM contracts v WHERE v.family_id = c.family_id"
    " AND v.archived_at IS NULL) AS version_count"
)
_FROM = (
    " FROM contracts c JOIN departments dep ON dep.id = c.department_id"
    " JOIN documents d ON d.id = c.document_id"
)
FIELD_COLUMNS = (
    "f.id, f.contract_id, f.department_id, f.name, f.value_type, f.value, f.page, f.quote,"
    " f.bbox, f.confidence, f.confidence_factors, f.model_id, f.prompt_version, f.input_hash,"
    " f.source, f.status, f.review_reasons, f.proposed_value, f.proposed_page, f.proposed_quote,"
    " f.created_at, f.updated_at, f.updated_by, f.row_version"
)

SUMMARY_COLUMNS = (
    "title",
    "contract_number",
    "contract_type",
    "document_kind",
    "vendor_name",
    "customer_name",
    "effective_date",
    "end_date",
    "auto_renew",
    "renewal_term_months",
    "notice_period_days",
    "annual_value_amount",
    "annual_value_currency",
    "payment_terms_days",
    "governing_law",
)
_CONTRACT_UPDATABLE = frozenset(
    {
        *SUMMARY_COLUMNS,
        "parent_id",
        "version_no",
        "is_head",
        "status",
        "min_confidence",
        "review_count",
    }
)


# --------------------------------------------------------------------------- families


def lock_family(conn: Connection, department_id: uuid.UUID, family_key: str) -> None:
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"contracts:{department_id}:{family_key}"},
    )


def find_family_id(conn: Connection, department_id: uuid.UUID, family_key: str) -> uuid.UUID | None:
    value = conn.execute(
        text(
            "SELECT family_id FROM contracts WHERE department_id = :dep AND family_key = :key"
            " AND archived_at IS NULL ORDER BY version_no LIMIT 1"
        ),
        {"dep": department_id, "key": family_key},
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value is not None else None


def contract_id_for_document(conn: Connection, document_id: uuid.UUID) -> uuid.UUID | None:
    value = conn.execute(
        text("SELECT id FROM contracts WHERE document_id = :id"), {"id": document_id}
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value is not None else None


def family_members(conn: Connection, family_id: uuid.UUID) -> list[RowMapping]:
    """Versions of a family with their own effective date (for ordering)."""
    return list(
        conn.execute(
            text(
                "SELECT c.id, c.version_no, c.created_at, c.department_id,"
                " (SELECT f.value #>> '{}' FROM contract_fields f WHERE f.contract_id = c.id"
                "  AND f.name = 'effective_date') AS own_effective_date"
                " FROM contracts c WHERE c.family_id = :family AND c.archived_at IS NULL"
                " ORDER BY c.version_no"
            ),
            {"family": family_id},
        )
        .mappings()
        .all()
    )


def max_version(conn: Connection, family_id: uuid.UUID) -> int:
    value = conn.execute(
        text("SELECT coalesce(max(version_no), 0) FROM contracts WHERE family_id = :f"),
        {"f": family_id},
    ).scalar_one()
    return int(value)


def insert_contract(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    contract_id = new_id()
    conn.execute(
        text(
            "INSERT INTO contracts (id, document_id, department_id, family_id, family_key,"
            " version_no, is_head, extraction_schema_version, status, model_id, prompt_version,"
            " input_hash, created_at, updated_at)"
            " VALUES (:id, :document_id, :department_id, :family_id, :family_key, :version_no,"
            " false, :schema_version, 'in_review', :model_id, :prompt_version, :input_hash, :now,"
            " :now)"
        ),
        {**values, "id": contract_id, "now": now},
    )
    return contract_id


def update_contract(
    conn: Connection, contract_id: uuid.UUID, values: dict[str, Any], now: datetime
) -> None:
    unknown = set(values) - _CONTRACT_UPDATABLE
    if unknown:
        raise ValueError(f"not updatable: {sorted(unknown)}")
    if not values:
        return
    assignments = [f"{column} = :v{i}" for i, column in enumerate(sorted(values))]
    params: dict[str, Any] = {f"v{i}": values[c] for i, c in enumerate(sorted(values))}
    conn.execute(
        text(
            f"UPDATE contracts SET {', '.join(assignments)}, updated_at = :now,"  # noqa: S608
            " row_version = row_version + 1 WHERE id = :id"
        ),
        {**params, "id": contract_id, "now": now},
    )


def insert_field(
    conn: Connection,
    *,
    contract_id: uuid.UUID,
    department_id: uuid.UUID,
    values: dict[str, Any],
    now: datetime,
) -> uuid.UUID:
    field_id = new_id()
    conn.execute(
        text(
            "INSERT INTO contract_fields (id, contract_id, department_id, name, value_type, value,"
            " page, quote, bbox, confidence, confidence_factors, model_id, prompt_version,"
            " input_hash, source, status, review_reasons, proposed_value, proposed_page,"
            " proposed_quote, created_at, updated_at)"
            " VALUES (:id, :contract_id, :department_id, :name, :value_type,"
            " CAST(:value AS jsonb), :page, :quote, CAST(:bbox AS jsonb), :confidence,"
            " CAST(:factors AS jsonb), :model_id, :prompt_version, :input_hash, 'ai', :status,"
            " CAST(:reasons AS jsonb), CAST(:proposed_value AS jsonb), :proposed_page,"
            " :proposed_quote, :now, :now)"
        ),
        {
            "id": field_id,
            "contract_id": contract_id,
            "department_id": department_id,
            "name": values["name"],
            "value_type": values["value_type"],
            "value": _json_or_null(values["value"]),
            "page": values["page"],
            "quote": values["quote"],
            "bbox": _json_or_null(values["bbox"]),
            "confidence": values["confidence"],
            "factors": dumps(values["factors"]),
            "model_id": values["model_id"],
            "prompt_version": values["prompt_version"],
            "input_hash": values["input_hash"],
            "status": values["status"],
            "reasons": dumps(list(values["reasons"])),
            "proposed_value": _json_or_null(values["proposed_value"]),
            "proposed_page": values["proposed_page"],
            "proposed_quote": values["proposed_quote"],
            "now": now,
        },
    )
    return field_id


def insert_clause(
    conn: Connection,
    *,
    contract_id: uuid.UUID,
    department_id: uuid.UUID,
    values: dict[str, Any],
    now: datetime,
) -> None:
    conn.execute(
        text(
            "INSERT INTO contract_clauses (id, contract_id, department_id, clause_type, title,"
            " summary, page, quote, bbox, verified, model_id, prompt_version, created_at,"
            " updated_at)"
            " VALUES (:id, :contract_id, :department_id, :clause_type, :title, :summary, :page,"
            " :quote, CAST(:bbox AS jsonb), :verified, :model_id, :prompt_version, :now, :now)"
        ),
        {
            **values,
            "bbox": _json_or_null(values["bbox"]),
            "id": new_id(),
            "contract_id": contract_id,
            "department_id": department_id,
            "now": now,
        },
    )


def _json_or_null(value: Any) -> str | None:
    return dumps(value) if value is not None else None


# --------------------------------------------------------------------------- reads


def get_contract(conn: Connection, contract_id: uuid.UUID, today: date) -> RowMapping | None:
    return (
        conn.execute(
            text(f"SELECT {CONTRACT_COLUMNS}{_FROM} WHERE c.id = :id AND c.archived_at IS NULL"),
            {"id": contract_id, "today": today},
        )
        .mappings()
        .first()
    )


def family_contracts(conn: Connection, family_id: uuid.UUID, today: date) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                f"SELECT {CONTRACT_COLUMNS}{_FROM} WHERE c.family_id = :family"
                " AND c.archived_at IS NULL ORDER BY c.version_no"
            ),
            {"family": family_id, "today": today},
        )
        .mappings()
        .all()
    )


def fields_for(conn: Connection, contract_ids: list[uuid.UUID]) -> list[RowMapping]:
    if not contract_ids:
        return []
    return list(
        conn.execute(
            text(
                f"SELECT {FIELD_COLUMNS} FROM contract_fields f"  # noqa: S608
                " WHERE f.contract_id = ANY(:ids) ORDER BY f.contract_id, f.created_at, f.id"
            ),
            {"ids": contract_ids},
        )
        .mappings()
        .all()
    )


def get_field_for_update(conn: Connection, contract_id: uuid.UUID, name: str) -> RowMapping | None:
    return (
        conn.execute(
            text(
                f"SELECT {FIELD_COLUMNS} FROM contract_fields f"  # noqa: S608
                " WHERE f.contract_id = :id AND f.name = :name FOR UPDATE"
            ),
            {"id": contract_id, "name": name},
        )
        .mappings()
        .first()
    )


def update_field(
    conn: Connection,
    field_id: uuid.UUID,
    *,
    value: Any,
    page: int | None,
    quote: str | None,
    bbox: dict[str, Any] | None,
    confidence: Any,
    factors: dict[str, Any],
    source: str,
    status: str,
    reasons: list[str],
    actor: uuid.UUID | None,
    now: datetime,
) -> None:
    conn.execute(
        text(
            "UPDATE contract_fields SET value = CAST(:value AS jsonb), page = :page,"
            " quote = :quote, bbox = CAST(:bbox AS jsonb), confidence = :confidence,"
            " confidence_factors = CAST(:factors AS jsonb), source = :source, status = :status,"
            " review_reasons = CAST(:reasons AS jsonb), updated_at = :now, updated_by = :actor,"
            " row_version = row_version + 1 WHERE id = :id"
        ),
        {
            "id": field_id,
            "value": _json_or_null(value),
            "page": page,
            "quote": quote,
            "bbox": _json_or_null(bbox),
            "confidence": confidence,
            "factors": dumps(factors),
            "source": source,
            "status": status,
            "reasons": dumps(reasons),
            "actor": actor,
            "now": now,
        },
    )


def insert_field_edit(conn: Connection, values: dict[str, Any], now: datetime) -> None:
    conn.execute(
        text(
            "INSERT INTO field_edits (id, field_id, contract_id, department_id, field_name,"
            " action, before_value, after_value, before_status, after_status, reason, edited_by,"
            " edited_at, request_id, created_at, updated_at, created_by, updated_by)"
            " VALUES (:id, :field_id, :contract_id, :department_id, :field_name, :action,"
            " CAST(:before_value AS jsonb), CAST(:after_value AS jsonb), :before_status,"
            " :after_status, :reason, :edited_by, :now, :request_id, :now, :now, :edited_by,"
            " :edited_by)"
        ),
        {
            **values,
            "before_value": _json_or_null(values["before_value"]),
            "after_value": _json_or_null(values["after_value"]),
            "id": new_id(),
            "now": now,
        },
    )


def clauses_for(conn: Connection, contract_id: uuid.UUID) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT id, clause_type, title, summary, page, quote, bbox, verified, model_id,"
                " prompt_version FROM contract_clauses WHERE contract_id = :id"
                " ORDER BY page NULLS LAST, created_at, id"
            ),
            {"id": contract_id},
        )
        .mappings()
        .all()
    )


def history_for(conn: Connection, contract_id: uuid.UUID, limit: int) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT a.id, a.occurred_at, a.action, a.actor_user_id,"
                " u.display_name AS actor_name,"
                " a.before, a.after, a.request_id FROM audit_log a"
                " LEFT JOIN users u ON u.id = a.actor_user_id"
                " WHERE a.entity_type = 'contract' AND a.entity_id = :id"
                " ORDER BY a.occurred_at DESC, a.id DESC LIMIT :limit"
            ),
            {"id": str(contract_id), "limit": limit},
        )
        .mappings()
        .all()
    )


# --------------------------------------------------------------------------- list

SortField = Literal["title", "vendor", "annualValue", "endDate", "renewalDate", "updatedAt"]
_SORTS: dict[str, tuple[str, str]] = {
    # sort field: (SQL expression over the `base` CTE, cursor value type)
    "title": ("coalesce(lower(title), '')", "text"),
    "vendor": ("coalesce(lower(vendor_name), '')", "text"),
    "annualValue": ("coalesce(annual_value_amount, -1)", "numeric"),
    "endDate": ("coalesce(end_date, DATE '9999-12-31')", "date"),
    "renewalDate": ("coalesce(renewal_date, DATE '9999-12-31')", "date"),
    "updatedAt": ("updated_at", "timestamptz"),
}
TERM_STATUS_SQL = (
    "CASE WHEN renewal_date IS NULL THEN 'unknown'"
    " WHEN renewal_date < CAST(:today AS date) THEN 'expired'"
    " WHEN renewal_date <= CAST(:today AS date) + 90 THEN 'expiring' ELSE 'active' END"
)


@dataclass(frozen=True)
class ContractFilters:
    q: str | None = None
    vendor: str | None = None
    contract_type: str | None = None
    department_id: uuid.UUID | None = None
    term_status: str | None = None
    review_status: str | None = None
    renewal_within_days: int | None = None


def list_contracts(
    conn: Connection,
    filters: ContractFilters,
    *,
    sort: str,
    descending: bool,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
    today: date,
) -> list[RowMapping]:
    sort_sql, sort_type = _SORTS[sort]
    where = ["c.is_head", "c.archived_at IS NULL"]
    outer: list[str] = []
    params: dict[str, Any] = {"today": today, "limit": limit}
    if filters.q:
        where.append("(c.title ILIKE :q OR c.vendor_name ILIKE :q OR c.contract_number ILIKE :q)")
        params["q"] = f"%{_like(filters.q)}%"
    if filters.vendor:
        where.append("c.vendor_name ILIKE :vendor")
        params["vendor"] = f"%{_like(filters.vendor)}%"
    if filters.contract_type:
        where.append("c.contract_type = :contract_type")
        params["contract_type"] = filters.contract_type
    if filters.department_id:
        where.append("c.department_id = :department_id")
        params["department_id"] = filters.department_id
    if filters.review_status:
        where.append("c.status = :review_status")
        params["review_status"] = filters.review_status
    if filters.term_status:
        outer.append("term_status = :term_status")
        params["term_status"] = filters.term_status
    if filters.renewal_within_days is not None:
        outer.append(
            "renewal_date BETWEEN CAST(:today AS date)"
            " AND CAST(:today AS date) + CAST(:within AS integer)"
        )
        params["within"] = filters.renewal_within_days
    comparator = "<" if descending else ">"
    if after is not None:
        outer.append(f"(sort_key, id) {comparator} (CAST(:after_key AS {sort_type}), :after_id)")
        params["after_key"], params["after_id"] = after
    direction = "DESC" if descending else "ASC"
    sql = (
        f"WITH base AS (SELECT {CONTRACT_COLUMNS}{_FROM} WHERE {' AND '.join(where)}),"  # noqa: S608
        f" ranked AS (SELECT base.*, {TERM_STATUS_SQL} AS term_status, {sort_sql} AS sort_key"
        " FROM base)"
        f" SELECT * FROM ranked {'WHERE ' + ' AND '.join(outer) if outer else ''}"
        f" ORDER BY sort_key {direction}, id {direction} LIMIT :limit"
    )
    return list(conn.execute(text(sql), params).mappings().all())


def _like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# --------------------------------------------------------------------------- review queue


def review_queue(
    conn: Connection,
    *,
    department_id: uuid.UUID | None,
    field_name: str | None,
    q: str | None,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    where = ["f.status = 'needs_review'", "c.archived_at IS NULL"]
    params: dict[str, Any] = {"limit": limit}
    if department_id:
        where.append("c.department_id = :department_id")
        params["department_id"] = department_id
    if field_name:
        where.append("f.name = :field_name")
        params["field_name"] = field_name
    if q:
        where.append("(c.title ILIKE :q OR c.vendor_name ILIKE :q OR d.filename ILIKE :q)")
        params["q"] = f"%{_like(q)}%"
    if after is not None:
        where.append("(f.confidence, f.id) > (CAST(:after_key AS numeric), :after_id)")
        params["after_key"], params["after_id"] = after
    sql = (
        f"SELECT {FIELD_COLUMNS}, c.title AS contract_title, c.vendor_name,"  # noqa: S608
        " c.version_no, c.document_id, c.family_id, dep.code AS department_code,"
        " dep.name AS department_name, d.filename"
        " FROM contract_fields f JOIN contracts c ON c.id = f.contract_id"
        " JOIN documents d ON d.id = c.document_id"
        " JOIN departments dep ON dep.id = c.department_id"
        f" WHERE {' AND '.join(where)} ORDER BY f.confidence ASC, f.id ASC LIMIT :limit"
    )
    return list(conn.execute(text(sql), params).mappings().all())


def review_count(conn: Connection) -> int:
    return int(
        conn.execute(
            text(
                "SELECT count(*) FROM contract_fields f JOIN contracts c ON c.id = f.contract_id"
                " WHERE f.status = 'needs_review' AND c.archived_at IS NULL"
            )
        ).scalar_one()
    )


# --------------------------------------------------------------------------- other modules

_INITIAL_TERM = (
    "(SELECT (f.value #>> '{}')::int FROM contract_fields f JOIN contracts v"
    " ON v.id = f.contract_id WHERE v.family_id = c.family_id AND v.archived_at IS NULL"
    " AND f.name = 'initial_term_months' AND jsonb_typeof(f.value) = 'number'"
    " ORDER BY v.version_no DESC LIMIT 1)"
)


def head_terms(conn: Connection, today: date) -> list[RowMapping]:
    """Term data of the latest version of every contract family the caller can see."""
    return list(
        conn.execute(
            text(
                "SELECT c.id, c.department_id, dep.code AS department_code,"  # noqa: S608
                " dep.name AS department_name, c.title, c.vendor_name, c.contract_type,"
                " c.effective_date, c.end_date, c.auto_renew, c.renewal_term_months,"
                " c.notice_period_days, c.annual_value_amount, c.annual_value_currency,"
                " c.status, contract_next_renewal(c.end_date, c.auto_renew,"
                " c.renewal_term_months, CAST(:today AS date)) AS renewal_date,"
                f" {_INITIAL_TERM} AS initial_term_months"
                " FROM contracts c JOIN departments dep ON dep.id = c.department_id"
                " WHERE c.is_head AND c.archived_at IS NULL ORDER BY c.id"
            ),
            {"today": today},
        )
        .mappings()
        .all()
    )


def head_for_number(conn: Connection, department_id: uuid.UUID, number: str) -> uuid.UUID | None:
    value = conn.execute(
        text(
            "SELECT h.id FROM contracts h WHERE h.is_head AND h.archived_at IS NULL"
            " AND h.department_id = :dep AND h.family_id IN (SELECT m.family_id FROM contracts m"
            "  WHERE m.department_id = :dep AND m.archived_at IS NULL"
            "  AND upper(m.contract_number) = upper(:number))"
            " LIMIT 1"
        ),
        {"dep": department_id, "number": number.strip()},
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value is not None else None


def titles_for(conn: Connection, ids: list[uuid.UUID]) -> dict[uuid.UUID, RowMapping]:
    if not ids:
        return {}
    rows = (
        conn.execute(
            text(
                "SELECT id, title, contract_number, vendor_name FROM contracts WHERE id = ANY(:ids)"
            ),
            {"ids": ids},
        )
        .mappings()
        .all()
    )
    return {r["id"]: r for r in rows}


# --------------------------------------------------------------------------- summaries

_SUMMARY_SELECT = (
    "id, contract_id, document_id, department_id, status, source, sections, faithfulness,"
    " verified_lines, total_lines, truncated, model_id, prompt_version, input_hash, error_code,"
    " generated_by, generated_at"
)


def insert_summary(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    summary_id = new_id()
    conn.execute(
        text(
            "INSERT INTO contract_summaries (id, contract_id, document_id, department_id, status,"
            " source, sections, faithfulness, verified_lines, total_lines, truncated, model_id,"
            " prompt_version, input_hash, error_code, generated_by, generated_at, created_at,"
            " updated_at, created_by, updated_by)"
            " VALUES (:id, :contract_id, :document_id, :department_id, :status, :source,"
            " CAST(:sections AS jsonb), :faithfulness, :verified_lines, :total_lines, :truncated,"
            " :model_id, :prompt_version, :input_hash, :error_code, :generated_by, :now, :now,"
            " :now, :generated_by, :generated_by)"
        ),
        {**values, "sections": dumps(values["sections"]), "id": summary_id, "now": now},
    )
    return summary_id


def latest_summary(conn: Connection, contract_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text(
                f"SELECT {_SUMMARY_SELECT} FROM contract_summaries"  # noqa: S608
                " WHERE contract_id = :id AND archived_at IS NULL"
                " ORDER BY generated_at DESC, id DESC LIMIT 1"
            ),
            {"id": contract_id},
        )
        .mappings()
        .first()
    )


def archive_by_document(
    conn: Connection, document_id: uuid.UUID, actor: uuid.UUID | None, now: datetime
) -> list[uuid.UUID]:
    """Archive the contract version read from a document. Returns the affected family ids."""
    rows = conn.execute(
        text(
            "UPDATE contracts SET archived_at = :now, archived_by = :actor, updated_at = :now,"
            " row_version = row_version + 1"
            " WHERE document_id = :id AND archived_at IS NULL RETURNING family_id"
        ),
        {"id": document_id, "now": now, "actor": actor},
    ).all()
    return [uuid.UUID(str(r[0])) for r in rows]
