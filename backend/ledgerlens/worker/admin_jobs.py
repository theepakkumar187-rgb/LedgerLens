"""Worker handlers for connectors and retention.

- `connectors.sync_due` runs every few minutes from the scheduler and queues a
  `connectors.sync` job for each enabled connector whose next sync time has come.
- `connectors.sync` runs one sync. A throttled source raises RetryLater (the job waits for the
  Retry-After); a source that is down raises and the job retries with backoff, then
  dead-letters, where an Admin can retry it from Admin > Jobs.
- `admin.retention` archives documents past their retention rule (daily and on demand).
"""

from __future__ import annotations

import uuid
from typing import Any

from ledgerlens.core.config import Settings
from ledgerlens.core.storage import ObjectStore, build_object_store
from ledgerlens.modules.admin import service as admin
from ledgerlens.modules.connectors import service as connectors
from ledgerlens.modules.connectors.service.sources import SourceFactory, build_source
from ledgerlens.worker.consumer import Handler, JobContext


def build_sync_due_handler() -> Handler:
    def handle(ctx: JobContext) -> dict[str, Any]:
        queued = connectors.enqueue_due(ctx.db, clock=ctx.clock)
        return {"queued": len(queued)}

    return handle


def build_sync_handler(
    settings: Settings,
    *,
    store: ObjectStore | None = None,
    source_factory: SourceFactory = build_source,
) -> Handler:
    object_store = store or build_object_store(settings)

    def handle(ctx: JobContext) -> dict[str, Any]:
        payload = ctx.job.payload
        result = connectors.sync(
            ctx.db,
            settings,
            object_store,
            uuid.UUID(str(payload["connectorId"])),
            trigger=str(payload.get("trigger", "schedule")),
            job_id=ctx.job.id,
            source_factory=source_factory,
            clock=ctx.clock,
            progress=lambda n, message: ctx.progress(n, 0, message),
        )
        return {"runId": str(result.run_id), "mode": result.mode, **result.stats}

    return handle


def build_retention_handler() -> Handler:
    def handle(ctx: JobContext) -> dict[str, Any]:
        result = admin.run_retention(ctx.db, clock=ctx.clock, actor=ctx.job.requested_by)
        return {"rules": result.rules, "archived": result.archived, "byType": result.by_type}

    return handle
