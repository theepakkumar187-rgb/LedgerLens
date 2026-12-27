"""Transactional outbox for domain events.

`publish` writes the event in the caller's transaction. The worker's relay (`relay_outbox`) turns
unpublished events into jobs for every subscribed job type and marks them published, using
SKIP LOCKED so several workers can relay at once.

Event names are versioned: `<module>.<event>.v<N>`, for example `documents.uploaded.v1`.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from typing import Any

from sqlalchemy import Connection, text

from ledgerlens.core import jobs
from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id
from ledgerlens.core.time import Clock, system_clock

EVENT_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+\.v[1-9][0-9]*$")


def validate_event_name(name: str) -> tuple[str, int]:
    if not EVENT_NAME.match(name):
        raise ValueError(f"event name must look like 'module.event.v1': {name!r}")
    version = int(name.rsplit(".v", 1)[1])
    return name, version


def publish(
    conn: Connection,
    event_name: str,
    *,
    aggregate_type: str,
    aggregate_id: str | uuid.UUID,
    payload: dict[str, Any],
    actor_user_id: uuid.UUID | None = None,
    request_id: str | None = None,
    clock: Clock = system_clock,
) -> uuid.UUID:
    _, version = validate_event_name(event_name)
    event_id = new_id()
    conn.execute(
        text(
            "INSERT INTO outbox (id, event_name, event_version, aggregate_type, aggregate_id,"
            " payload, occurred_at, request_id, created_by, updated_by)"
            " VALUES (:id, :name, :version, :agg_type, :agg_id, CAST(:payload AS jsonb), :now,"
            " :request_id, :actor, :actor)"
        ),
        {
            "id": event_id,
            "name": event_name,
            "version": version,
            "agg_type": aggregate_type,
            "agg_id": str(aggregate_id),
            "payload": dumps(payload),
            "now": clock.now(),
            "request_id": request_id,
            "actor": actor_user_id,
        },
    )
    return event_id


class Subscriptions:
    """Maps event names to job types that react to them."""

    def __init__(self) -> None:
        self._subs: dict[str, list[str]] = defaultdict(list)

    def subscribe(self, event_name: str, job_type: str) -> None:
        validate_event_name(event_name)
        if job_type not in self._subs[event_name]:
            self._subs[event_name].append(job_type)

    def job_types(self, event_name: str) -> list[str]:
        return list(self._subs.get(event_name, []))


def relay_outbox(
    conn: Connection, subscriptions: Subscriptions, *, batch: int = 100, clock: Clock = system_clock
) -> int:
    """Move up to `batch` unpublished events into the job queue. Returns events relayed."""
    rows = conn.execute(
        text(
            "SELECT id, event_name, aggregate_type, aggregate_id, payload, request_id, created_by"
            " FROM outbox WHERE published_at IS NULL ORDER BY occurred_at, id"
            " LIMIT :batch FOR UPDATE SKIP LOCKED"
        ),
        {"batch": batch},
    ).mappings()
    count = 0
    now = clock.now()
    for row in list(rows):
        for job_type in subscriptions.job_types(row["event_name"]):
            jobs.enqueue(
                conn,
                job_type,
                payload={
                    "event_id": str(row["id"]),
                    "event_name": row["event_name"],
                    "aggregate_type": row["aggregate_type"],
                    "aggregate_id": row["aggregate_id"],
                    "data": row["payload"],
                },
                idempotency_key=f"event:{row['id']}:{job_type}",
                requested_by=row["created_by"],
                clock=clock,
            )
        conn.execute(
            text(
                "UPDATE outbox SET published_at = :now, updated_at = :now,"
                " row_version = row_version + 1 WHERE id = :id"
            ),
            {"now": now, "id": row["id"]},
        )
        count += 1
    return count
