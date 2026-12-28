"""Connectors service: configured sources, manual and scheduled syncs, and the sync itself.

A sync run lists changes page by page from the stored cursor, handles every item in its own
transaction (files go through the normal document intake with source `connector`; PPM records
update `external_projects`) and stores the cursor after each page, so a run that stops halfway
continues where it stopped. Items are keyed by (external id, version): a re-sync or a full
resync never imports the same version twice.

Source errors (see the domain module): an expired access token is refreshed once per call; a
429 stores the cursor, marks the connector throttled and asks the job queue to retry after the
Retry-After; an expired delta token clears the cursor and lists everything again; a source that
is down marks the connector degraded (error after repeated failures) and the job retries with
backoff until it is dead-lettered.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, TypeVar

from sqlalchemy import Connection, RowMapping

from ledgerlens.core import jobs
from ledgerlens.core.audit import write_audit
from ledgerlens.core.authz import register_permission
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.errors import AppError, BadRequest, NotFound
from ledgerlens.core.jobs import PermanentJobError, RetryLater
from ledgerlens.core.logging import get_logger
from ledgerlens.core.storage import ObjectStore
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import UnitOfWork, check_if_match, make_etag
from ledgerlens.modules.connectors import repository as repo
from ledgerlens.modules.connectors.domain import (
    ChangeBatch,
    ChangeItem,
    Connector,
    ConnectorError,
    ConnectorMisconfigured,
    DeltaTokenExpired,
    FetchedFile,
    SyncStats,
    Throttled,
    TokenExpired,
    file_allowed,
    status_after_failure,
)
from ledgerlens.modules.connectors.service.sources import SourceFactory, build_source
from ledgerlens.modules.documents import service as documents_service

log = get_logger("connectors.service")

register_permission(
    "connectors:manage", "See connectors, their sync status and items; start a sync", ["Admin"]
)

SYNC_JOB_TYPE = "connectors.sync"
DUE_JOB_TYPE = "connectors.sync_due"

T = TypeVar("T")


@dataclass(frozen=True)
class DefaultConnector:
    name: str
    kind: str
    description: str
    department_code: str | None
    config: dict[str, Any]
    interval_minutes: int


DEFAULT_CONNECTORS = (
    DefaultConnector(
        "IT contracts drop folder",
        "drop_folder",
        "PDFs placed in .local/drop-folder/it-contracts are imported into IT.",
        "IT",
        {"folder": "it-contracts"},
        15,
    ),
    DefaultConnector(
        "SharePoint: IT Contracts library",
        "sharepoint",
        "Graph delta sync of the IT Contracts document library (fixture mock).",
        "IT",
        {"fixture": "sharepoint.json"},
        60,
    ),
    DefaultConnector(
        "Mailbox: invoices@northwind.example",
        "mailbox",
        "PDF attachments sent to the accounts payable mailbox (fixture mock).",
        "IT",
        {"fixture": "mailbox.json"},
        30,
    ),
    DefaultConnector(
        "ManageEngine ServiceDesk Plus",
        "manageengine",
        "Contract documents attached to ServiceDesk Plus contracts, read-only (fixture mock).",
        "IT",
        {"fixture": "manageengine.json"},
        240,
    ),
    DefaultConnector(
        "PPM projects",
        "ppm",
        "Project codes and names from the PPM system, read-only (fixture mock).",
        None,
        {"fixture": "ppm.json"},
        240,
    ),
)


def ensure_default_connectors(conn: Connection, clock: Clock = system_clock) -> int:
    """Create the default connectors that do not exist yet (seed and e2e). Returns the count."""
    created = 0
    now = clock.now()
    for spec in DEFAULT_CONNECTORS:
        if repo.connector_id_by_name(conn, spec.name) is not None:
            continue
        department_id = None
        if spec.department_code:
            department_id = documents_service.department_id_for_code(conn, spec.department_code)
        connector_id = repo.insert_connector(
            conn,
            {
                "name": spec.name,
                "kind": spec.kind,
                "description": spec.description,
                "department_id": department_id,
                "config": spec.config,
                "sync_interval_minutes": spec.interval_minutes,
            },
            now,
        )
        # The first scheduled sync waits one interval, so a fresh install does not import from
        # every source at once; "Sync now" starts one immediately.
        repo.update_connector(
            conn,
            connector_id,
            {"next_sync_at": now + timedelta(minutes=spec.interval_minutes)},
            now=now,
        )
        write_audit(
            conn,
            actor_user_id=None,
            action="connector.created",
            entity_type="connector",
            entity_id=connector_id,
            after={"name": spec.name, "kind": spec.kind},
        )
        created += 1
    return created


# --------------------------------------------------------------------------- reads and settings


def etag(row: RowMapping) -> str:
    return make_etag(row["id"], row["row_version"])


def list_connectors(conn: Connection) -> list[RowMapping]:
    return repo.list_connectors(conn)


def get_connector(conn: Connection, connector_id: uuid.UUID) -> RowMapping:
    row = repo.get_connector(conn, connector_id)
    if row is None:
        raise NotFound(code="connector.not_found")
    return row


def list_runs(conn: Connection, connector_id: uuid.UUID, limit: int = 20) -> list[RowMapping]:
    get_connector(conn, connector_id)
    return repo.list_runs(conn, connector_id, limit)


def list_items(
    conn: Connection,
    connector_id: uuid.UUID,
    *,
    limit: int,
    position: tuple[str, uuid.UUID] | None,
    status: str | None,
) -> list[RowMapping]:
    get_connector(conn, connector_id)
    return repo.list_items(conn, connector_id, limit=limit, position=position, status=status)


def list_projects(
    conn: Connection, *, department_codes: list[str] | None, status: str | None
) -> list[RowMapping]:
    return repo.list_projects(conn, department_codes=department_codes, status=status)


def update_settings(
    uow: UnitOfWork,
    connector_id: uuid.UUID,
    *,
    if_match: str | None,
    enabled: bool | None,
    sync_interval_minutes: int | None,
    clock: Clock = system_clock,
) -> RowMapping:
    row = repo.get_connector(uow.conn, connector_id, lock=True)
    if row is None:
        raise NotFound(code="connector.not_found")
    check_if_match(if_match, etag(row))
    values: dict[str, Any] = {}
    if enabled is not None and enabled != row["enabled"]:
        values["enabled"] = enabled
        if not enabled:
            values["status"] = "idle"
    if sync_interval_minutes is not None and sync_interval_minutes != row["sync_interval_minutes"]:
        values["sync_interval_minutes"] = sync_interval_minutes
    if values:
        repo.update_connector(uow.conn, connector_id, values, now=clock.now(), actor=uow.actor_id)
        uow.audit(
            "connector.updated",
            "connector",
            connector_id,
            before={k: row[k] for k in values if k in row},
            after=values,
        )
    return get_connector(uow.conn, connector_id)


def request_sync(
    uow: UnitOfWork, connector_id: uuid.UUID, *, clock: Clock = system_clock
) -> uuid.UUID:
    """Queue a manual sync. A sync already queued or running for the connector is returned."""
    row = get_connector(uow.conn, connector_id)
    if not row["enabled"]:
        raise AppError(
            "Enable the connector before syncing it.",
            status=409,
            code="connector.disabled",
            title="The connector is disabled",
        )
    existing = repo.active_sync_job(uow.conn, SYNC_JOB_TYPE, connector_id)
    if existing is not None:
        return existing
    now = clock.now()
    job_id = jobs.enqueue(
        uow.conn,
        SYNC_JOB_TYPE,
        payload={"connectorId": str(connector_id), "trigger": "manual"},
        idempotency_key=f"{SYNC_JOB_TYPE}:{connector_id}:manual:{now.isoformat()}",
        requested_by=uow.actor_id,
        max_attempts=6,
        priority=5,
        clock=clock,
    )
    uow.audit("connector.sync_requested", "connector", connector_id, after={"jobId": str(job_id)})
    return job_id


def enqueue_due(db: Database, *, clock: Clock = system_clock) -> list[uuid.UUID]:
    """Queue a sync for every enabled connector whose next sync time has come (scheduler)."""
    now = clock.now()
    queued: list[uuid.UUID] = []
    with db.transaction(DbContext.system()) as conn:
        for row in repo.due_connectors(conn, now):
            if repo.active_sync_job(conn, SYNC_JOB_TYPE, row["id"]) is not None:
                continue
            due = row["next_sync_at"] or now
            queued.append(
                jobs.enqueue(
                    conn,
                    SYNC_JOB_TYPE,
                    payload={"connectorId": str(row["id"]), "trigger": "schedule"},
                    idempotency_key=f"{SYNC_JOB_TYPE}:{row['id']}:{due.isoformat()}",
                    max_attempts=6,
                    clock=clock,
                )
            )
    return queued


# --------------------------------------------------------------------------- the sync


@dataclass(frozen=True)
class SyncResult:
    connector_id: uuid.UUID
    run_id: uuid.UUID
    mode: str
    status: str
    stats: dict[str, int]
    cursor: str | None


class _Sync:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        store: ObjectStore,
        connector: RowMapping,
        source: Connector,
        clock: Clock,
        progress: Callable[[int, str], None] | None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.store = store
        self.connector = connector
        self.connector_id: uuid.UUID = connector["id"]
        self.source = source
        self.clock = clock
        self.progress = progress
        self.stats = SyncStats()
        self._refreshes_saved = 0
        self.cursor: str | None = connector["cursor"]
        self.mode = "delta" if self.cursor else "full"

    def call(self, fn: Callable[[], T]) -> T:
        """Run a source call; on an expired access token refresh once and repeat it."""
        try:
            return fn()
        except TokenExpired:
            self.source.refresh_token()
            self.stats.token_refreshes += 1
            return fn()

    def save_cursor(self, cursor: str | None, *, full_resync: bool = False) -> None:
        new_refreshes = self.stats.token_refreshes - self._refreshes_saved
        with self.db.transaction(DbContext.system()) as conn:
            repo.save_cursor(
                conn,
                self.connector_id,
                cursor,
                now=self.clock.now(),
                full_resync=full_resync,
                token_refreshes=new_refreshes,
            )
        self._refreshes_saved += new_refreshes

    def run(self, cursor: str | None) -> tuple[str, str | None]:
        self.cursor = cursor
        self.mode = "delta" if cursor else "full"
        max_pages = self.settings.connector_max_pages_per_run
        while self.stats.pages < max_pages:
            try:
                batch: ChangeBatch = self.call(lambda: self.source.list_changes(self.cursor))
            except DeltaTokenExpired:
                if self.cursor is None:
                    raise
                log.info("connector_delta_expired_full_resync", connector_id=str(self.connector_id))
                self.stats.full_resyncs += 1
                self.cursor, self.mode = None, "full"
                self.save_cursor(None, full_resync=True)
                continue
            self.stats.pages += 1
            for item in batch.items:
                self.handle(item)
            self.cursor = batch.cursor
            self.save_cursor(self.cursor)
            if self.progress:
                self.progress(self.stats.seen, f"Page {self.stats.pages}: {self.stats.seen} items")
            if not batch.has_more:
                break
        return self.mode, self.cursor

    def handle(self, item: ChangeItem) -> None:
        self.stats.seen += 1
        now = self.clock.now()
        with self.db.transaction(DbContext.system()) as conn:
            known = repo.find_item(conn, self.connector_id, item.external_id, item.version)
            if known is not None and known["status"] != "failed":
                self.stats.unchanged += 1
                return
        status, document_id, detail = self._process(item)
        with self.db.transaction(DbContext.system()) as conn:
            repo.upsert_item(
                conn,
                self.connector_id,
                external_id=item.external_id,
                version=item.version,
                name=item.name,
                item_kind=item.item_kind,
                status=status,
                document_id=document_id,
                detail=detail,
                now=now,
            )

    def _process(self, item: ChangeItem) -> tuple[str, uuid.UUID | None, str | None]:
        if item.deleted:
            # Deleting at the source never deletes here; retention rules decide what is archived.
            self.stats.deleted += 1
            return "deleted", None, "Deleted at the source; the document is kept."
        if item.item_kind == "record":
            return self._record(item)
        if item.data.get("inline") or not file_allowed(item.name):
            self.stats.skipped += 1
            return "skipped", None, "Not a document type LedgerLens imports."
        department_id = self.connector["department_id"]
        if department_id is None:
            raise ConnectorMisconfigured("the connector has no target department")
        try:
            fetched: FetchedFile = self.call(lambda: self.source.fetch(item))
        except ConnectorMisconfigured as exc:
            # One broken item (missing file, bad reference) does not stop the run; it is kept as
            # failed and tried again on the next sync.
            self.stats.failed += 1
            return "failed", None, str(exc)
        try:
            with self.db.transaction(DbContext.system()) as conn:
                result = documents_service.upload_document(
                    conn,
                    store=self.store,
                    settings=self.settings,
                    principal=None,
                    department_id=department_id,
                    filename=fetched.filename,
                    data=fetched.content,
                    source="connector",
                    clock=self.clock,
                )
                write_audit(
                    conn,
                    actor_user_id=None,
                    action="connector.item_imported",
                    entity_type="document",
                    entity_id=result.document.id,
                    department_id=department_id,
                    after={
                        "connectorId": str(self.connector_id),
                        "externalId": item.external_id,
                        "version": item.version,
                        "filename": fetched.filename,
                    },
                )
        except documents_service.DuplicateDocument as exc:
            self.stats.duplicates += 1
            existing = exc.extra.get("existingDocumentId")
            return (
                "duplicate",
                uuid.UUID(str(existing)) if existing else None,
                "Already in the library.",
            )
        except AppError as exc:
            # Rejected by the intake checks (type, size, encryption): retrying cannot help.
            self.stats.skipped += 1
            return "skipped", None, f"{exc.code}: {exc.detail}"
        self.stats.imported += 1
        return "imported", result.document.id, None

    def _record(self, item: ChangeItem) -> tuple[str, uuid.UUID | None, str | None]:
        if self.connector["kind"] != "ppm":
            self.stats.skipped += 1
            return "skipped", None, "Records are only synced from the PPM connector."
        with self.db.transaction(DbContext.system()) as conn:
            changed = repo.upsert_project(
                conn, self.connector_id, dict(item.data), version=item.version, now=self.clock.now()
            )
            if changed:
                write_audit(
                    conn,
                    actor_user_id=None,
                    action="connector.project_synced",
                    entity_type="external_project",
                    entity_id=str(item.data.get("code")),
                    after={k: item.data.get(k) for k in ("code", "name", "department", "status")},
                )
        self.stats.records += 1
        return "synced", None, None


def sync(
    db: Database,
    settings: Settings,
    store: ObjectStore,
    connector_id: uuid.UUID,
    *,
    trigger: str = "manual",
    job_id: uuid.UUID | None = None,
    source_factory: SourceFactory = build_source,
    clock: Clock = system_clock,
    progress: Callable[[int, str], None] | None = None,
) -> SyncResult:
    """Run one sync of a connector (called by the `connectors.sync` job)."""
    started = clock.now()
    with db.transaction(DbContext.system()) as conn:
        connector = repo.get_connector(conn, connector_id, lock=True)
        if connector is None:
            raise PermanentJobError(f"connector {connector_id} not found")
        if not connector["enabled"]:
            return SyncResult(connector_id, uuid.UUID(int=0), "delta", "disabled", {}, None)
        cursor = connector["cursor"]
        run_id = repo.insert_run(
            conn,
            connector_id,
            job_id=job_id,
            trigger=trigger,
            mode="delta" if cursor else "full",
            now=started,
        )
        repo.update_connector(
            conn, connector_id, {"status": "syncing", "last_sync_started_at": started}, now=started
        )
    try:
        source = source_factory(connector["kind"], connector["config"] or {}, settings)
        runner = _Sync(db, settings, store, connector, source, clock, progress)
    except ConnectorError as exc:
        _record_failure(db, connector, run_id, "full", SyncStats(), exc, clock)
        raise PermanentJobError(f"{exc.code}: {exc}") from exc
    try:
        mode, cursor = runner.run(cursor)
    except Throttled as exc:
        requested = exc.retry_after_seconds
        if requested is None:
            requested = float(settings.connector_default_retry_after_seconds)
        wait = max(requested, 1.0)
        runner.save_cursor(runner.cursor)
        _record_throttle(db, connector, run_id, runner.mode, runner.stats, wait, clock)
        raise RetryLater(wait, f"{exc.code}: retry after {wait:.0f}s") from exc
    except ConnectorError as exc:
        runner.save_cursor(runner.cursor)
        _record_failure(db, connector, run_id, runner.mode, runner.stats, exc, clock)
        if not exc.retryable:
            raise PermanentJobError(f"{exc.code}: {exc}") from exc
        raise
    finished = clock.now()
    stats = runner.stats.as_dict()
    with db.transaction(DbContext.system()) as conn:
        repo.finish_run(conn, run_id, status="succeeded", mode=mode, stats=stats, now=finished)
        repo.update_connector(
            conn,
            connector_id,
            {
                "status": "ok",
                "last_sync_finished_at": finished,
                "last_success_at": finished,
                "next_sync_at": finished + timedelta(minutes=connector["sync_interval_minutes"]),
                "last_error_code": None,
                "last_error": None,
                "consecutive_failures": 0,
            },
            now=finished,
        )
        write_audit(
            conn,
            actor_user_id=None,
            action="connector.synced",
            entity_type="connector",
            entity_id=connector_id,
            after={"mode": mode, "trigger": trigger, **stats},
        )
    log.info("connector_synced", connector_id=str(connector_id), mode=mode, **stats)
    return SyncResult(connector_id, run_id, mode, "succeeded", stats, cursor)


def _record_throttle(
    db: Database,
    connector: RowMapping,
    run_id: uuid.UUID,
    mode: str,
    stats: SyncStats,
    wait: float,
    clock: Clock,
) -> None:
    now = clock.now()
    with db.transaction(DbContext.system()) as conn:
        repo.finish_run(
            conn,
            run_id,
            status="throttled",
            mode=mode,
            stats=stats.as_dict() | {"retryAfterSeconds": int(wait)},
            now=now,
            error_code="connector.throttled",
            error=f"The source asked to wait {wait:.0f} seconds (429 Retry-After).",
        )
        repo.update_connector(
            conn,
            connector["id"],
            {
                "status": "throttled",
                "last_sync_finished_at": now,
                "next_sync_at": now + timedelta(seconds=wait),
                "last_error_code": "connector.throttled",
                "last_error": f"Throttled by the source; retrying after {wait:.0f} seconds.",
            },
            now=now,
        )


def _record_failure(
    db: Database,
    connector: RowMapping,
    run_id: uuid.UUID,
    mode: str,
    stats: SyncStats,
    exc: ConnectorError,
    clock: Clock,
) -> None:
    now = clock.now()
    with db.transaction(DbContext.system()) as conn:
        current = repo.get_connector(conn, connector["id"], lock=True)
        failures = (current["consecutive_failures"] if current else 0) + 1
        repo.finish_run(
            conn,
            run_id,
            status="failed",
            mode=mode,
            stats=stats.as_dict(),
            now=now,
            error_code=exc.code,
            error=str(exc),
        )
        repo.update_connector(
            conn,
            connector["id"],
            {
                "status": "error" if not exc.retryable else status_after_failure(failures),
                "last_sync_finished_at": now,
                "last_error_code": exc.code,
                "last_error": str(exc)[:1000],
                "consecutive_failures": failures,
                "next_sync_at": now + timedelta(minutes=connector["sync_interval_minutes"]),
            },
            now=now,
        )
        write_audit(
            conn,
            actor_user_id=None,
            action="connector.sync_failed",
            entity_type="connector",
            entity_id=connector["id"],
            after={"code": exc.code, "consecutiveFailures": failures},
        )
    log.warning("connector_sync_failed", connector_id=str(connector["id"]), code=exc.code)


def parse_status_filter(status: str | None) -> str | None:
    allowed = {"imported", "duplicate", "skipped", "failed", "deleted", "synced"}
    if status is not None and status not in allowed:
        raise BadRequest("unknown item status", code="connector.invalid_filter")
    return status


__all__ = [
    "DEFAULT_CONNECTORS",
    "DUE_JOB_TYPE",
    "SYNC_JOB_TYPE",
    "SyncResult",
    "enqueue_due",
    "ensure_default_connectors",
    "etag",
    "get_connector",
    "list_connectors",
    "list_items",
    "list_projects",
    "list_runs",
    "parse_status_filter",
    "request_sync",
    "sync",
    "update_settings",
]
