"""Job handlers, event subscriptions and schedules known to the worker.

Feature modules add their handlers here (through their service packages) as they are built.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import text

from ledgerlens.core.config import Settings, get_settings
from ledgerlens.core.events import Subscriptions
from ledgerlens.modules.admin import service as admin
from ledgerlens.modules.alerts import service as alerts
from ledgerlens.modules.connectors import service as connectors
from ledgerlens.modules.contracts.service import SUMMARIZE_JOB_TYPE
from ledgerlens.modules.documents.service import PROCESS_JOB_TYPE
from ledgerlens.modules.search.service import REINDEX_JOB_TYPE
from ledgerlens.worker.admin_jobs import (
    build_retention_handler,
    build_sync_due_handler,
    build_sync_handler,
)
from ledgerlens.worker.consumer import Handler, JobContext
from ledgerlens.worker.document_pipeline import (
    INDEX_JOB_TYPE,
    build_document_handler,
    build_index_handler,
)
from ledgerlens.worker.finance_jobs import (
    build_alerts_daily_handler,
    build_alerts_deliver_handler,
)
from ledgerlens.worker.scheduler import ScheduleSpec
from ledgerlens.worker.search_jobs import build_reindex_handler, build_summarize_handler


@dataclass
class Registry:
    handlers: dict[str, Handler] = field(default_factory=dict)
    subscriptions: Subscriptions = field(default_factory=Subscriptions)
    schedules: list[ScheduleSpec] = field(default_factory=list)


def cleanup_idempotency_keys(ctx: JobContext) -> dict[str, Any]:
    with ctx.db.system_transaction() as conn:
        deleted = conn.execute(
            text("DELETE FROM idempotency_keys WHERE expires_at < :now"), {"now": ctx.clock.now()}
        ).rowcount
    return {"deleted": deleted}


def build_registry(settings: Settings | None = None) -> Registry:
    settings = settings or get_settings()
    registry = Registry()
    registry.handlers["system.idempotency_cleanup"] = cleanup_idempotency_keys
    registry.handlers[PROCESS_JOB_TYPE] = build_document_handler(settings)
    registry.handlers[alerts.DAILY_JOB_TYPE] = build_alerts_daily_handler(settings)
    registry.handlers[alerts.DELIVER_JOB_TYPE] = build_alerts_deliver_handler(settings)
    registry.handlers[INDEX_JOB_TYPE] = build_index_handler(settings)
    registry.handlers[REINDEX_JOB_TYPE] = build_reindex_handler(settings)
    registry.handlers[SUMMARIZE_JOB_TYPE] = build_summarize_handler(settings)
    registry.handlers[connectors.SYNC_JOB_TYPE] = build_sync_handler(settings)
    registry.handlers[connectors.DUE_JOB_TYPE] = build_sync_due_handler()
    registry.handlers[admin.RETENTION_JOB_TYPE] = build_retention_handler()
    # Connectors keep their own interval; this tick only queues the ones that are due.
    registry.schedules.append(
        ScheduleSpec(
            name="connectors-sync-due",
            job_type=connectors.DUE_JOB_TYPE,
            interval=timedelta(minutes=5),
            catch_up=False,
        )
    )
    registry.schedules.append(
        ScheduleSpec(
            name="retention-daily",
            job_type=admin.RETENTION_JOB_TYPE,
            interval=timedelta(days=1),
            catch_up=False,
        )
    )
    registry.schedules.append(
        ScheduleSpec(
            name="idempotency-cleanup",
            job_type="system.idempotency_cleanup",
            interval=timedelta(hours=1),
            catch_up=False,
        )
    )
    # Daily at midnight UTC; missed days (worker down) are run one by one, up to a month.
    registry.schedules.append(
        ScheduleSpec(
            name="alerts-daily",
            job_type=alerts.DAILY_JOB_TYPE,
            interval=timedelta(days=1),
            catch_up=True,
            max_catch_up=31,
        )
    )
    return registry
