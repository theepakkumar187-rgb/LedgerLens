"""Budget service: the import wizard (upload, sheet, mapping, preview, commit), saved import
templates, budget versions with diffs, and budget line queries for allocations.

A commit creates one new version per fiscal year in the file and supersedes the previous active
version. Lines keep a `line_key` (department, fiscal year, cost centre, project code, currency),
so spend recorded against an earlier version still counts against the same line.
"""

from __future__ import annotations

import csv
import hashlib
import io
import uuid
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from sqlalchemy import Connection, RowMapping

from ledgerlens.core.authz import register_permission
from ledgerlens.core.errors import Conflict, NotFound, ValidationProblem
from ledgerlens.core.storage import ObjectStore
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import UnitOfWork, check_if_match, make_etag
from ledgerlens.modules.budget import repository as repo
from ledgerlens.modules.budget.domain import (
    FIELDS,
    PREVIEW_ROWS,
    ImportOptions,
    Preview,
    SheetData,
    build_preview,
    detect_header_row,
    diff_lines,
    headers_of,
    line_key,
    parse_fiscal_year,
    suggest_mapping,
)
from ledgerlens.modules.vendors import service as vendors_service

register_permission(
    "budget:import", "Import budget workbooks and commit budget versions", ["Admin", "Finance"]
)

MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_SHEET_ROWS = 50_000
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class BudgetImport:
    id: uuid.UUID
    filename: str
    status: str
    sheets: list[dict[str, Any]]
    sheet_name: str | None
    header_row: int | None
    mapping: dict[str, str | None]
    options: dict[str, Any]
    preview_summary: dict[str, Any] | None
    template_id: uuid.UUID | None
    version_ids: list[str]
    committed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    row_version: int

    @property
    def etag(self) -> str:
        return make_etag(self.id, self.row_version)

    @classmethod
    def from_row(cls, row: Mapping[Any, Any]) -> BudgetImport:
        return cls(
            id=row["id"],
            filename=row["filename"],
            status=row["status"],
            sheets=list(row["sheets"] or []),
            sheet_name=row["sheet_name"],
            header_row=row["header_row"],
            mapping=dict(row["mapping"] or {}),
            options=dict(row["options"] or {}),
            preview_summary=row["preview_summary"],
            template_id=row["template_id"],
            version_ids=[str(v) for v in row["version_ids"] or []],
            committed_at=row["committed_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            row_version=row["row_version"],
        )


@dataclass(frozen=True)
class BudgetVersion:
    id: uuid.UUID
    fiscal_year: str
    version_no: int
    name: str
    status: str
    import_id: uuid.UUID | None
    line_count: int
    totals: list[dict[str, Any]]
    committed_by: uuid.UUID | None
    committed_at: datetime

    @classmethod
    def from_row(cls, row: RowMapping) -> BudgetVersion:
        return cls(
            id=row["id"],
            fiscal_year=row["fiscal_year"],
            version_no=row["version_no"],
            name=row["name"],
            status=row["status"],
            import_id=row["import_id"],
            line_count=row["line_count"],
            totals=list(row["totals"] or []),
            committed_by=row["committed_by"],
            committed_at=row["committed_at"],
        )


@dataclass(frozen=True)
class BudgetLine:
    id: uuid.UUID
    version_id: uuid.UUID
    version_no: int
    version_status: str
    department_id: uuid.UUID
    department_code: str
    department_name: str
    fiscal_year: str
    cost_centre: str
    project_code: str
    vendor_name: str | None
    vendor_id: uuid.UUID | None
    description: str
    amount: Decimal
    currency: str
    line_key: str

    @property
    def active(self) -> bool:
        return self.version_status == "active"

    @classmethod
    def from_row(cls, row: RowMapping) -> BudgetLine:
        return cls(
            id=row["id"],
            version_id=row["version_id"],
            version_no=row["version_no"],
            version_status=row["version_status"],
            department_id=row["department_id"],
            department_code=row["department_code"],
            department_name=row["department_name"],
            fiscal_year=row["fiscal_year"],
            cost_centre=row["cost_centre"],
            project_code=row["project_code"],
            vendor_name=row["vendor_name"],
            vendor_id=row["vendor_id"],
            description=row["description"],
            amount=Decimal(row["amount"]),
            currency=row["currency"].strip(),
            line_key=row["line_key"],
        )


@dataclass(frozen=True)
class DiffEntry:
    line_key: str
    change: str
    department_code: str
    cost_centre: str
    project_code: str
    description: str
    currency: str
    before: Decimal | None
    after: Decimal | None


@dataclass(frozen=True)
class VersionDiff:
    base: BudgetVersion | None
    target: BudgetVersion
    entries: list[DiffEntry]
    unchanged: int


# --------------------------------------------------------------------------- workbook reading


def read_sheets(filename: str | None, data: bytes) -> list[SheetData]:
    """Every worksheet as values, with hidden rows, hidden sheets and merged ranges."""
    if not data:
        raise ValidationProblem([{"pointer": "/file", "detail": "The file is empty."}])
    if len(data) > MAX_IMPORT_BYTES:
        raise ValidationProblem(
            [{"pointer": "/file", "detail": "The file is larger than 10 MB."}],
            detail="The file is too large.",
        )
    if data[:4] == b"PK\x03\x04":
        try:
            workbook = load_workbook(io.BytesIO(data), data_only=True)
        except Exception as exc:  # openpyxl raises many types for damaged files
            raise ValidationProblem(
                [{"pointer": "/file", "detail": "The workbook cannot be read."}],
                detail="The workbook cannot be read.",
            ) from exc
        sheets = []
        for ws in workbook.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)][:MAX_SHEET_ROWS]
            hidden = frozenset(i for i, dim in ws.row_dimensions.items() if dim.hidden)
            merged = tuple(
                (r.min_row, r.min_col, r.max_row, r.max_col) for r in ws.merged_cells.ranges
            )
            sheets.append(
                SheetData(ws.title, rows, hidden, merged, hidden=ws.sheet_state != "visible")
            )
        return sheets
    name = (filename or "").lower()
    if not name.endswith((".csv", ".txt")):
        raise ValidationProblem(
            [{"pointer": "/file", "detail": "Upload an XLSX workbook or a CSV file."}],
            detail="Unsupported file type.",
        )
    try:
        decoded = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        decoded = data.decode("latin-1")
    try:
        dialect: Any = csv.Sniffer().sniff(decoded[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    table = [list(r) for r in csv.reader(io.StringIO(decoded), dialect)][:MAX_SHEET_ROWS]
    return [SheetData("CSV", [[c if c != "" else None for c in r] for r in table])]


def _range_label(r: tuple[int, int, int, int]) -> str:
    return f"{get_column_letter(r[1])}{r[0]}:{get_column_letter(r[3])}{r[2]}"


def _cell_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)[:200]


def sheet_info(sheet: SheetData) -> dict[str, Any]:
    header_row = detect_header_row(sheet.rows)
    headers = headers_of(sheet.rows, header_row) if header_row else []
    start = header_row or 0
    sample = [
        [_cell_text(c) for c in row]
        for row in sheet.rows[start : start + 8]
        if any(c is not None for c in row)
    ]
    return {
        "name": sheet.name,
        "hidden": sheet.hidden,
        "rowCount": len(sheet.rows),
        "columnCount": max((len(r) for r in sheet.rows), default=0),
        "hiddenRows": sorted(sheet.hidden_rows)[:200],
        "mergedRanges": [_range_label(r) for r in sheet.merged_ranges][:200],
        "headerRow": header_row,
        "headers": headers,
        "sampleRows": sample,
    }


def _department_lookup(conn: Connection) -> dict[str, Any]:
    lookup: dict[str, Any] = {}
    for row in repo.departments(conn):
        lookup[str(row["code"]).upper()] = row["id"]
        lookup.setdefault(str(row["name"]).upper(), row["id"])
    return lookup


# --------------------------------------------------------------------------- import wizard


def get_import(conn: Connection, import_id: uuid.UUID) -> BudgetImport:
    row = repo.get_import(conn, import_id)
    if row is None:
        raise NotFound("import not found", code="budget.import_not_found")
    return BudgetImport.from_row(row)


def create_import(
    uow: UnitOfWork,
    *,
    store: ObjectStore,
    filename: str | None,
    data: bytes,
    clock: Clock = system_clock,
) -> BudgetImport:
    """Step 1: store the file, list its sheets and suggest a sheet, header row and mapping
    (from a saved template whose headers match, otherwise from known column names)."""
    sheets = read_sheets(filename, data)
    infos = [sheet_info(s) for s in sheets]
    chosen = next((i for i in infos if i["headerRow"] and not i["hidden"]), infos[0])
    mapping = suggest_mapping(chosen["headers"])
    template_id = None
    for template in repo.list_templates(uow.conn, "budget"):
        labels = {h.casefold() for h in chosen["headers"]}
        wanted = {str(v).casefold() for v in (template["mapping"] or {}).values() if v}
        if wanted and wanted <= labels:
            mapping = {k: template["mapping"].get(k) for k in FIELDS}
            template_id = template["id"]
            break
    sha = hashlib.sha256(data).hexdigest()
    extension = "xlsx" if data[:4] == b"PK\x03\x04" else "csv"
    key = f"budget-imports/{sha[:2]}/{sha}.{extension}"
    if not store.exists(key):
        store.put(key, data, content_type=XLSX_MIME if extension == "xlsx" else "text/csv")
    now = clock.now()
    import_id = repo.insert_import(
        uow.conn,
        {
            "filename": (filename or f"budget.{extension}")[:255],
            "sha256": sha,
            "storage_key": key,
            "sheets": infos,
            "sheet_name": chosen["name"],
            "header_row": chosen["headerRow"],
            "mapping": mapping,
            "actor": uow.actor_id,
        },
        now,
    )
    if template_id:
        repo.update_import(
            uow.conn, import_id, {"template_id": template_id}, actor=uow.actor_id, now=now
        )
    uow.audit(
        "budget.import_uploaded",
        "budget_import",
        import_id,
        after={"filename": filename, "sha256": sha, "sheets": [s["name"] for s in infos]},
    )
    return get_import(uow.conn, import_id)


def _sheet(sheets: list[SheetData], name: str | None) -> SheetData:
    for sheet in sheets:
        if sheet.name == name:
            return sheet
    raise ValidationProblem([{"pointer": "/sheetName", "detail": "Choose one of the sheets."}])


def _options(data: dict[str, Any]) -> ImportOptions:
    return ImportOptions(
        default_fiscal_year=data.get("defaultFiscalYear"),
        default_currency=data.get("defaultCurrency"),
        include_hidden_rows=bool(data.get("includeHiddenRows")),
    )


def _preview_for(conn: Connection, store: ObjectStore, item: BudgetImport) -> Preview:
    row = repo.get_import(conn, item.id)
    if row is None:
        raise NotFound("import not found", code="budget.import_not_found")
    sheets = read_sheets(item.filename, store.get(row["storage_key"]))
    sheet = _sheet(sheets, item.sheet_name)
    if not item.header_row:
        return Preview(issues=[{"code": "mapping.no_header", "detail": "Choose the header row."}])
    return build_preview(
        sheet,
        header_row=item.header_row,
        mapping=item.mapping,
        options=_options(item.options),
        departments=_department_lookup(conn),
    )


def preview(conn: Connection, store: ObjectStore, import_id: uuid.UUID) -> Preview:
    return _preview_for(conn, store, get_import(conn, import_id))


def set_mapping(
    uow: UnitOfWork,
    import_id: uuid.UUID,
    *,
    store: ObjectStore,
    if_match: str | None,
    sheet_name: str,
    header_row: int,
    mapping: dict[str, str | None],
    options: dict[str, Any],
    template_name: str | None = None,
    clock: Clock = system_clock,
) -> tuple[BudgetImport, Preview]:
    """Steps 2 and 3: choose sheet, header row and column mapping; returns the validated
    preview. Optionally saves the mapping as a named template for the next import."""
    row = repo.get_import(uow.conn, import_id, lock=True)
    if row is None:
        raise NotFound("import not found", code="budget.import_not_found")
    check_if_match(if_match, make_etag(row["id"], row["row_version"]))
    if row["status"] == "committed":
        raise Conflict("This import was already committed.", code="budget.import_committed")
    unknown = set(mapping) - set(FIELDS)
    if unknown:
        raise ValidationProblem(
            [{"pointer": f"/mapping/{k}", "detail": "Unknown field."} for k in sorted(unknown)]
        )
    fy = options.get("defaultFiscalYear")
    if fy and parse_fiscal_year(fy) is None:
        raise ValidationProblem(
            [{"pointer": "/defaultFiscalYear", "detail": "Use a fiscal year like FY2027."}]
        )
    sheets = read_sheets(row["filename"], store.get(row["storage_key"]))
    sheet = _sheet(sheets, sheet_name)
    if header_row < 1 or header_row > max(len(sheet.rows), 1):
        raise ValidationProblem([{"pointer": "/headerRow", "detail": "Choose a row in the sheet."}])
    now = clock.now()
    values: dict[str, Any] = {
        "status": "mapped",
        "sheet_name": sheet_name,
        "header_row": header_row,
        "mapping": {k: mapping.get(k) for k in FIELDS},
        "options": options,
    }
    if template_name and template_name.strip():
        values["template_id"] = repo.upsert_template(
            uow.conn,
            kind="budget",
            name=template_name.strip()[:100],
            sheet_name=sheet_name,
            header_row=header_row,
            mapping=values["mapping"],
            options=options,
            actor=uow.actor_id,
            now=now,
        )
    item = BudgetImport.from_row({**row, **values, "row_version": row["row_version"]})
    result = build_preview(
        sheet,
        header_row=header_row,
        mapping=item.mapping,
        options=_options(options),
        departments=_department_lookup(uow.conn),
    )
    values["preview_summary"] = result.summary()
    repo.update_import(uow.conn, import_id, values, actor=uow.actor_id, now=now)
    uow.audit(
        "budget.import_mapped",
        "budget_import",
        import_id,
        after={
            "sheet": sheet_name,
            "headerRow": header_row,
            "mapping": values["mapping"],
            "counts": result.counts(),
            "template": template_name,
        },
    )
    return get_import(uow.conn, import_id), result


def commit_import(
    uow: UnitOfWork,
    import_id: uuid.UUID,
    *,
    store: ObjectStore,
    if_match: str | None,
    skip_invalid_rows: bool = False,
    clock: Clock = system_clock,
) -> list[BudgetVersion]:
    """Step 4: create a new active version per fiscal year from the valid rows."""
    row = repo.get_import(uow.conn, import_id, lock=True)
    if row is None:
        raise NotFound("import not found", code="budget.import_not_found")
    check_if_match(if_match, make_etag(row["id"], row["row_version"]))
    if row["status"] == "committed":
        raise Conflict("This import was already committed.", code="budget.import_committed")
    if row["status"] != "mapped":
        raise Conflict("Map the columns first.", code="budget.import_not_mapped")
    item = BudgetImport.from_row(row)
    result = _preview_for(uow.conn, store, item)
    counts = result.counts()
    valid = result.valid_rows
    if not valid:
        raise ValidationProblem(
            [{"pointer": "/", "detail": "There are no valid rows to import."}],
            detail="Nothing to import.",
        )
    if counts["error"] and not skip_invalid_rows:
        raise ValidationProblem(
            [{"pointer": "/skipInvalidRows", "detail": f"{counts['error']} row(s) have errors."}],
            detail="Fix the errors or choose to skip invalid rows.",
        )
    now = clock.now()
    by_year: dict[str, list[Any]] = defaultdict(list)
    for line in valid:
        by_year[line.fiscal_year or ""].append(line)
    versions: list[uuid.UUID] = []
    vendor_cache: dict[str, uuid.UUID | None] = {}
    for fiscal_year in sorted(by_year):
        repo.lock_fiscal_year(uow.conn, fiscal_year)
        previous = repo.active_version(uow.conn, fiscal_year)
        if previous is not None:
            repo.supersede(uow.conn, previous["id"], now)
        number = repo.next_version_no(uow.conn, fiscal_year)
        lines = by_year[fiscal_year]
        totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for line in lines:
            totals[(line.department_code, line.currency)] += line.amount
        version_id = repo.insert_version(
            uow.conn,
            {
                "fiscal_year": fiscal_year,
                "version_no": number,
                "name": f"{fiscal_year} v{number}",
                "import_id": import_id,
                "line_count": len(lines),
                "totals": [
                    {"departmentCode": d, "amount": {"amount": f"{a:.4f}", "currency": c}}
                    for (d, c), a in sorted(totals.items())
                ],
                "actor": uow.actor_id,
            },
            now,
        )
        for line in lines:
            vendor_id = None
            if line.vendor:
                if line.vendor not in vendor_cache:
                    resolution = vendors_service.resolve_vendor(
                        uow.conn,
                        line.vendor,
                        source_type="budget",
                        source_id=version_id,
                        clock=clock,
                    )
                    vendor_cache[line.vendor] = (
                        resolution.vendor_id if resolution.status == "confirmed" else None
                    )
                vendor_id = vendor_cache[line.vendor]
            repo.insert_line(
                uow.conn,
                {
                    "version_id": version_id,
                    "department_id": line.department_id,
                    "fiscal_year": fiscal_year,
                    "cost_centre": line.cost_centre,
                    "project_code": line.project_code,
                    "vendor_name": line.vendor,
                    "vendor_id": vendor_id,
                    "description": line.description,
                    "amount": line.amount,
                    "currency": line.currency,
                    "line_key": line.line_key,
                    "source_row": line.row_number,
                    "actor": uow.actor_id,
                },
                now,
            )
        versions.append(version_id)
        uow.audit(
            "budget.version_committed",
            "budget_version",
            version_id,
            before={"activeVersionId": previous["id"]} if previous else None,
            after={
                "fiscalYear": fiscal_year,
                "versionNo": number,
                "lines": len(lines),
                "importId": import_id,
                "skippedRows": counts["error"] + counts["skipped"],
            },
        )
    repo.update_import(
        uow.conn,
        import_id,
        {
            "status": "committed",
            "version_ids": [str(v) for v in versions],
            "committed_by": uow.actor_id,
            "committed_at": now,
            "preview_summary": result.summary(),
        },
        actor=uow.actor_id,
        now=now,
    )
    uow.publish(
        "budget.version_committed.v1",
        aggregate_type="budget_import",
        aggregate_id=import_id,
        payload={"versionIds": [str(v) for v in versions]},
    )
    return [get_version(uow.conn, v) for v in versions]


def list_templates(conn: Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in repo.list_templates(conn, "budget")]


# --------------------------------------------------------------------------- versions


def get_version(conn: Connection, version_id: uuid.UUID) -> BudgetVersion:
    row = repo.get_version(conn, version_id)
    if row is None:
        raise NotFound("budget version not found", code="budget.version_not_found")
    return BudgetVersion.from_row(row)


def list_versions(
    conn: Connection,
    *,
    fiscal_year: str | None = None,
    after: tuple[str, uuid.UUID] | None = None,
    limit: int = 50,
) -> tuple[list[BudgetVersion], tuple[str, uuid.UUID] | None]:
    rows = repo.list_versions(conn, fiscal_year=fiscal_year, after=after, limit=limit + 1)
    page = rows[:limit]
    nxt = (
        (page[-1]["committed_at"].isoformat(), page[-1]["id"])
        if len(rows) > limit and page
        else None
    )
    return [BudgetVersion.from_row(r) for r in page], nxt


def fiscal_years(conn: Connection) -> list[str]:
    return repo.fiscal_years(conn)


def diff_versions(
    conn: Connection, version_id: uuid.UUID, against: uuid.UUID | None = None
) -> VersionDiff:
    """Lines added, removed and changed from `against` (default: the previous version of the
    same fiscal year) to `version_id`. Only lines the caller can see are compared."""
    target = get_version(conn, version_id)
    if against is not None:
        base: BudgetVersion | None = get_version(conn, against)
    else:
        previous = repo.previous_version(conn, target.fiscal_year, target.version_no)
        base = BudgetVersion.from_row(previous) if previous else None
    target_lines = {
        r["line_key"]: BudgetLine.from_row(r) for r in repo.version_lines(conn, target.id)
    }
    base_lines = (
        {r["line_key"]: BudgetLine.from_row(r) for r in repo.version_lines(conn, base.id)}
        if base
        else {}
    )
    diff = diff_lines(base_lines.values(), target_lines.values())
    entries: list[DiffEntry] = []

    def entry(key: str, change: str, before: Decimal | None, after: Decimal | None) -> DiffEntry:
        line = target_lines.get(key) or base_lines[key]
        return DiffEntry(
            key,
            change,
            line.department_code,
            line.cost_centre,
            line.project_code,
            line.description,
            line.currency,
            before,
            after,
        )

    entries += [entry(k, "added", None, target_lines[k].amount) for k in diff.added]
    entries += [entry(k, "removed", base_lines[k].amount, None) for k in diff.removed]
    entries += [entry(k, "changed", old, new) for k, old, new in diff.changed]
    entries.sort(key=lambda e: (e.department_code, e.cost_centre, e.project_code))
    return VersionDiff(base, target, entries, diff.unchanged)


# --------------------------------------------------------------------------- lines


def get_line(conn: Connection, line_id: uuid.UUID) -> BudgetLine:
    row = repo.get_line(conn, line_id)
    if row is None:
        raise NotFound("budget line not found", code="budget.line_not_found")
    return BudgetLine.from_row(row)


def find_line(conn: Connection, line_id: uuid.UUID) -> BudgetLine | None:
    row = repo.get_line(conn, line_id)
    return BudgetLine.from_row(row) if row else None


def active_line_for_key(conn: Connection, line_key: str) -> BudgetLine | None:
    row = repo.active_line_for_key(conn, line_key)
    return BudgetLine.from_row(row) if row else None


def make_line_key(
    department_id: uuid.UUID, fiscal_year: str, cost_centre: str, project_code: str, currency: str
) -> str:
    return line_key(department_id, fiscal_year, cost_centre, project_code, currency)


def list_lines(
    conn: Connection,
    *,
    version_id: uuid.UUID | None = None,
    active_only: bool = False,
    fiscal_year: str | None = None,
    department_id: uuid.UUID | None = None,
    currency: str | None = None,
    q: str | None = None,
    after: tuple[str, uuid.UUID] | None = None,
    limit: int = 50,
) -> tuple[list[BudgetLine], tuple[str, uuid.UUID] | None]:
    rows = repo.lines_page(
        conn,
        version_id=version_id,
        active_only=active_only,
        fiscal_year=fiscal_year,
        department_id=department_id,
        currency=currency,
        q=q,
        after=after,
        limit=limit + 1,
    )
    page = rows[:limit]
    nxt = (str(page[-1]["sort_key"]), page[-1]["id"]) if len(rows) > limit and page else None
    return [BudgetLine.from_row(r) for r in page], nxt


def candidate_lines(
    conn: Connection,
    *,
    department_id: uuid.UUID,
    fiscal_year: str,
    currency: str,
    project_code: str | None,
    vendor_id: uuid.UUID | None,
    limit: int = 10,
) -> list[BudgetLine]:
    """Active lines in the department, fiscal year and currency that share the invoice's
    project code or vendor."""
    if not project_code and vendor_id is None:
        return []
    return [
        BudgetLine.from_row(r)
        for r in repo.candidate_lines(
            conn,
            department_id=department_id,
            fiscal_year=fiscal_year,
            currency=currency,
            project_code=project_code,
            vendor_id=vendor_id,
            limit=limit,
        )
    ]


def has_active_budget(
    conn: Connection, department_id: uuid.UUID, fiscal_year: str, currency: str | None = None
) -> bool:
    return repo.has_active_lines(conn, department_id, fiscal_year, currency)


def totals_by_department(conn: Connection, fiscal_year: str) -> list[dict[str, Any]]:
    return [dict(r) for r in repo.totals_by_department(conn, fiscal_year)]


__all__ = [
    "PREVIEW_ROWS",
    "BudgetImport",
    "BudgetLine",
    "BudgetVersion",
    "DiffEntry",
    "Preview",
    "VersionDiff",
    "active_line_for_key",
    "candidate_lines",
    "commit_import",
    "create_import",
    "diff_versions",
    "find_line",
    "fiscal_years",
    "get_import",
    "get_line",
    "get_version",
    "has_active_budget",
    "list_lines",
    "list_templates",
    "list_versions",
    "make_line_key",
    "preview",
    "read_sheets",
    "set_mapping",
    "totals_by_department",
]
