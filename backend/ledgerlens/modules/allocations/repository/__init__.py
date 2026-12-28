"""SQL for allocations, the append-only allocation ledger, learned rules and balances.

The app role can only SELECT and INSERT ledger rows (a trigger also blocks UPDATE and DELETE),
so corrections are reversal rows. Balances come from the `allocation_balances` view over the
ledger only.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id

ALLOCATION_COLUMNS = (
    "a.id, a.invoice_id, a.department_id, dep.name AS department_name,"
    " dep.code AS department_code, a.status, a.amount, a.currency, a.fiscal_year, a.vendor_id,"
    " a.invoice_summary, a.proposed_line_id, a.candidates, a.confidence, a.confidence_factors,"
    " a.method, a.exception_reasons, a.model_id, a.prompt_version, a.input_hash, a.decision,"
    " a.decided_by, u.display_name AS decided_by_name, a.decided_at, a.reason, a.created_at,"
    " a.updated_at, a.row_version"
)
_FROM = (
    " FROM allocations a JOIN departments dep ON dep.id = a.department_id"
    " LEFT JOIN users u ON u.id = a.decided_by"
)
_UPDATABLE = frozenset(
    {
        "status",
        "proposed_line_id",
        "exception_reasons",
        "decision",
        "decided_by",
        "decided_at",
        "reason",
        "confidence",
        "confidence_factors",
    }
)
_JSON = frozenset({"exception_reasons", "confidence_factors"})


@dataclass(frozen=True)
class AllocationFilters:
    status: str | None = None
    department_id: uuid.UUID | None = None
    reason: str | None = None
    invoice_id: uuid.UUID | None = None
    q: str | None = None


def allocation_for_invoice(conn: Connection, invoice_id: uuid.UUID) -> uuid.UUID | None:
    value = conn.execute(
        text("SELECT id FROM allocations WHERE invoice_id = :id"), {"id": invoice_id}
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value is not None else None


def insert_allocation(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    allocation_id = new_id()
    conn.execute(
        text(
            "INSERT INTO allocations (id, invoice_id, department_id, status, amount, currency,"
            " fiscal_year, vendor_id, invoice_summary, proposed_line_id, candidates, confidence,"
            " confidence_factors, method, exception_reasons, model_id, prompt_version,"
            " input_hash, created_at, updated_at)"
            " VALUES (:id, :invoice_id, :department_id, 'open', :amount, :currency, :fiscal_year,"
            " :vendor_id, CAST(:invoice_summary AS jsonb), :proposed_line_id,"
            " CAST(:candidates AS jsonb), :confidence, CAST(:factors AS jsonb), :method,"
            " CAST(:reasons AS jsonb), :model_id, :prompt_version, :input_hash, :now, :now)"
        ),
        {
            **values,
            "invoice_summary": dumps(values["invoice_summary"]),
            "candidates": dumps(values["candidates"]),
            "factors": dumps(values["factors"]),
            "reasons": dumps(values["reasons"]),
            "id": allocation_id,
            "now": now,
        },
    )
    return allocation_id


def get_allocation(
    conn: Connection, allocation_id: uuid.UUID, *, lock: bool = False
) -> RowMapping | None:
    suffix = " FOR UPDATE OF a" if lock else ""
    return (
        conn.execute(
            text(
                f"SELECT {ALLOCATION_COLUMNS}{_FROM}"
                f" WHERE a.id = :id AND a.archived_at IS NULL{suffix}"
            ),
            {"id": allocation_id},
        )
        .mappings()
        .first()
    )


def update_allocation(
    conn: Connection,
    allocation_id: uuid.UUID,
    values: dict[str, Any],
    actor: uuid.UUID | None,
    now: datetime,
) -> None:
    unknown = set(values) - _UPDATABLE
    if unknown:
        raise ValueError(f"not updatable: {sorted(unknown)}")
    parts = [f"{c} = CAST(:{c} AS jsonb)" if c in _JSON else f"{c} = :{c}" for c in sorted(values)]
    params = {c: dumps(v) if c in _JSON else v for c, v in values.items()}
    conn.execute(
        text(
            f"UPDATE allocations SET {', '.join(parts)}, updated_at = :now,"  # noqa: S608
            " updated_by = :actor, row_version = row_version + 1 WHERE id = :id"
        ),
        {**params, "id": allocation_id, "now": now, "actor": actor},
    )


def list_allocations(
    conn: Connection,
    filters: AllocationFilters,
    *,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    where = ["a.archived_at IS NULL"]
    params: dict[str, Any] = {"limit": limit}
    if filters.status:
        where.append("a.status = :status")
        params["status"] = filters.status
    if filters.department_id:
        where.append("a.department_id = :dep")
        params["dep"] = filters.department_id
    if filters.reason:
        where.append("a.exception_reasons ? :reason")
        params["reason"] = filters.reason
    if filters.invoice_id:
        where.append("a.invoice_id = :invoice")
        params["invoice"] = filters.invoice_id
    if filters.q:
        where.append(
            "(a.invoice_summary ->> 'invoiceNumber' ILIKE :q"
            " OR a.invoice_summary ->> 'vendorName' ILIKE :q)"
        )
        params["q"] = f"%{filters.q}%"
    sort = "lpad(to_char(a.confidence * 10000, 'FM00000'), 5, '0')"
    if after:
        where.append(f"({sort}, a.id) > (:after_key, :after_id)")
        params["after_key"], params["after_id"] = after
    return list(
        conn.execute(
            text(
                f"SELECT {ALLOCATION_COLUMNS}, {sort} AS sort_key{_FROM}"
                f" WHERE {' AND '.join(where)} ORDER BY {sort}, a.id LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def for_invoices(conn: Connection, invoice_ids: list[uuid.UUID]) -> list[RowMapping]:
    if not invoice_ids:
        return []
    return list(
        conn.execute(
            text(
                f"SELECT {ALLOCATION_COLUMNS}{_FROM}"
                " WHERE a.invoice_id = ANY(:ids) AND a.archived_at IS NULL"
            ),
            {"ids": invoice_ids},
        )
        .mappings()
        .all()
    )


def counts(conn: Connection) -> dict[str, int]:
    rows = conn.execute(
        text("SELECT status, count(*) FROM allocations WHERE archived_at IS NULL GROUP BY status")
    ).all()
    return {str(r[0]): int(r[1]) for r in rows}


def reason_counts(conn: Connection) -> dict[str, int]:
    rows = conn.execute(
        text(
            "SELECT r, count(*) FROM allocations a,"
            " jsonb_array_elements_text(a.exception_reasons) r"
            " WHERE a.status = 'open' AND a.archived_at IS NULL GROUP BY r"
        )
    ).all()
    return {str(r[0]): int(r[1]) for r in rows}


# --------------------------------------------------------------------------- ledger

LEDGER_COLUMNS = (
    "e.id, e.allocation_id, e.invoice_id, e.budget_line_id, e.line_key, e.department_id,"
    " e.fiscal_year, e.entry_no, e.entry_type, e.amount, e.currency, e.reverses_entry_id,"
    " e.method, e.reason, e.posted_by, u.display_name AS posted_by_name, e.posted_at,"
    " e.request_id"
)
_LEDGER_FROM = " FROM allocation_ledger e LEFT JOIN users u ON u.id = e.posted_by"


def lock_line(conn: Connection, line_key: str) -> None:
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"ledger:{line_key}"},
    )


def next_entry_no(conn: Connection, allocation_id: uuid.UUID) -> int:
    value = conn.execute(
        text(
            "SELECT coalesce(max(entry_no), 0) + 1 FROM allocation_ledger WHERE allocation_id = :id"
        ),
        {"id": allocation_id},
    ).scalar_one()
    return int(value)


def insert_entry(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    entry_id = new_id()
    conn.execute(
        text(
            "INSERT INTO allocation_ledger (id, allocation_id, invoice_id, budget_line_id,"
            " line_key, department_id, fiscal_year, entry_no, entry_type, amount, currency,"
            " reverses_entry_id, method, reason, posted_by, posted_at, request_id, created_by,"
            " updated_by, created_at, updated_at)"
            " VALUES (:id, :allocation_id, :invoice_id, :budget_line_id, :line_key,"
            " :department_id, :fiscal_year, :entry_no, :entry_type, :amount, :currency,"
            " :reverses_entry_id, :method, :reason, :posted_by, :now, :request_id, :posted_by,"
            " :posted_by, :now, :now)"
        ),
        {**values, "id": entry_id, "now": now},
    )
    return entry_id


def entries_for(conn: Connection, allocation_id: uuid.UUID) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                f"SELECT {LEDGER_COLUMNS}{_LEDGER_FROM}"
                " WHERE e.allocation_id = :id ORDER BY e.entry_no"
            ),
            {"id": allocation_id},
        )
        .mappings()
        .all()
    )


def open_postings(conn: Connection, allocation_id: uuid.UUID) -> list[RowMapping]:
    """Postings of the allocation that have not been reversed."""
    return list(
        conn.execute(
            text(
                f"SELECT {LEDGER_COLUMNS}{_LEDGER_FROM}"  # noqa: S608
                " WHERE e.allocation_id = :id AND e.entry_type = 'posting'"
                " AND NOT EXISTS (SELECT 1 FROM allocation_ledger r"
                "  WHERE r.reverses_entry_id = e.id) ORDER BY e.entry_no"
            ),
            {"id": allocation_id},
        )
        .mappings()
        .all()
    )


def entries_for_line(
    conn: Connection, line_key: str, *, after: tuple[str, uuid.UUID] | None, limit: int
) -> list[RowMapping]:
    where = ["e.line_key = :key"]
    params: dict[str, Any] = {"key": line_key, "limit": limit}
    if after:
        where.append("(e.posted_at, e.id) < (CAST(:after_at AS timestamptz), :after_id)")
        params["after_at"], params["after_id"] = after
    return list(
        conn.execute(
            text(
                f"SELECT {LEDGER_COLUMNS}{_LEDGER_FROM}"
                f" WHERE {' AND '.join(where)} ORDER BY e.posted_at DESC, e.id DESC LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def spent(conn: Connection, line_key: str) -> Decimal:
    value = conn.execute(
        text("SELECT coalesce(sum(spent), 0) FROM allocation_balances WHERE line_key = :key"),
        {"key": line_key},
    ).scalar_one()
    return Decimal(value)


def balances_for(conn: Connection, line_keys: list[str]) -> dict[str, RowMapping]:
    if not line_keys:
        return {}
    rows = (
        conn.execute(
            text(
                "SELECT line_key, spent, postings, reversals, last_posted_at"
                " FROM allocation_balances WHERE line_key = ANY(:keys)"
            ),
            {"keys": line_keys},
        )
        .mappings()
        .all()
    )
    return {r["line_key"]: r for r in rows}


def spent_by_department(conn: Connection, fiscal_year: str) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT department_id, currency, sum(spent) AS spent FROM allocation_balances"
                " WHERE fiscal_year = :fy GROUP BY department_id, currency"
            ),
            {"fy": fiscal_year},
        )
        .mappings()
        .all()
    )


# --------------------------------------------------------------------------- learned rules


def find_rule(
    conn: Connection, department_id: uuid.UUID, vendor_id: uuid.UUID, project_code: str
) -> RowMapping | None:
    return (
        conn.execute(
            text(
                "SELECT id, target_cost_centre, target_project_code, confirmations, hits"
                " FROM allocation_rules WHERE department_id = :dep AND vendor_id = :vendor"
                " AND project_code = :pc AND active"
            ),
            {"dep": department_id, "vendor": vendor_id, "pc": project_code},
        )
        .mappings()
        .first()
    )


def upsert_rule(
    conn: Connection,
    *,
    department_id: uuid.UUID,
    vendor_id: uuid.UUID,
    project_code: str,
    cost_centre: str,
    target_project_code: str,
    actor: uuid.UUID | None,
    now: datetime,
) -> None:
    conn.execute(
        text(
            "INSERT INTO allocation_rules (id, department_id, vendor_id, project_code,"
            " target_cost_centre, target_project_code, confirmations, created_by, updated_by,"
            " created_at, updated_at)"
            " VALUES (:id, :dep, :vendor, :pc, :cc, :tpc, 1, :actor, :actor, :now, :now)"
            " ON CONFLICT (department_id, vendor_id, project_code) DO UPDATE SET"
            "  confirmations = CASE"
            "   WHEN allocation_rules.target_cost_centre = EXCLUDED.target_cost_centre"
            "   AND allocation_rules.target_project_code = EXCLUDED.target_project_code"
            "   THEN allocation_rules.confirmations + 1 ELSE 1 END,"
            "  target_cost_centre = EXCLUDED.target_cost_centre,"
            "  target_project_code = EXCLUDED.target_project_code, active = true,"
            "  updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at,"
            "  row_version = allocation_rules.row_version + 1"
        ),
        {
            "id": new_id(),
            "dep": department_id,
            "vendor": vendor_id,
            "pc": project_code,
            "cc": cost_centre,
            "tpc": target_project_code,
            "actor": actor,
            "now": now,
        },
    )


def rule_used(conn: Connection, rule_id: uuid.UUID, now: datetime) -> None:
    conn.execute(
        text(
            "UPDATE allocation_rules SET hits = hits + 1, last_used_at = :now, updated_at = :now,"
            " row_version = row_version + 1 WHERE id = :id"
        ),
        {"id": rule_id, "now": now},
    )


def confirmed_examples(
    conn: Connection, department_id: uuid.UUID, vendor_id: uuid.UUID, limit: int
) -> list[RowMapping]:
    """Allocations a person confirmed for this vendor, newest first."""
    return list(
        conn.execute(
            text(
                "SELECT a.id, a.invoice_summary, l.line_key FROM allocations a"
                " JOIN LATERAL (SELECT e.line_key FROM allocation_ledger e"
                "  WHERE e.allocation_id = a.id AND e.entry_type = 'posting'"
                "  ORDER BY e.entry_no DESC LIMIT 1) l ON true"
                " WHERE a.department_id = :dep AND a.vendor_id = :vendor"
                " AND a.status = 'confirmed' AND a.decision = 'user' AND a.archived_at IS NULL"
                " ORDER BY a.decided_at DESC, a.id DESC LIMIT :limit"
            ),
            {"dep": department_id, "vendor": vendor_id, "limit": limit},
        )
        .mappings()
        .all()
    )


# --------------------------------------------------------------------------- monthly burn export


def ledger_by_line_and_invoice(
    conn: Connection, fiscal_year: str, department_id: uuid.UUID | None
) -> list[RowMapping]:
    """Net ledger amount per budget line and invoice for a fiscal year (RLS applies)."""
    return list(
        conn.execute(
            text(
                "SELECT line_key, invoice_id, department_id, currency, sum(amount) AS spent,"
                " min(posted_at) AS first_posted_at FROM allocation_ledger"
                " WHERE fiscal_year = :fy AND (CAST(:dep AS uuid) IS NULL OR department_id = :dep)"
                " GROUP BY line_key, invoice_id, department_id, currency"
            ),
            {"fy": fiscal_year, "dep": department_id},
        )
        .mappings()
        .all()
    )
