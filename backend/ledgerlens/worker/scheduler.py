"""Advisory-lock scheduler with missed-run catch-up (ADR 0004).

Each schedule has a fixed interval. A tick takes `pg_try_advisory_xact_lock` for the schedule, so
only one worker handles it, then enqueues one job per elapsed window since `last_window_end`.
Runs are unique per (schedule, window_start) and jobs use the key `schedule:<name>:<start>`, so a
window never runs twice even if two schedulers race.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from ledgerlens.core import jobs
from ledgerlens.core.db import Database, dumps
from ledgerlens.core.ids import new_id
from ledgerlens.core.logging import get_logger
from ledgerlens.core.time import Clock, system_clock

log = get_logger("worker.scheduler")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class ScheduleSpec:
    name: str
    job_type: str
    interval: timedelta
    payload: dict[str, Any] = field(default_factory=dict)
    catch_up: bool = True
    max_catch_up: int = 31


def align_down(moment: datetime, interval: timedelta) -> datetime:
    steps = (moment - EPOCH) // interval
    return EPOCH + steps * interval


def due_windows(
    last_end: datetime,
    interval: timedelta,
    now: datetime,
    *,
    catch_up: bool = True,
    max_catch_up: int = 31,
) -> list[tuple[datetime, datetime]]:
    """Windows [start, end) that ended at or before `now`, oldest first."""
    if interval <= timedelta(0):
        raise ValueError("interval must be positive")
    windows: list[tuple[datetime, datetime]] = []
    start = last_end
    while start + interval <= now:
        windows.append((start, start + interval))
        start += interval
    if not catch_up:
        return windows[-1:]
    return windows[-max_catch_up:] if max_catch_up > 0 else windows


class Scheduler:
    def __init__(
        self,
        db: Database,
        specs: list[ScheduleSpec],
        *,
        clock: Clock = system_clock,
        worker_id: str = "scheduler",
    ) -> None:
        self.db = db
        self.specs = {s.name: s for s in specs}
        self.clock = clock
        self.worker_id = worker_id

    def ensure(self) -> None:
        """Create or update schedule rows. New schedules start at the current aligned window."""
        now = self.clock.now()
        with self.db.system_transaction() as conn:
            for spec in self.specs.values():
                conn.execute(
                    text(
                        "INSERT INTO schedules (id, name, job_type, interval_seconds, payload,"
                        " catch_up, max_catch_up, last_window_end, created_at, updated_at)"
                        " VALUES (:id, :name, :job_type, :interval, CAST(:payload AS jsonb),"
                        " :catch_up, :max_catch_up, :start, :now, :now)"
                        " ON CONFLICT (name) DO UPDATE SET job_type = EXCLUDED.job_type,"
                        "  interval_seconds = EXCLUDED.interval_seconds,"
                        "  payload = EXCLUDED.payload,"
                        "  catch_up = EXCLUDED.catch_up, max_catch_up = EXCLUDED.max_catch_up,"
                        "  updated_at = EXCLUDED.updated_at,"
                        "  row_version = schedules.row_version + 1"
                        " WHERE (schedules.job_type, schedules.interval_seconds, schedules.payload,"
                        "  schedules.catch_up, schedules.max_catch_up) IS DISTINCT FROM"
                        "  (EXCLUDED.job_type, EXCLUDED.interval_seconds, EXCLUDED.payload,"
                        "  EXCLUDED.catch_up, EXCLUDED.max_catch_up)"
                    ),
                    {
                        "id": new_id(),
                        "name": spec.name,
                        "job_type": spec.job_type,
                        "interval": int(spec.interval.total_seconds()),
                        "payload": dumps(spec.payload),
                        "catch_up": spec.catch_up,
                        "max_catch_up": spec.max_catch_up,
                        "start": align_down(now, spec.interval),
                        "now": now,
                    },
                )

    def tick(self) -> int:
        """Enqueue jobs for all due windows. Returns the number of runs created."""
        created = 0
        for name in self.specs:
            with self.db.system_transaction() as conn:
                created += self._tick_one(conn, name)
        return created

    def _tick_one(self, conn: Connection, name: str) -> int:
        locked = conn.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"ledgerlens.schedule:{name}"},
        ).scalar_one()
        if not locked:
            return 0
        row = (
            conn.execute(
                text(
                    "SELECT id, job_type, interval_seconds, payload, enabled, catch_up,"
                    " max_catch_up, last_window_end FROM schedules WHERE name = :name FOR UPDATE"
                ),
                {"name": name},
            )
            .mappings()
            .first()
        )
        if row is None or not row["enabled"]:
            return 0
        now = self.clock.now()
        interval = timedelta(seconds=row["interval_seconds"])
        last_end = row["last_window_end"] or align_down(now, interval)
        windows = due_windows(
            last_end, interval, now, catch_up=row["catch_up"], max_catch_up=row["max_catch_up"]
        )
        skipped = int((now - last_end) // interval) - len(windows)
        if skipped > 0:
            log.warning("schedule_windows_skipped", schedule=name, skipped=skipped)
        created = 0
        for start, end in windows:
            run_id = conn.execute(
                text(
                    "INSERT INTO scheduler_runs (id, schedule_id, window_start, window_end, status,"
                    " worker_id, created_at, updated_at)"
                    " VALUES (:id, :sid, :start, :end, 'enqueued', :worker, :now, :now)"
                    " ON CONFLICT (schedule_id, window_start) DO NOTHING RETURNING id"
                ),
                {
                    "id": new_id(),
                    "sid": row["id"],
                    "start": start,
                    "end": end,
                    "worker": self.worker_id,
                    "now": now,
                },
            ).scalar_one_or_none()
            if run_id is None:
                continue
            job_id = jobs.enqueue(
                conn,
                row["job_type"],
                payload={
                    **(row["payload"] or {}),
                    "schedule": name,
                    "window_start": start.isoformat(),
                    "window_end": end.isoformat(),
                },
                idempotency_key=f"schedule:{name}:{start.isoformat()}",
                clock=self.clock,
            )
            conn.execute(
                text("UPDATE scheduler_runs SET job_id = :job WHERE id = :id"),
                {"job": job_id, "id": run_id},
            )
            created += 1
        if windows:
            conn.execute(
                text(
                    "UPDATE schedules SET last_window_end = :end, updated_at = :now,"
                    " row_version = row_version + 1 WHERE id = :id"
                ),
                {"end": windows[-1][1], "now": now, "id": row["id"]},
            )
        return created
