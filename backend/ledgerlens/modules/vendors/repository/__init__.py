"""SQL for vendors, aliases and match proposals (company-wide tables, no department RLS)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.ids import new_id

VENDOR_COLUMNS = (
    "v.id, v.name, v.normalized_name, v.status, v.merged_into_id, v.country, v.tax_id,"
    " v.source, v.created_at, v.updated_at, v.row_version,"
    " (SELECT count(*) FROM vendor_aliases a WHERE a.vendor_id = v.id"
    "  AND a.archived_at IS NULL) AS alias_count,"
    " (SELECT count(*) FROM vendor_match_proposals p WHERE p.vendor_id = v.id"
    "  AND p.status = 'pending') AS pending_proposals"
)


def get_vendor(conn: Connection, vendor_id: uuid.UUID, *, lock: bool = False) -> RowMapping | None:
    suffix = " FOR UPDATE OF v" if lock else ""
    return (
        conn.execute(
            text(
                f"SELECT {VENDOR_COLUMNS} FROM vendors v"  # noqa: S608 - fixed columns
                f" WHERE v.id = :id AND v.archived_at IS NULL{suffix}"
            ),
            {"id": vendor_id},
        )
        .mappings()
        .first()
    )


def list_vendors(
    conn: Connection,
    *,
    q: str | None,
    status: str | None,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    where = ["v.archived_at IS NULL"]
    params: dict[str, Any] = {"limit": limit}
    if q:
        where.append(
            "(v.name ILIKE :q OR EXISTS (SELECT 1 FROM vendor_aliases a WHERE a.vendor_id = v.id"
            " AND a.archived_at IS NULL AND a.alias ILIKE :q))"
        )
        params["q"] = f"%{q}%"
    if status:
        where.append("v.status = :status")
        params["status"] = status
    if after:
        where.append("(lower(v.name), v.id) > (:after_name, :after_id)")
        params["after_name"], params["after_id"] = after
    return list(
        conn.execute(
            text(
                f"SELECT {VENDOR_COLUMNS}, lower(v.name) AS sort_key FROM vendors v"  # noqa: S608
                f" WHERE {' AND '.join(where)} ORDER BY lower(v.name), v.id LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def aliases_for(conn: Connection, vendor_id: uuid.UUID) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT id, vendor_id, alias, normalized_alias, source, created_at"
                " FROM vendor_aliases WHERE vendor_id = :id AND archived_at IS NULL"
                " ORDER BY alias"
            ),
            {"id": vendor_id},
        )
        .mappings()
        .all()
    )


def find_exact(conn: Connection, normalized: str) -> uuid.UUID | None:
    """An active vendor whose normalised name or alias equals `normalized`."""
    value = conn.execute(
        text(
            "SELECT id FROM vendors WHERE normalized_name = :n AND status = 'active'"
            " AND archived_at IS NULL"
            " UNION ALL"
            " SELECT a.vendor_id FROM vendor_aliases a JOIN vendors v ON v.id = a.vendor_id"
            " WHERE a.normalized_alias = :n AND a.archived_at IS NULL AND v.archived_at IS NULL"
            " LIMIT 1"
        ),
        {"n": normalized},
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value is not None else None


def name_candidates(conn: Connection) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT id AS vendor_id, normalized_name AS normalized FROM vendors"
                " WHERE status = 'active' AND archived_at IS NULL"
                " UNION ALL"
                " SELECT a.vendor_id, a.normalized_alias FROM vendor_aliases a"
                " JOIN vendors v ON v.id = a.vendor_id"
                " WHERE a.archived_at IS NULL AND v.status = 'active' AND v.archived_at IS NULL"
            )
        )
        .mappings()
        .all()
    )


def merged_into(conn: Connection, vendor_id: uuid.UUID) -> uuid.UUID | None:
    value = conn.execute(
        text("SELECT merged_into_id FROM vendors WHERE id = :id"), {"id": vendor_id}
    ).scalar_one_or_none()
    return uuid.UUID(str(value)) if value is not None else None


def insert_vendor(
    conn: Connection,
    *,
    name: str,
    normalized: str,
    source: str,
    country: str | None,
    tax_id: str | None,
    actor: uuid.UUID | None,
    now: datetime,
) -> uuid.UUID | None:
    vendor_id = new_id()
    inserted = conn.execute(
        text(
            "INSERT INTO vendors (id, name, normalized_name, status, country, tax_id, source,"
            " created_at, updated_at, created_by, updated_by)"
            " VALUES (:id, :name, :n, 'active', :country, :tax_id, :source, :now, :now, :actor,"
            " :actor)"
            " ON CONFLICT (normalized_name) WHERE status = 'active' AND archived_at IS NULL"
            " DO NOTHING RETURNING id"
        ),
        {
            "id": vendor_id,
            "name": name,
            "n": normalized,
            "country": country,
            "tax_id": tax_id,
            "source": source,
            "now": now,
            "actor": actor,
        },
    ).scalar_one_or_none()
    return uuid.UUID(str(inserted)) if inserted is not None else None


def insert_alias(
    conn: Connection,
    *,
    vendor_id: uuid.UUID,
    alias: str,
    normalized: str,
    source: str,
    actor: uuid.UUID | None,
    now: datetime,
) -> bool:
    inserted = conn.execute(
        text(
            "INSERT INTO vendor_aliases (id, vendor_id, alias, normalized_alias, source,"
            " created_at, updated_at, created_by, updated_by)"
            " VALUES (:id, :vendor, :alias, :n, :source, :now, :now, :actor, :actor)"
            " ON CONFLICT (normalized_alias) WHERE archived_at IS NULL DO NOTHING RETURNING id"
        ),
        {
            "id": new_id(),
            "vendor": vendor_id,
            "alias": alias,
            "n": normalized,
            "source": source,
            "now": now,
            "actor": actor,
        },
    ).scalar_one_or_none()
    return inserted is not None


def move_aliases(
    conn: Connection,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    actor: uuid.UUID | None,
    now: datetime,
) -> int:
    return conn.execute(
        text(
            "UPDATE vendor_aliases SET vendor_id = :target, updated_at = :now, updated_by = :actor,"
            " row_version = row_version + 1 WHERE vendor_id = :source AND archived_at IS NULL"
        ),
        {"source": source_id, "target": target_id, "now": now, "actor": actor},
    ).rowcount


def mark_merged(
    conn: Connection,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    actor: uuid.UUID | None,
    now: datetime,
) -> None:
    conn.execute(
        text(
            "UPDATE vendors SET status = 'merged', merged_into_id = :target, updated_at = :now,"
            " updated_by = :actor, row_version = row_version + 1 WHERE id = :source"
        ),
        {"source": source_id, "target": target_id, "now": now, "actor": actor},
    )
    conn.execute(
        text(
            "UPDATE vendors SET merged_into_id = :target, updated_at = :now,"
            " row_version = row_version + 1 WHERE merged_into_id = :source"
        ),
        {"source": source_id, "target": target_id, "now": now},
    )
    conn.execute(
        text(
            "UPDATE vendor_match_proposals SET vendor_id = :target, updated_at = :now,"
            " row_version = row_version + 1 WHERE vendor_id = :source AND status = 'pending'"
        ),
        {"source": source_id, "target": target_id, "now": now},
    )


def touch_vendor(conn: Connection, vendor_id: uuid.UUID, now: datetime) -> None:
    conn.execute(
        text("UPDATE vendors SET updated_at = :now, row_version = row_version + 1 WHERE id = :id"),
        {"id": vendor_id, "now": now},
    )


# --------------------------------------------------------------------------- proposals

PROPOSAL_COLUMNS = (
    "p.id, p.alias, p.normalized_alias, p.vendor_id, v.name AS vendor_name, p.score, p.status,"
    " p.source_type, p.source_id, p.occurrences, p.decided_by, p.decided_at,"
    " p.resolved_vendor_id, p.created_at, p.updated_at, p.row_version"
)


def upsert_proposal(
    conn: Connection,
    *,
    alias: str,
    normalized: str,
    vendor_id: uuid.UUID | None,
    score: float,
    source_type: str,
    source_id: uuid.UUID | None,
    now: datetime,
) -> uuid.UUID:
    value = conn.execute(
        text(
            "INSERT INTO vendor_match_proposals (id, alias, normalized_alias, vendor_id, score,"
            " status, source_type, source_id, created_at, updated_at)"
            " VALUES (:id, :alias, :n, :vendor, :score, 'pending', :source_type, :source_id, :now,"
            " :now)"
            " ON CONFLICT (normalized_alias) WHERE status = 'pending' DO UPDATE SET"
            "  occurrences = vendor_match_proposals.occurrences + 1,"
            "  updated_at = EXCLUDED.updated_at"
            " RETURNING id"
        ),
        {
            "id": new_id(),
            "alias": alias,
            "n": normalized,
            "vendor": vendor_id,
            "score": score,
            "source_type": source_type,
            "source_id": source_id,
            "now": now,
        },
    ).scalar_one()
    return uuid.UUID(str(value))


def get_proposal(
    conn: Connection, proposal_id: uuid.UUID, *, lock: bool = False
) -> RowMapping | None:
    suffix = " FOR UPDATE OF p" if lock else ""
    return (
        conn.execute(
            text(
                f"SELECT {PROPOSAL_COLUMNS} FROM vendor_match_proposals p"  # noqa: S608
                f" LEFT JOIN vendors v ON v.id = p.vendor_id WHERE p.id = :id{suffix}"
            ),
            {"id": proposal_id},
        )
        .mappings()
        .first()
    )


def list_proposals(
    conn: Connection, *, status: str | None, after: tuple[str, uuid.UUID] | None, limit: int
) -> list[RowMapping]:
    where = ["true"]
    params: dict[str, Any] = {"limit": limit}
    if status:
        where.append("p.status = :status")
        params["status"] = status
    if after:
        where.append("(p.created_at, p.id) < (CAST(:after_at AS timestamptz), :after_id)")
        params["after_at"], params["after_id"] = after
    return list(
        conn.execute(
            text(
                f"SELECT {PROPOSAL_COLUMNS} FROM vendor_match_proposals p"  # noqa: S608
                " LEFT JOIN vendors v ON v.id = p.vendor_id"
                f" WHERE {' AND '.join(where)} ORDER BY p.created_at DESC, p.id DESC LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def pending_count(conn: Connection) -> int:
    return int(
        conn.execute(
            text("SELECT count(*) FROM vendor_match_proposals WHERE status = 'pending'")
        ).scalar_one()
    )


def decide_proposal(
    conn: Connection,
    proposal_id: uuid.UUID,
    *,
    status: str,
    resolved_vendor_id: uuid.UUID | None,
    actor: uuid.UUID | None,
    now: datetime,
) -> None:
    conn.execute(
        text(
            "UPDATE vendor_match_proposals SET status = :status, resolved_vendor_id = :resolved,"
            " decided_by = :actor, decided_at = :now, updated_at = :now, updated_by = :actor,"
            " row_version = row_version + 1 WHERE id = :id"
        ),
        {
            "id": proposal_id,
            "status": status,
            "resolved": resolved_vendor_id,
            "actor": actor,
            "now": now,
        },
    )


def names_for(conn: Connection, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = conn.execute(
        text("SELECT id, name FROM vendors WHERE id = ANY(:ids)"), {"ids": ids}
    ).all()
    return {uuid.UUID(str(r[0])): str(r[1]) for r in rows}
