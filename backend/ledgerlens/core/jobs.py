"""Postgres job queue (ADR 0004).

Workers claim with `SELECT ... FOR UPDATE SKIP LOCKED`. Every job has a unique idempotency key, so
enqueueing the same work twice returns the existing job. Failures retry with exponential backoff
and full jitter; after `max_attempts` the job moves to `dead` with a dead-letter reason. A running
job whose lease expired (worker crashed) is claimable again.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id
from ledgerlens.core.time import Clock, system_clock

JobStatus = Literal["queued", "running", "succeeded", "dead", "cancelled"]
TERMINAL_STATUSES: frozenset[str] = frozenset({"succeeded", "dead", "cancelled"})

BACKOFF_BASE_SECONDS = 2.0
BACKOFF_CAP_SECONDS = 900.0


class PermanentJobError(Exception):
    """Raised by a job handler for failures that retrying cannot fix (goes to dead-letter)."""


class RetryLater(Exception):
    """Raised by a job handler that must wait before retrying, for example a source that
    answered 429 with Retry-After. The job is requeued no earlier than `seconds` from now."""

    def __init__(self, seconds: float, reason: str) -> None:
        super().__init__(reason)
        self.seconds = max(0.0, float(seconds))
        self.reason = reason


@dataclass(frozen=True)
class Job:
    id: uuid.UUID
    job_type: str
    payload: dict[str, Any]
    status: str
    priority: int
    attempts: int
    max_attempts: int
    next_run_at: datetime
    idempotency_key: str
    progress: dict[str, Any]
    result: dict[str, Any] | None
    last_error: str | None
    dead_letter_reason: str | None
    requested_by: uuid.UUID | None
    department_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    row_version: int

    @classmethod
    def from_row(cls, row: RowMapping) -> Job:
        return cls(
            id=row["id"],
            job_type=row["job_type"],
            payload=row["payload"] or {},
            status=row["status"],
            priority=row["priority"],
            attempts=row["attempts"],
            max_attempts=row["max_attempts"],
            next_run_at=row["next_run_at"],
            idempotency_key=row["idempotency_key"],
            progress=row["progress"] or {},
            result=row["result"],
            last_error=row["last_error"],
            dead_letter_reason=row["dead_letter_reason"],
            requested_by=row["requested_by"],
            department_id=row["department_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            row_version=row["row_version"],
        )

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES


def backoff_seconds(
    attempt: int,
    *,
    base: float = BACKOFF_BASE_SECONDS,
    cap: float = BACKOFF_CAP_SECONDS,
    rng: random.Random | None = None,
) -> float:
    """Exponential backoff with full jitter: uniform(0, min(cap, base * 2**(attempt-1)))."""
    if attempt < 1:
        raise ValueError("attempt starts at 1")
    ceiling = min(cap, base * (2 ** (attempt - 1)))
    return (rng or _rng).uniform(0, ceiling)


_rng = random.Random()  # noqa: S311 - jitter, not security


def enqueue(
    conn: Connection,
    job_type: str,
    *,
    payload: dict[str, Any],
    idempotency_key: str,
    priority: int = 0,
    max_attempts: int = 5,
    run_at: datetime | None = None,
    requested_by: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    clock: Clock = system_clock,
) -> uuid.UUID:
    """Insert a job, or return the id of the existing job with the same idempotency key."""
    now = clock.now()
    job_id = conn.execute(
        text(
            "INSERT INTO jobs (id, job_type, payload, status, priority, attempts, max_attempts,"
            " next_run_at, idempotency_key, progress, requested_by, department_id, created_at,"
            " updated_at, created_by, updated_by)"
            " VALUES (:id, :job_type, CAST(:payload AS jsonb), 'queued', :priority, 0,"
            " :max_attempts, :run_at, :key, '{}'::jsonb, :requested_by, :department_id, :now,"
            " :now, :requested_by, :requested_by)"
            " ON CONFLICT (idempotency_key) DO NOTHING RETURNING id"
        ),
        {
            "id": new_id(),
            "job_type": job_type,
            "payload": dumps(payload),
            "priority": priority,
            "max_attempts": max_attempts,
            "run_at": run_at or now,
            "key": idempotency_key,
            "requested_by": requested_by,
            "department_id": department_id,
            "now": now,
        },
    ).scalar_one_or_none()
    if job_id is None:
        job_id = conn.execute(
            text("SELECT id FROM jobs WHERE idempotency_key = :key"), {"key": idempotency_key}
        ).scalar_one()
    return uuid.UUID(str(job_id))


def claim(
    conn: Connection,
    worker_id: str,
    *,
    lease_seconds: int = 300,
    job_types: list[str] | None = None,
    clock: Clock = system_clock,
) -> Job | None:
    """Claim the next runnable job (queued and due, or running with an expired lease)."""
    now = clock.now()
    row = (
        conn.execute(
            text(
                "WITH next AS ("
                "  SELECT id FROM jobs"
                "  WHERE ((status = 'queued' AND next_run_at <= :now)"
                "     OR (status = 'running' AND lease_expires_at < :now))"
                "  AND (cardinality(CAST(:types AS text[])) = 0 OR job_type = ANY(:types))"
                "  ORDER BY priority DESC, next_run_at, id"
                "  LIMIT 1 FOR UPDATE SKIP LOCKED"
                ")"
                " UPDATE jobs j SET status = 'running', attempts = j.attempts + 1,"
                "  locked_by = :worker, locked_at = :now, lease_expires_at = :lease,"
                "  started_at = coalesce(j.started_at, :now), updated_at = :now,"
                "  row_version = j.row_version + 1"
                " FROM next WHERE j.id = next.id RETURNING j.*"
            ),
            {
                "now": now,
                "worker": worker_id,
                "lease": now + timedelta(seconds=lease_seconds),
                "types": job_types or [],
            },
        )
        .mappings()
        .first()
    )
    return Job.from_row(row) if row else None


def complete(
    conn: Connection, job_id: uuid.UUID, result: dict[str, Any], *, clock: Clock = system_clock
) -> None:
    now = clock.now()
    conn.execute(
        text(
            "UPDATE jobs SET status = 'succeeded', result = CAST(:result AS jsonb),"
            " finished_at = :now, updated_at = :now, locked_by = NULL, lease_expires_at = NULL,"
            " last_error = NULL, row_version = row_version + 1 WHERE id = :id"
        ),
        {"id": job_id, "result": dumps(result), "now": now},
    )


def fail(
    conn: Connection,
    job: Job,
    error: str,
    *,
    retryable: bool = True,
    clock: Clock = system_clock,
    rng: random.Random | None = None,
    min_delay_seconds: float = 0.0,
) -> str:
    """Record a failure. Returns the new status: `queued` (will retry) or `dead`.

    `min_delay_seconds` (for example a Retry-After) is a floor under the jittered backoff."""
    now = clock.now()
    error = error[:4000]
    if retryable and job.attempts < job.max_attempts:
        delay = max(min_delay_seconds, backoff_seconds(job.attempts, rng=rng))
        conn.execute(
            text(
                "UPDATE jobs SET status = 'queued', next_run_at = :next, last_error = :error,"
                " locked_by = NULL, lease_expires_at = NULL, updated_at = :now,"
                " row_version = row_version + 1 WHERE id = :id"
            ),
            {"id": job.id, "next": now + timedelta(seconds=delay), "error": error, "now": now},
        )
        return "queued"
    reason = "max_attempts_exhausted" if retryable else "non_retryable_error"
    conn.execute(
        text(
            "UPDATE jobs SET status = 'dead', dead_letter_reason = :reason, last_error = :error,"
            " finished_at = :now, locked_by = NULL, lease_expires_at = NULL, updated_at = :now,"
            " row_version = row_version + 1 WHERE id = :id"
        ),
        {"id": job.id, "reason": f"{reason}: {error}"[:4000], "error": error, "now": now},
    )
    return "dead"


def update_progress(
    conn: Connection,
    job_id: uuid.UUID,
    *,
    current: int,
    total: int,
    message: str = "",
    clock: Clock = system_clock,
) -> None:
    conn.execute(
        text(
            "UPDATE jobs SET progress = CAST(:progress AS jsonb), updated_at = :now,"
            " row_version = row_version + 1 WHERE id = :id"
        ),
        {
            "id": job_id,
            "progress": dumps({"current": current, "total": total, "message": message}),
            "now": clock.now(),
        },
    )


def get(conn: Connection, job_id: uuid.UUID) -> Job | None:
    row = conn.execute(text("SELECT * FROM jobs WHERE id = :id"), {"id": job_id}).mappings().first()
    return Job.from_row(row) if row else None


def requeue_dead(
    conn: Connection, job_id: uuid.UUID, *, actor: uuid.UUID | None, clock: Clock = system_clock
) -> Job | None:
    """Give a dead-lettered job a fresh set of attempts. Returns None if it is not dead."""
    now = clock.now()
    row = (
        conn.execute(
            text(
                "UPDATE jobs SET status = 'queued', attempts = 0, next_run_at = :now,"
                " dead_letter_reason = NULL, finished_at = NULL, updated_at = :now,"
                " updated_by = :actor, row_version = row_version + 1"
                " WHERE id = :id AND status = 'dead' RETURNING *"
            ),
            {"id": job_id, "now": now, "actor": actor},
        )
        .mappings()
        .first()
    )
    return Job.from_row(row) if row else None


def queue_depth(conn: Connection) -> dict[str, int]:
    rows = conn.execute(text("SELECT status, count(*) AS n FROM jobs GROUP BY status")).all()
    return {str(r[0]): int(r[1]) for r in rows}
