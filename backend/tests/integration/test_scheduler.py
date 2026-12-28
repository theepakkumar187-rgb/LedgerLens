"""Advisory-lock scheduler: one run per window, catch-up after downtime."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from ledgerlens.core.db import Database
from ledgerlens.core.time import ManualClock
from ledgerlens.worker.scheduler import Scheduler, ScheduleSpec

pytestmark = pytest.mark.integration


def _spec(**kwargs: object) -> ScheduleSpec:
    return ScheduleSpec(
        name=f"test-{uuid.uuid4().hex[:8]}",
        job_type="test.scheduled",
        interval=timedelta(hours=1),
        **kwargs,  # type: ignore[arg-type]
    )


def _runs(db: Database, name: str) -> list[tuple[datetime, datetime]]:
    with db.system_transaction() as conn:
        return [
            (r[0], r[1])
            for r in conn.execute(
                text(
                    "SELECT r.window_start, r.window_end FROM scheduler_runs r"
                    " JOIN schedules s ON s.id = r.schedule_id WHERE s.name = :n"
                    " ORDER BY r.window_start"
                ),
                {"n": name},
            )
        ]


def test_catch_up_enqueues_each_missed_window_once(app_db: Database) -> None:
    clock = ManualClock(datetime(2026, 7, 1, 9, 30, tzinfo=UTC))
    spec = _spec()
    scheduler = Scheduler(app_db, [spec], clock=clock)
    scheduler.ensure()
    assert scheduler.tick() == 0
    clock.advance(timedelta(hours=3))  # worker was down for three windows
    assert scheduler.tick() == 3
    assert scheduler.tick() == 0
    runs = _runs(app_db, spec.name)
    assert [start.hour for start, _ in runs] == [9, 10, 11]
    with app_db.system_transaction() as conn:
        keys = (
            conn.execute(
                text("SELECT idempotency_key FROM jobs WHERE idempotency_key LIKE :k"),
                {"k": f"schedule:{spec.name}:%"},
            )
            .scalars()
            .all()
        )
    assert len(keys) == 3


def test_no_catch_up_runs_only_the_latest_window(app_db: Database) -> None:
    clock = ManualClock(datetime(2026, 7, 2, 0, 10, tzinfo=UTC))
    spec = _spec(catch_up=False)
    scheduler = Scheduler(app_db, [spec], clock=clock)
    scheduler.ensure()
    clock.advance(timedelta(hours=5))
    assert scheduler.tick() == 1


def test_advisory_lock_held_elsewhere_skips_the_schedule(app_db: Database) -> None:
    clock = ManualClock(datetime(2026, 7, 3, 0, 0, tzinfo=UTC))
    spec = _spec()
    scheduler = Scheduler(app_db, [spec], clock=clock)
    scheduler.ensure()
    clock.advance(timedelta(hours=2))
    with app_db.engine.connect() as holder:
        tx = holder.begin()
        assert holder.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"ledgerlens.schedule:{spec.name}"},
        ).scalar_one()
        assert scheduler.tick() == 0
        tx.rollback()
    assert scheduler.tick() == 2


def test_concurrent_schedulers_run_each_window_once(app_db: Database) -> None:
    clock = ManualClock(datetime(2026, 7, 4, 0, 0, tzinfo=UTC))
    spec = _spec()
    schedulers = [Scheduler(app_db, [spec], clock=clock, worker_id=f"w{i}") for i in range(4)]
    schedulers[0].ensure()
    clock.advance(timedelta(hours=6))
    results: list[int] = []
    barrier = threading.Barrier(len(schedulers))

    def tick(s: Scheduler) -> None:
        barrier.wait()
        results.append(s.tick())

    threads = [threading.Thread(target=tick, args=(s,)) for s in schedulers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sum(results) == 6
    assert len(_runs(app_db, spec.name)) == 6
