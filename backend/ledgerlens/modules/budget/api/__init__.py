"""Budget API: the import wizard (upload, mapping with preview, commit), import templates,
budget versions, version lines and version diffs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, File, Header, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import Field

from ledgerlens.core.authz import require_permission
from ledgerlens.core.storage import ObjectStore
from ledgerlens.core.web import (
    MAX_PAGE_LIMIT,
    ApiModel,
    MoneyModel,
    OpenApiModel,
    UoW,
    decode_position,
    encode_position,
)
from ledgerlens.modules.budget import service as budget

router = APIRouter(prefix="/api/v1", tags=["budget"])

IF_MATCH_RESPONSES: dict[int | str, dict[str, Any]] = {
    412: {"description": "Changed by someone else"},
    428: {"description": "If-Match missing"},
}
FISCAL_YEAR = Annotated[str | None, Query(alias="fiscalYear", pattern=r"^FY\d{4}$")]


class SheetOut(ApiModel):
    name: str
    hidden: bool
    row_count: int
    column_count: int
    hidden_rows: list[int]
    merged_ranges: list[str]
    header_row: int | None
    headers: list[str]
    sample_rows: list[list[str | None]]


class ColumnMapping(ApiModel):
    department: str | None = None
    cost_centre: str | None = None
    project_code: str | None = None
    vendor: str | None = None
    description: str | None = None
    fiscal_year: str | None = None
    amount: str | None = None
    currency: str | None = None


class ImportOptionsIn(ApiModel):
    default_fiscal_year: str | None = Field(default=None, max_length=20)
    default_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    include_hidden_rows: bool = False


class BudgetImportOut(ApiModel):
    id: uuid.UUID
    filename: str
    status: str = Field(description="uploaded, mapped or committed")
    sheets: list[SheetOut]
    sheet_name: str | None
    header_row: int | None
    mapping: ColumnMapping
    options: ImportOptionsIn
    template_id: uuid.UUID | None
    version_ids: list[uuid.UUID]
    committed_at: datetime | None
    created_at: datetime
    etag: str


class MappingIn(ApiModel):
    sheet_name: str = Field(min_length=1, max_length=200)
    header_row: int = Field(ge=1, le=1000)
    mapping: ColumnMapping
    options: ImportOptionsIn = Field(default_factory=ImportOptionsIn)
    template_name: str | None = Field(default=None, max_length=100)


class PreviewRowOut(ApiModel):
    row_number: int
    status: str = Field(description="valid, warning, error or skipped")
    messages: list[str]
    department_code: str | None
    cost_centre: str | None
    project_code: str | None
    vendor: str | None
    description: str | None
    fiscal_year: str | None
    amount: str | None
    currency: str | None


class PreviewCounts(ApiModel):
    total: int
    valid: int
    warning: int
    error: int
    skipped: int


class PreviewTotal(ApiModel):
    department_code: str
    fiscal_year: str
    amount: MoneyModel
    lines: int


class PreviewIssue(OpenApiModel):
    code: str
    detail: str


class PreviewOut(ApiModel):
    budget_import: BudgetImportOut = Field(alias="import")
    counts: PreviewCounts
    totals: list[PreviewTotal]
    issues: list[PreviewIssue]
    rows: list[PreviewRowOut]
    rows_truncated: bool


class CommitIn(ApiModel):
    skip_invalid_rows: bool = False


class VersionTotal(ApiModel):
    department_code: str
    amount: MoneyModel


class BudgetVersionOut(ApiModel):
    id: uuid.UUID
    fiscal_year: str
    version_no: int
    name: str
    status: str = Field(description="active or superseded")
    import_id: uuid.UUID | None
    line_count: int
    totals: list[VersionTotal]
    committed_by: uuid.UUID | None
    committed_at: datetime


class CommitOut(ApiModel):
    versions: list[BudgetVersionOut]


class BudgetVersionList(ApiModel):
    items: list[BudgetVersionOut]
    next_cursor: str | None
    fiscal_years: list[str]


class BudgetLineOut(ApiModel):
    id: uuid.UUID
    version_id: uuid.UUID
    version_no: int
    active: bool
    department_id: uuid.UUID
    department_code: str
    department_name: str
    fiscal_year: str
    cost_centre: str
    project_code: str
    vendor_name: str | None
    vendor_id: uuid.UUID | None
    description: str
    budget: MoneyModel
    line_key: str


class BudgetLineList(ApiModel):
    items: list[BudgetLineOut]
    next_cursor: str | None


class DiffEntryOut(ApiModel):
    line_key: str
    change: str = Field(description="added, removed or changed")
    department_code: str
    cost_centre: str
    project_code: str
    description: str
    before: MoneyModel | None
    after: MoneyModel | None


class DiffOut(ApiModel):
    base: BudgetVersionOut | None
    target: BudgetVersionOut
    entries: list[DiffEntryOut]
    added: int
    removed: int
    changed: int
    unchanged: int


class TemplateOut(ApiModel):
    id: uuid.UUID
    name: str
    sheet_name: str | None
    header_row: int
    mapping: ColumnMapping
    updated_at: datetime


class TemplateList(ApiModel):
    items: list[TemplateOut]


def _money(amount: Any, currency: str) -> MoneyModel:
    return MoneyModel(amount=f"{amount:.4f}", currency=currency)


def import_out(item: budget.BudgetImport) -> BudgetImportOut:
    return BudgetImportOut(
        id=item.id,
        filename=item.filename,
        status=item.status,
        sheets=[SheetOut.model_validate(s) for s in item.sheets],
        sheet_name=item.sheet_name,
        header_row=item.header_row,
        mapping=ColumnMapping.model_validate(item.mapping),
        options=ImportOptionsIn.model_validate(item.options),
        template_id=item.template_id,
        version_ids=[uuid.UUID(v) for v in item.version_ids],
        committed_at=item.committed_at,
        created_at=item.created_at,
        etag=item.etag,
    )


def version_out(v: budget.BudgetVersion) -> BudgetVersionOut:
    return BudgetVersionOut(
        id=v.id,
        fiscal_year=v.fiscal_year,
        version_no=v.version_no,
        name=v.name,
        status=v.status,
        import_id=v.import_id,
        line_count=v.line_count,
        totals=[VersionTotal.model_validate(t) for t in v.totals],
        committed_by=v.committed_by,
        committed_at=v.committed_at,
    )


def line_out(line: budget.BudgetLine) -> BudgetLineOut:
    return BudgetLineOut(
        id=line.id,
        version_id=line.version_id,
        version_no=line.version_no,
        active=line.active,
        department_id=line.department_id,
        department_code=line.department_code,
        department_name=line.department_name,
        fiscal_year=line.fiscal_year,
        cost_centre=line.cost_centre,
        project_code=line.project_code,
        vendor_name=line.vendor_name,
        vendor_id=line.vendor_id,
        description=line.description,
        budget=_money(line.amount, line.currency),
        line_key=line.line_key,
    )


def _preview_out(item: budget.BudgetImport, preview: budget.Preview) -> PreviewOut:
    summary = preview.summary()
    rows = sorted(preview.rows, key=lambda r: (r.status not in ("error", "warning"), r.row_number))
    return PreviewOut.model_validate(
        {
            "import": import_out(item),
            "counts": summary["counts"],
            "totals": summary["totals"],
            "issues": summary["issues"],
            "rows": [r.to_json() for r in rows[: budget.PREVIEW_ROWS]],
            "rowsTruncated": len(rows) > budget.PREVIEW_ROWS,
        }
    )


def _store(request: Request) -> ObjectStore:
    store: ObjectStore = request.app.state.object_store
    return store


# --------------------------------------------------------------------------- import wizard


@router.post(
    "/budget-imports",
    status_code=201,
    dependencies=[require_permission("budget:import")],
    summary="Upload a budget workbook (XLSX or CSV): lists sheets and suggests a mapping",
)
def create_import(
    request: Request,
    uow: UoW,
    response: Response,
    file: Annotated[UploadFile, File(description="XLSX workbook or CSV file")],
) -> BudgetImportOut:
    data = file.file.read(budget.MAX_IMPORT_BYTES + 1)
    item = budget.create_import(uow, store=_store(request), filename=file.filename, data=data)
    response.headers["ETag"] = item.etag
    response.headers["Location"] = f"/api/v1/budget-imports/{item.id}"
    return import_out(item)


@router.get(
    "/budget-imports/{import_id}",
    dependencies=[require_permission("budget:import")],
    summary="Get a budget import",
)
def get_import(import_id: uuid.UUID, uow: UoW, response: Response) -> BudgetImportOut:
    item = budget.get_import(uow.conn, import_id)
    response.headers["ETag"] = item.etag
    return import_out(item)


@router.put(
    "/budget-imports/{import_id}/mapping",
    dependencies=[require_permission("budget:import")],
    summary="Set sheet, header row and column mapping; returns the validated preview",
    responses=IF_MATCH_RESPONSES,
)
def set_mapping(
    import_id: uuid.UUID,
    body: MappingIn,
    request: Request,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> PreviewOut:
    item, preview = budget.set_mapping(
        uow,
        import_id,
        store=_store(request),
        if_match=if_match,
        sheet_name=body.sheet_name,
        header_row=body.header_row,
        mapping=body.mapping.model_dump(by_alias=False),
        options=body.options.model_dump(by_alias=True),
        template_name=body.template_name,
    )
    response.headers["ETag"] = item.etag
    return _preview_out(item, preview)


@router.get(
    "/budget-imports/{import_id}/preview",
    dependencies=[require_permission("budget:import")],
    summary="The validated preview of the current mapping",
)
def get_preview(import_id: uuid.UUID, request: Request, uow: UoW, response: Response) -> PreviewOut:
    item = budget.get_import(uow.conn, import_id)
    response.headers["ETag"] = item.etag
    return _preview_out(item, budget.preview(uow.conn, _store(request), import_id))


@router.post(
    "/budget-imports/{import_id}/commits",
    status_code=201,
    dependencies=[require_permission("budget:import")],
    summary="Commit the import as new budget versions (Idempotency-Key and If-Match)",
    responses=IF_MATCH_RESPONSES,
)
def commit_import(
    import_id: uuid.UUID,
    body: CommitIn,
    request: Request,
    uow: UoW,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> CommitOut:
    versions = budget.commit_import(
        uow,
        import_id,
        store=_store(request),
        if_match=if_match,
        skip_invalid_rows=body.skip_invalid_rows,
    )
    return CommitOut(versions=[version_out(v) for v in versions])


@router.get(
    "/import-templates",
    dependencies=[require_permission("budget:import")],
    summary="Saved budget column mappings",
)
def list_templates(uow: UoW) -> TemplateList:
    return TemplateList(
        items=[
            TemplateOut(
                id=t["id"],
                name=t["name"],
                sheet_name=t["sheet_name"],
                header_row=t["header_row"],
                mapping=ColumnMapping.model_validate(t["mapping"]),
                updated_at=t["updated_at"],
            )
            for t in budget.list_templates(uow.conn)
        ]
    )


# --------------------------------------------------------------------------- versions


@router.get(
    "/budget-versions",
    dependencies=[require_permission("budget:read")],
    summary="Budget versions, newest first",
)
def list_versions(
    uow: UoW,
    fiscal_year: FISCAL_YEAR = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> BudgetVersionList:
    items, nxt = budget.list_versions(
        uow.conn, fiscal_year=fiscal_year, after=decode_position(cursor), limit=limit
    )
    return BudgetVersionList(
        items=[version_out(v) for v in items],
        next_cursor=encode_position(nxt),
        fiscal_years=budget.fiscal_years(uow.conn),
    )


@router.get(
    "/budget-versions/{version_id}",
    dependencies=[require_permission("budget:read")],
    summary="Get a budget version",
)
def get_version(version_id: uuid.UUID, uow: UoW) -> BudgetVersionOut:
    return version_out(budget.get_version(uow.conn, version_id))


@router.get(
    "/budget-versions/{version_id}/lines",
    dependencies=[require_permission("budget:read")],
    summary="Lines of a budget version (your departments)",
)
def list_version_lines(
    version_id: uuid.UUID,
    uow: UoW,
    q: Annotated[str | None, Query(max_length=200)] = None,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> BudgetLineList:
    budget.get_version(uow.conn, version_id)
    items, nxt = budget.list_lines(
        uow.conn,
        version_id=version_id,
        department_id=department_id,
        q=q,
        after=decode_position(cursor),
        limit=limit,
    )
    return BudgetLineList(items=[line_out(i) for i in items], next_cursor=encode_position(nxt))


@router.get(
    "/budget-versions/{version_id}/diff",
    dependencies=[require_permission("budget:read")],
    summary="What changed from another version (default: the previous one of the fiscal year)",
)
def diff_version(
    version_id: uuid.UUID,
    uow: UoW,
    against: uuid.UUID | None = None,
) -> DiffOut:
    diff = budget.diff_versions(uow.conn, version_id, against)
    return DiffOut(
        base=version_out(diff.base) if diff.base else None,
        target=version_out(diff.target),
        entries=[
            DiffEntryOut(
                line_key=e.line_key,
                change=e.change,
                department_code=e.department_code,
                cost_centre=e.cost_centre,
                project_code=e.project_code,
                description=e.description,
                before=_money(e.before, e.currency) if e.before is not None else None,
                after=_money(e.after, e.currency) if e.after is not None else None,
            )
            for e in diff.entries
        ],
        added=sum(1 for e in diff.entries if e.change == "added"),
        removed=sum(1 for e in diff.entries if e.change == "removed"),
        changed=sum(1 for e in diff.entries if e.change == "changed"),
        unchanged=diff.unchanged,
    )
