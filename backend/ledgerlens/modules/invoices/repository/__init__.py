"""SQL for invoices and invoice lines (department scoped by row-level security)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id

INVOICE_COLUMNS = (
    "i.id, i.document_id, i.department_id, dep.code AS department_code,"
    " dep.name AS department_name, d.filename, d.page_count, i.document_kind, i.status,"
    " i.status_reason, i.vendor_name, i.vendor_key, i.vendor_id,"
    " i.vendor_match, i.vendor_score, i.invoice_number, i.invoice_date, i.due_date, i.currency,"
    " i.subtotal, i.discount, i.tax, i.total, i.net_amount, i.project_code,"
    " i.contract_reference, i.contract_id, i.fiscal_year, i.checks, i.flags, i.sources,"
    " i.duplicate_of, i.model_id, i.prompt_version, i.input_hash, i.created_at, i.updated_at,"
    " i.row_version"
)
_FROM = (
    " FROM invoices i JOIN departments dep ON dep.id = i.department_id"
    " JOIN documents d ON d.id = i.document_id"
)


@dataclass(frozen=True)
class InvoiceFilters:
    q: str | None = None
    status: str | None = None
    document_kind: str | None = None
    vendor_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    fiscal_year: str | None = None


def lock_duplicate_key(
    conn: Connection, department_id: uuid.UUID, vendor_key: str, number: str
) -> None:
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"invoices:{department_id}:{vendor_key}:{number.upper()}"},
    )


def find_duplicate(
    conn: Connection, department_id: uuid.UUID, vendor_key: str, number: str
) -> uuid.UUID | None:
    value = conn.execute(
        text(
            "SELECT id FROM invoices WHERE department_id = :dep AND vendor_key = :vk"
            " AND upper(invoice_number) = upper(:n) AND archived_at IS NULL"
            " AND status <> 'duplicate' ORDER BY created_at LIMIT 1"
        ),
        {"dep": department_id, "vk": vendor_key, "n": number},
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value is not None else None


def invoice_for_document(conn: Connection, document_id: uuid.UUID) -> uuid.UUID | None:
    value = conn.execute(
        text("SELECT id FROM invoices WHERE document_id = :id"), {"id": document_id}
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value is not None else None


def insert_invoice(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    invoice_id = new_id()
    conn.execute(
        text(
            "INSERT INTO invoices (id, document_id, department_id, document_kind, status,"
            " status_reason, vendor_name, vendor_key, vendor_id, vendor_match, vendor_score,"
            " invoice_number, invoice_date, due_date, currency, subtotal, discount, tax, total,"
            " net_amount, project_code, contract_reference, contract_id, fiscal_year, checks,"
            " flags, sources, duplicate_of, model_id, prompt_version, input_hash, created_at,"
            " updated_at)"
            " VALUES (:id, :document_id, :department_id, :document_kind, :status, :status_reason,"
            " :vendor_name, :vendor_key, :vendor_id, :vendor_match, :vendor_score,"
            " :invoice_number, :invoice_date, :due_date, :currency, :subtotal, :discount, :tax,"
            " :total, :net_amount, :project_code, :contract_reference, :contract_id,"
            " :fiscal_year, CAST(:checks AS jsonb), CAST(:flags AS jsonb),"
            " CAST(:sources AS jsonb), :duplicate_of, :model_id, :prompt_version, :input_hash,"
            " :now, :now)"
        ),
        {
            **values,
            "checks": dumps(values["checks"]),
            "flags": dumps(values["flags"]),
            "sources": dumps(values["sources"]),
            "id": invoice_id,
            "now": now,
        },
    )
    return invoice_id


def insert_line(
    conn: Connection,
    invoice_id: uuid.UUID,
    department_id: uuid.UUID,
    values: dict[str, Any],
    now: datetime,
) -> None:
    conn.execute(
        text(
            "INSERT INTO invoice_lines (id, invoice_id, department_id, line_no, description,"
            " quantity, unit_price, amount, check_ok, created_at, updated_at)"
            " VALUES (:id, :invoice_id, :department_id, :line_no, :description, :quantity,"
            " :unit_price, :amount, :check_ok, :now, :now)"
        ),
        {
            **values,
            "id": new_id(),
            "invoice_id": invoice_id,
            "department_id": department_id,
            "now": now,
        },
    )


def get_invoice(conn: Connection, invoice_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text(f"SELECT {INVOICE_COLUMNS}{_FROM} WHERE i.id = :id"),
            {"id": invoice_id},
        )
        .mappings()
        .first()
    )


def lines_for(conn: Connection, invoice_id: uuid.UUID) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT id, line_no, description, quantity, unit_price, amount, check_ok"
                " FROM invoice_lines WHERE invoice_id = :id ORDER BY line_no"
            ),
            {"id": invoice_id},
        )
        .mappings()
        .all()
    )


def list_invoices(
    conn: Connection,
    filters: InvoiceFilters,
    *,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    where = ["i.archived_at IS NULL"]
    params: dict[str, Any] = {"limit": limit}
    if filters.q:
        where.append(
            "(i.invoice_number ILIKE :q OR i.vendor_name ILIKE :q"
            " OR i.project_code ILIKE :q OR d.filename ILIKE :q)"
        )
        params["q"] = f"%{filters.q}%"
    if filters.status:
        where.append("i.status = :status")
        params["status"] = filters.status
    if filters.document_kind:
        where.append("i.document_kind = :kind")
        params["kind"] = filters.document_kind
    if filters.vendor_id:
        where.append("i.vendor_id = :vendor")
        params["vendor"] = filters.vendor_id
    if filters.department_id:
        where.append("i.department_id = :dep")
        params["dep"] = filters.department_id
    if filters.fiscal_year:
        where.append("i.fiscal_year = :fy")
        params["fy"] = filters.fiscal_year
    sort = "coalesce(i.invoice_date, DATE '1900-01-01')::text"
    if after:
        where.append(f"({sort}, i.id) < (:after_key, :after_id)")
        params["after_key"], params["after_id"] = after
    return list(
        conn.execute(
            text(
                f"SELECT {INVOICE_COLUMNS}, {sort} AS sort_key{_FROM}"
                f" WHERE {' AND '.join(where)} ORDER BY {sort} DESC, i.id DESC LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def summaries(conn: Connection, ids: list[uuid.UUID]) -> list[RowMapping]:
    if not ids:
        return []
    return list(
        conn.execute(
            text(f"SELECT {INVOICE_COLUMNS}{_FROM} WHERE i.id = ANY(:ids)"),
            {"ids": ids},
        )
        .mappings()
        .all()
    )


def counts_by_status(conn: Connection) -> dict[str, int]:
    rows = conn.execute(
        text("SELECT status, count(*) FROM invoices WHERE archived_at IS NULL GROUP BY status")
    ).all()
    return {str(r[0]): int(r[1]) for r in rows}


def spend_by_vendor(
    conn: Connection, *, fiscal_year: str | None, vendor_like: str | None, limit: int
) -> list[RowMapping]:
    """Net invoiced amounts (credit notes negative) per vendor and currency, for invoices that
    are not duplicates, quotes or proformas."""
    where = [
        "archived_at IS NULL",
        "status IN ('ready', 'needs_review')",
        "document_kind IN ('invoice', 'credit_note')",
        "net_amount IS NOT NULL",
        "currency IS NOT NULL",
    ]
    params: dict[str, Any] = {"limit": limit}
    if fiscal_year:
        where.append("fiscal_year = :fy")
        params["fy"] = fiscal_year
    if vendor_like:
        where.append("vendor_name ILIKE :vendor ESCAPE '\\'")
        escaped = vendor_like.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params["vendor"] = f"%{escaped}%"
    return list(
        conn.execute(
            text(
                "SELECT vendor_id, min(vendor_name) AS vendor_name, currency,"  # noqa: S608
                " sum(CASE WHEN document_kind = 'credit_note' THEN -net_amount"
                " ELSE net_amount END) AS amount, count(*) AS invoices"
                f" FROM invoices WHERE {' AND '.join(where)}"
                " GROUP BY vendor_id, currency ORDER BY amount DESC LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def archive_by_document(
    conn: Connection, document_id: uuid.UUID, actor: uuid.UUID | None, now: datetime
) -> list[uuid.UUID]:
    """Archive the invoice read from a document (its ledger postings stay). Returns ids."""
    rows = conn.execute(
        text(
            "UPDATE invoices SET archived_at = :now, archived_by = :actor, updated_at = :now,"
            " row_version = row_version + 1"
            " WHERE document_id = :id AND archived_at IS NULL RETURNING id"
        ),
        {"id": document_id, "now": now, "actor": actor},
    ).all()
    return [uuid.UUID(str(r[0])) for r in rows]
