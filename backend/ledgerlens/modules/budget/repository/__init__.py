"""SQL for budget imports, import templates, budget versions and budget lines.

Budget lines are department scoped (row-level security); versions, imports and templates are
company-wide and only reachable through budget permissions.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id

# --------------------------------------------------------------------------- departments


def departments(conn: Connection) -> list[RowMapping]:
    return list(
        conn.execute(
            text("SELECT id, code, name FROM departments WHERE archived_at IS NULL ORDER BY code")
        )
        .mappings()
        .all()
    )


# --------------------------------------------------------------------------- imports

IMPORT_COLUMNS = (
    "id, filename, sha256, storage_key, status, sheets, sheet_name, header_row, mapping, options,"
    " preview_summary, template_id, version_ids, uploaded_by, committed_by, committed_at,"
    " created_at, updated_at, row_version"
)


def insert_import(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    import_id = new_id()
    conn.execute(
        text(
            "INSERT INTO budget_imports (id, filename, sha256, storage_key, status, sheets,"
            " sheet_name, header_row, mapping, uploaded_by, created_by, updated_by, created_at,"
            " updated_at)"
            " VALUES (:id, :filename, :sha256, :storage_key, 'uploaded', CAST(:sheets AS jsonb),"
            " :sheet_name, :header_row, CAST(:mapping AS jsonb), :actor, :actor, :actor, :now,"
            " :now)"
        ),
        {
            "id": import_id,
            "filename": values["filename"],
            "sha256": values["sha256"],
            "storage_key": values["storage_key"],
            "sheets": dumps(values["sheets"]),
            "sheet_name": values["sheet_name"],
            "header_row": values["header_row"],
            "mapping": dumps(values["mapping"]),
            "actor": values["actor"],
            "now": now,
        },
    )
    return import_id


def get_import(conn: Connection, import_id: uuid.UUID, *, lock: bool = False) -> RowMapping | None:
    suffix = " FOR UPDATE" if lock else ""
    return (
        conn.execute(
            text(f"SELECT {IMPORT_COLUMNS} FROM budget_imports WHERE id = :id{suffix}"),  # noqa: S608
            {"id": import_id},
        )
        .mappings()
        .first()
    )


def update_import(
    conn: Connection,
    import_id: uuid.UUID,
    values: dict[str, Any],
    *,
    actor: uuid.UUID | None,
    now: datetime,
) -> None:
    allowed = {
        "status": "{c} = :{c}",
        "sheet_name": "{c} = :{c}",
        "header_row": "{c} = :{c}",
        "mapping": "{c} = CAST(:{c} AS jsonb)",
        "options": "{c} = CAST(:{c} AS jsonb)",
        "preview_summary": "{c} = CAST(:{c} AS jsonb)",
        "template_id": "{c} = :{c}",
        "version_ids": "{c} = CAST(:{c} AS jsonb)",
        "committed_by": "{c} = :{c}",
        "committed_at": "{c} = :{c}",
    }
    unknown = set(values) - set(allowed)
    if unknown:
        raise ValueError(f"not updatable: {sorted(unknown)}")
    parts = [allowed[c].format(c=c) for c in sorted(values)]
    params = {c: dumps(v) if "jsonb" in allowed[c] else v for c, v in values.items()}
    conn.execute(
        text(
            f"UPDATE budget_imports SET {', '.join(parts)}, updated_at = :now,"  # noqa: S608
            " updated_by = :actor, row_version = row_version + 1 WHERE id = :id"
        ),
        {**params, "id": import_id, "now": now, "actor": actor},
    )


# --------------------------------------------------------------------------- templates


def list_templates(conn: Connection, kind: str) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT id, kind, name, sheet_name, header_row, mapping, options, created_at,"
                " updated_at, row_version FROM import_templates"
                " WHERE kind = :kind AND archived_at IS NULL ORDER BY name"
            ),
            {"kind": kind},
        )
        .mappings()
        .all()
    )


def upsert_template(
    conn: Connection,
    *,
    kind: str,
    name: str,
    sheet_name: str | None,
    header_row: int,
    mapping: dict[str, Any],
    options: dict[str, Any],
    actor: uuid.UUID | None,
    now: datetime,
) -> uuid.UUID:
    value = conn.execute(
        text(
            "INSERT INTO import_templates (id, kind, name, sheet_name, header_row, mapping,"
            " options, created_by, updated_by, created_at, updated_at)"
            " VALUES (:id, :kind, :name, :sheet, :header, CAST(:mapping AS jsonb),"
            " CAST(:options AS jsonb), :actor, :actor, :now, :now)"
            " ON CONFLICT (kind, name) WHERE archived_at IS NULL DO UPDATE SET"
            "  sheet_name = EXCLUDED.sheet_name, header_row = EXCLUDED.header_row,"
            "  mapping = EXCLUDED.mapping, options = EXCLUDED.options,"
            "  updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at,"
            "  row_version = import_templates.row_version + 1"
            " RETURNING id"
        ),
        {
            "id": new_id(),
            "kind": kind,
            "name": name,
            "sheet": sheet_name,
            "header": header_row,
            "mapping": dumps(mapping),
            "options": dumps(options),
            "actor": actor,
            "now": now,
        },
    ).scalar_one()
    return uuid.UUID(str(value))


# --------------------------------------------------------------------------- versions

VERSION_COLUMNS = (
    "id, fiscal_year, version_no, name, status, import_id, line_count, totals, committed_by,"
    " committed_at, created_at, updated_at, row_version"
)


def lock_fiscal_year(conn: Connection, fiscal_year: str) -> None:
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"budget:{fiscal_year}"},
    )


def active_version(conn: Connection, fiscal_year: str) -> RowMapping | None:
    return (
        conn.execute(
            text(
                f"SELECT {VERSION_COLUMNS} FROM budget_versions"  # noqa: S608
                " WHERE fiscal_year = :fy AND status = 'active'"
            ),
            {"fy": fiscal_year},
        )
        .mappings()
        .first()
    )


def next_version_no(conn: Connection, fiscal_year: str) -> int:
    value = conn.execute(
        text(
            "SELECT coalesce(max(version_no), 0) + 1 FROM budget_versions WHERE fiscal_year = :fy"
        ),
        {"fy": fiscal_year},
    ).scalar_one()
    return int(value)


def supersede(conn: Connection, version_id: uuid.UUID, now: datetime) -> None:
    conn.execute(
        text(
            "UPDATE budget_versions SET status = 'superseded', updated_at = :now,"
            " row_version = row_version + 1 WHERE id = :id"
        ),
        {"id": version_id, "now": now},
    )


def insert_version(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    version_id = new_id()
    conn.execute(
        text(
            "INSERT INTO budget_versions (id, fiscal_year, version_no, name, status, import_id,"
            " line_count, totals, committed_by, committed_at, created_by, updated_by, created_at,"
            " updated_at)"
            " VALUES (:id, :fy, :no, :name, 'active', :import_id, :lines, CAST(:totals AS jsonb),"
            " :actor, :now, :actor, :actor, :now, :now)"
        ),
        {
            "id": version_id,
            "fy": values["fiscal_year"],
            "no": values["version_no"],
            "name": values["name"],
            "import_id": values["import_id"],
            "lines": values["line_count"],
            "totals": dumps(values["totals"]),
            "actor": values["actor"],
            "now": now,
        },
    )
    return version_id


def get_version(conn: Connection, version_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text(f"SELECT {VERSION_COLUMNS} FROM budget_versions WHERE id = :id"),  # noqa: S608
            {"id": version_id},
        )
        .mappings()
        .first()
    )


def previous_version(conn: Connection, fiscal_year: str, version_no: int) -> RowMapping | None:
    return (
        conn.execute(
            text(
                f"SELECT {VERSION_COLUMNS} FROM budget_versions"  # noqa: S608
                " WHERE fiscal_year = :fy AND version_no < :no ORDER BY version_no DESC LIMIT 1"
            ),
            {"fy": fiscal_year, "no": version_no},
        )
        .mappings()
        .first()
    )


def list_versions(
    conn: Connection, *, fiscal_year: str | None, after: tuple[str, uuid.UUID] | None, limit: int
) -> list[RowMapping]:
    where = ["true"]
    params: dict[str, Any] = {"limit": limit}
    if fiscal_year:
        where.append("fiscal_year = :fy")
        params["fy"] = fiscal_year
    if after:
        where.append("(committed_at, id) < (CAST(:after_at AS timestamptz), :after_id)")
        params["after_at"], params["after_id"] = after
    return list(
        conn.execute(
            text(
                f"SELECT {VERSION_COLUMNS} FROM budget_versions"  # noqa: S608
                f" WHERE {' AND '.join(where)} ORDER BY committed_at DESC, id DESC LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def fiscal_years(conn: Connection) -> list[str]:
    return [
        str(r[0])
        for r in conn.execute(
            text(
                "SELECT fiscal_year FROM budget_versions WHERE status = 'active'"
                " ORDER BY fiscal_year DESC"
            )
        ).all()
    ]


# --------------------------------------------------------------------------- lines

LINE_COLUMNS = (
    "l.id, l.version_id, l.department_id, dep.code AS department_code,"
    " dep.name AS department_name, l.fiscal_year, l.cost_centre, l.project_code, l.vendor_name,"
    " l.vendor_id, l.description, l.amount, l.currency, l.line_key, l.source_row,"
    " v.version_no, v.status AS version_status, l.created_at"
)
_LINE_FROM = (
    " FROM budget_lines l JOIN budget_versions v ON v.id = l.version_id"
    " JOIN departments dep ON dep.id = l.department_id"
)


def insert_line(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    line_id = new_id()
    conn.execute(
        text(
            "INSERT INTO budget_lines (id, version_id, department_id, fiscal_year, cost_centre,"
            " project_code, vendor_name, vendor_id, description, amount, currency, line_key,"
            " source_row, created_by, updated_by, created_at, updated_at)"
            " VALUES (:id, :version_id, :department_id, :fiscal_year, :cost_centre,"
            " :project_code, :vendor_name, :vendor_id, :description, :amount, :currency,"
            " :line_key, :source_row, :actor, :actor, :now, :now)"
        ),
        {**values, "id": line_id, "now": now},
    )
    return line_id


def get_line(conn: Connection, line_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text(f"SELECT {LINE_COLUMNS}{_LINE_FROM} WHERE l.id = :id"),
            {"id": line_id},
        )
        .mappings()
        .first()
    )


def active_line_for_key(conn: Connection, key: str) -> RowMapping | None:
    return (
        conn.execute(
            text(
                f"SELECT {LINE_COLUMNS}{_LINE_FROM} WHERE l.line_key = :key AND v.status = 'active'"
            ),
            {"key": key},
        )
        .mappings()
        .first()
    )


def version_lines(conn: Connection, version_id: uuid.UUID) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                f"SELECT {LINE_COLUMNS}{_LINE_FROM}"
                " WHERE l.version_id = :id ORDER BY dep.code, l.cost_centre, l.project_code, l.id"
            ),
            {"id": version_id},
        )
        .mappings()
        .all()
    )


def lines_page(
    conn: Connection,
    *,
    version_id: uuid.UUID | None,
    active_only: bool,
    fiscal_year: str | None,
    department_id: uuid.UUID | None,
    currency: str | None,
    q: str | None,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    where = ["true"]
    params: dict[str, Any] = {"limit": limit}
    if version_id:
        where.append("l.version_id = :version_id")
        params["version_id"] = version_id
    if active_only:
        where.append("v.status = 'active'")
    if fiscal_year:
        where.append("l.fiscal_year = :fy")
        params["fy"] = fiscal_year
    if department_id:
        where.append("l.department_id = :dep")
        params["dep"] = department_id
    if currency:
        where.append("l.currency = :cur")
        params["cur"] = currency
    if q:
        where.append(
            "(l.cost_centre ILIKE :q OR l.project_code ILIKE :q OR l.description ILIKE :q"
            " OR l.vendor_name ILIKE :q)"
        )
        params["q"] = f"%{q}%"
    sort = "dep.code || '|' || l.cost_centre || '|' || l.project_code"
    if after:
        where.append(f"({sort}, l.id) > (:after_key, :after_id)")
        params["after_key"], params["after_id"] = after
    return list(
        conn.execute(
            text(
                f"SELECT {LINE_COLUMNS}, {sort} AS sort_key{_LINE_FROM}"
                f" WHERE {' AND '.join(where)} ORDER BY {sort}, l.id LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def candidate_lines(
    conn: Connection,
    *,
    department_id: uuid.UUID,
    fiscal_year: str,
    currency: str,
    project_code: str | None,
    vendor_id: uuid.UUID | None,
    limit: int,
) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                f"SELECT {LINE_COLUMNS}{_LINE_FROM}"
                " WHERE v.status = 'active' AND l.department_id = :dep AND l.fiscal_year = :fy"
                " AND l.currency = :cur"
                " AND ((CAST(:pc AS text) IS NOT NULL AND upper(l.project_code) = upper(:pc))"
                "  OR (CAST(:vendor AS uuid) IS NOT NULL AND l.vendor_id = :vendor))"
                " ORDER BY l.cost_centre, l.project_code, l.id LIMIT :limit"
            ),
            {
                "dep": department_id,
                "fy": fiscal_year,
                "cur": currency,
                "pc": project_code,
                "vendor": vendor_id,
                "limit": limit,
            },
        )
        .mappings()
        .all()
    )


def has_active_lines(
    conn: Connection, department_id: uuid.UUID, fiscal_year: str, currency: str | None
) -> bool:
    return bool(
        conn.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM budget_lines l JOIN budget_versions v"
                " ON v.id = l.version_id WHERE v.status = 'active' AND l.department_id = :dep"
                " AND l.fiscal_year = :fy AND (CAST(:cur AS text) IS NULL OR l.currency = :cur))"
            ),
            {"dep": department_id, "fy": fiscal_year, "cur": currency},
        ).scalar_one()
    )


def totals_by_department(conn: Connection, fiscal_year: str) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                "SELECT l.department_id, dep.code AS department_code, dep.name AS department_name,"
                " l.currency, sum(l.amount) AS amount, count(*) AS lines"
                f"{_LINE_FROM} WHERE v.status = 'active' AND l.fiscal_year = :fy"
                " GROUP BY l.department_id, dep.code, dep.name, l.currency"
                " ORDER BY dep.code, l.currency"
            ),
            {"fy": fiscal_year},
        )
        .mappings()
        .all()
    )


def amount_sum(rows: list[RowMapping]) -> Decimal:
    return sum((Decimal(r["amount"]) for r in rows), Decimal(0))
