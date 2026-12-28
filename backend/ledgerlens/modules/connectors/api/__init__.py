"""Connectors API (Admin): status, settings, manual sync, run history and items; PPM projects."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy import RowMapping

from ledgerlens.core.auth.principal import Principal
from ledgerlens.core.authz import require_permission
from ledgerlens.core.web import (
    MAX_PAGE_LIMIT,
    ApiModel,
    UoW,
    decode_position,
    encode_position,
)
from ledgerlens.modules.connectors import service as connectors

router = APIRouter(prefix="/api/v1", tags=["connectors"])

ConnectorKind = Literal["drop_folder", "sharepoint", "mailbox", "manageengine", "ppm"]
ConnectorStatus = Literal["idle", "syncing", "ok", "throttled", "degraded", "error"]
ItemStatus = Literal["imported", "duplicate", "skipped", "failed", "deleted", "synced"]


class ConnectorOut(ApiModel):
    id: uuid.UUID
    name: str
    kind: ConnectorKind
    description: str
    department_id: uuid.UUID | None
    department_name: str | None
    enabled: bool
    sync_interval_minutes: int
    status: ConnectorStatus
    last_sync_started_at: datetime | None
    last_sync_finished_at: datetime | None
    last_success_at: datetime | None
    next_sync_at: datetime | None
    last_error_code: str | None
    last_error: str | None
    consecutive_failures: int
    has_cursor: bool = Field(description="False until the first full sync has finished")
    full_resyncs: int
    token_refreshes: int
    last_full_resync_at: datetime | None
    imported_items: int
    seen_items: int
    etag: str


class ConnectorList(ApiModel):
    items: list[ConnectorOut]


class ConnectorPatch(ApiModel):
    enabled: bool | None = None
    sync_interval_minutes: int | None = Field(default=None, ge=5, le=10080)


class SyncAccepted(ApiModel):
    job_id: uuid.UUID


class ConnectorRunOut(ApiModel):
    id: uuid.UUID
    job_id: uuid.UUID | None
    trigger: Literal["schedule", "manual"]
    mode: Literal["delta", "full"]
    status: Literal["running", "succeeded", "failed", "throttled"]
    started_at: datetime
    finished_at: datetime | None
    stats: dict[str, int]
    error_code: str | None
    error: str | None


class ConnectorRunList(ApiModel):
    items: list[ConnectorRunOut]


class ConnectorItemOut(ApiModel):
    id: uuid.UUID
    external_id: str
    version: str
    name: str
    item_kind: Literal["file", "record"]
    status: ItemStatus
    document_id: uuid.UUID | None
    detail: str | None
    last_seen_at: datetime


class ConnectorItemPage(ApiModel):
    items: list[ConnectorItemOut]
    next_cursor: str | None


class ExternalProjectOut(ApiModel):
    id: uuid.UUID
    code: str
    name: str
    department_code: str | None
    status: str
    manager: str | None
    source_version: str
    last_synced_at: datetime


class ExternalProjectList(ApiModel):
    items: list[ExternalProjectOut]


def _out(row: RowMapping) -> ConnectorOut:
    return ConnectorOut(
        id=row["id"],
        name=row["name"],
        kind=row["kind"],
        description=row["description"],
        department_id=row["department_id"],
        department_name=row["department_name"],
        enabled=row["enabled"],
        sync_interval_minutes=row["sync_interval_minutes"],
        status=row["status"],
        last_sync_started_at=row["last_sync_started_at"],
        last_sync_finished_at=row["last_sync_finished_at"],
        last_success_at=row["last_success_at"],
        next_sync_at=row["next_sync_at"],
        last_error_code=row["last_error_code"],
        last_error=row["last_error"],
        consecutive_failures=row["consecutive_failures"],
        has_cursor=row["cursor"] is not None,
        full_resyncs=row["full_resyncs"],
        token_refreshes=row["token_refreshes"],
        last_full_resync_at=row["last_full_resync_at"],
        imported_items=row["imported_items"],
        seen_items=row["seen_items"],
        etag=connectors.etag(row),
    )


@router.get(
    "/connectors",
    dependencies=[require_permission("connectors:manage")],
    summary="Connectors with their sync status",
)
def list_connectors(uow: UoW) -> ConnectorList:
    return ConnectorList(items=[_out(r) for r in connectors.list_connectors(uow.conn)])


@router.get(
    "/connectors/{connector_id}",
    dependencies=[require_permission("connectors:manage")],
    summary="One connector",
)
def get_connector(connector_id: uuid.UUID, uow: UoW, response: Response) -> ConnectorOut:
    row = connectors.get_connector(uow.conn, connector_id)
    response.headers["ETag"] = connectors.etag(row)
    return _out(row)


@router.patch(
    "/connectors/{connector_id}",
    dependencies=[require_permission("connectors:manage")],
    summary="Enable or disable a connector, or change its sync interval (If-Match required)",
)
def update_connector(
    connector_id: uuid.UUID,
    body: ConnectorPatch,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> ConnectorOut:
    row = connectors.update_settings(
        uow,
        connector_id,
        if_match=if_match,
        enabled=body.enabled,
        sync_interval_minutes=body.sync_interval_minutes,
    )
    response.headers["ETag"] = connectors.etag(row)
    return _out(row)


@router.post(
    "/connectors/{connector_id}/syncs",
    status_code=202,
    dependencies=[require_permission("connectors:manage")],
    summary="Start a sync now (returns the job; a sync already running is returned)",
)
def start_sync(connector_id: uuid.UUID, uow: UoW, response: Response) -> SyncAccepted:
    job_id = connectors.request_sync(uow, connector_id)
    response.headers["Location"] = f"/api/v1/jobs/{job_id}"
    return SyncAccepted(job_id=job_id)


@router.get(
    "/connectors/{connector_id}/runs",
    dependencies=[require_permission("connectors:manage")],
    summary="Recent sync runs with their counts and errors",
)
def list_runs(
    connector_id: uuid.UUID,
    uow: UoW,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ConnectorRunList:
    rows = connectors.list_runs(uow.conn, connector_id, limit)
    return ConnectorRunList(
        items=[
            ConnectorRunOut(
                id=r["id"],
                job_id=r["job_id"],
                trigger=r["trigger"],
                mode=r["mode"],
                status=r["status"],
                started_at=r["started_at"],
                finished_at=r["finished_at"],
                stats={k: int(v) for k, v in (r["stats"] or {}).items()},
                error_code=r["error_code"],
                error=r["error"],
            )
            for r in rows
        ]
    )


@router.get(
    "/connectors/{connector_id}/items",
    dependencies=[require_permission("connectors:manage")],
    summary="Items seen by a connector, newest first",
)
def list_items(
    connector_id: uuid.UUID,
    uow: UoW,
    status: ItemStatus | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> ConnectorItemPage:
    position = decode_position(cursor)
    rows = connectors.list_items(
        uow.conn, connector_id, limit=limit, position=position, status=status
    )
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit and page:
        last = page[-1]
        next_cursor = encode_position((last["updated_at"].isoformat(), last["id"]))
    return ConnectorItemPage(
        items=[
            ConnectorItemOut(
                id=r["id"],
                external_id=r["external_id"],
                version=r["version"],
                name=r["name"],
                item_kind=r["item_kind"],
                status=r["status"],
                document_id=r["document_id"],
                detail=r["detail"],
                last_seen_at=r["last_seen_at"],
            )
            for r in page
        ],
        next_cursor=next_cursor,
    )


@router.get(
    "/external-projects",
    summary="Projects and project codes synced from the PPM system",
)
def list_projects(
    uow: UoW,
    principal: Annotated[Principal, require_permission("budget:read")],
    status: Annotated[str | None, Query(max_length=40)] = None,
) -> ExternalProjectList:
    codes = None if principal.all_departments else [d.code for d in principal.departments]
    rows = connectors.list_projects(uow.conn, department_codes=codes, status=status)
    return ExternalProjectList(
        items=[
            ExternalProjectOut(
                id=r["id"],
                code=r["code"],
                name=r["name"],
                department_code=r["department_code"],
                status=r["status"],
                manager=r["manager"],
                source_version=r["source_version"],
                last_synced_at=r["last_synced_at"],
            )
            for r in rows
        ]
    )
