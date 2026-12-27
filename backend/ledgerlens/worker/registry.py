"""Job handlers, event subscriptions and schedules known to the worker.

Feature modules add their handlers here (through their service packages) as they are built.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import text

from ledgerlens.core.events import Subscriptions
from ledgerlens.worker.consumer import Handler, JobContext
from ledgerlens.worker.scheduler import ScheduleSpec


@dataclass
class Registry:
    handlers: dict[str, Handler] = field(default_factory=dict)
    subscriptions: Subscriptions = field(default_factory=Subscriptions)
    schedules: list[ScheduleSpec] = field(default_factory=list)


def cleanup_idempotency_keys(ctx: JobContext) -> dict[str, Any]:
    with ctx.db.transaction() as conn:
        deleted = conn.execute(
            text("DELETE FROM idempotency_keys WHERE expires_at < :now"), {"now": ctx.clock.now()}
        ).rowcount
    return {"deleted": deleted}


def build_registry() -> Registry:
    registry = Registry()
    registry.handlers["system.idempotency_cleanup"] = cleanup_idempotency_keys
    registry.schedules.append(
        ScheduleSpec(
            name="idempotency-cleanup",
            job_type="system.idempotency_cleanup",
            interval=timedelta(hours=1),
            catch_up=False,
        )
    )
    return registry
