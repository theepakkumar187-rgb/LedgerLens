"""Postgres queue: SKIP LOCKED claims, retries, dead-letter, leases, outbox relay, pipeline."""

from __future__ import annotations

import random
import threading
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from ledgerlens.core import jobs
from ledgerlens.core.db import Database
from ledgerlens.core.events import Subscriptions, publish, relay_outbox
from ledgerlens.core.time import ManualClock
from ledgerlens.worker.consumer import JobContext, Worker
from ledgerlens.worker.pipeline import PipelineRunner, Step

pytestmark = pytest.mark.integration


def _type() -> str:
    return f"test.{uuid.uuid4().hex[:10]}"


def _enqueue(db: Database, job_type: str, n: int, **kwargs: Any) -> list[uuid.UUID]:
    with db.system_transaction() as conn:
        return [
            jobs.enqueue(
                conn, job_type, payload={"n": i}, idempotency_key=f"{job_type}:{i}", **kwargs
            )
            for i in range(n)
        ]


def test_enqueue_is_idempotent(app_db: Database) -> None:
    job_type = _type()
    first = _enqueue(app_db, job_type, 1)
    again = _enqueue(app_db, job_type, 1)
    assert first == again


def test_skip_locked_gives_concurrent_claimers_different_jobs(app_db: Database) -> None:
    job_type = _type()
    _enqueue(app_db, job_type, 2)
    with app_db.engine.connect() as a, app_db.engine.connect() as b:
        ta, tb = a.begin(), b.begin()
        job_a = jobs.claim(a, "worker-a", job_types=[job_type])
        job_b = jobs.claim(b, "worker-b", job_types=[job_type])
        job_c = jobs.claim(b, "worker-b", job_types=[job_type])
        assert job_a is not None
        assert job_b is not None
        assert job_a.id != job_b.id
        assert job_c is None
        ta.commit()
        tb.commit()


def test_two_workers_process_every_job_exactly_once(app_db: Database) -> None:
    job_type = _type()
    ids = _enqueue(app_db, job_type, 40)
    seen: Counter[str] = Counter()
    lock = threading.Lock()

    def handler(ctx: JobContext) -> dict[str, Any]:
        with lock:
            seen[str(ctx.job.id)] += 1
        return {"ok": True}

    def run(worker_id: str) -> None:
        worker = Worker(app_db, {job_type: handler}, worker_id=worker_id, job_types=[job_type])
        while worker.run_once():
            pass

    threads = [threading.Thread(target=run, args=(f"w{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert set(seen) == {str(i) for i in ids}
    assert all(count == 1 for count in seen.values())
    with app_db.system_transaction() as conn:
        statuses = {jobs.get(conn, i).status for i in ids}  # type: ignore[union-attr]
    assert statuses == {"succeeded"}


def test_failures_retry_with_backoff_then_dead_letter(app_db: Database) -> None:
    clock = ManualClock(datetime(2026, 6, 1, tzinfo=UTC))
    job_type = _type()
    [job_id] = _enqueue(app_db, job_type, 1, max_attempts=3, clock=clock)

    def boom(ctx: JobContext) -> dict[str, Any]:
        raise RuntimeError("upstream unavailable")

    worker = Worker(
        app_db, {job_type: boom}, clock=clock, job_types=[job_type], rng=random.Random(1)
    )
    assert worker.run_once()
    with app_db.system_transaction() as conn:
        job = jobs.get(conn, job_id)
    assert job is not None
    assert job.status == "queued"
    assert job.attempts == 1
    assert job.next_run_at >= clock.now()
    assert job.last_error == "RuntimeError: upstream unavailable"
    if job.next_run_at > clock.now():
        assert not worker.run_once()

    for _ in range(2):
        clock.advance(timedelta(hours=1))
        assert worker.run_once()
    with app_db.system_transaction() as conn:
        job = jobs.get(conn, job_id)
    assert job is not None
    assert job.status == "dead"
    assert job.attempts == 3
    assert job.dead_letter_reason is not None
    assert job.dead_letter_reason.startswith("max_attempts_exhausted")

    with app_db.system_transaction() as conn:
        requeued = jobs.requeue_dead(conn, job_id, actor=None, clock=clock)
    assert requeued is not None
    assert (requeued.status, requeued.attempts) == ("queued", 0)


def test_expired_lease_is_reclaimed(app_db: Database) -> None:
    clock = ManualClock(datetime(2026, 6, 2, tzinfo=UTC))
    job_type = _type()
    [job_id] = _enqueue(app_db, job_type, 1, clock=clock)
    with app_db.system_transaction() as conn:
        claimed = jobs.claim(conn, "crashed", lease_seconds=60, job_types=[job_type], clock=clock)
        assert claimed is not None
        assert jobs.claim(conn, "other", job_types=[job_type], clock=clock) is None
    clock.advance(timedelta(minutes=2))
    with app_db.system_transaction() as conn:
        again = jobs.claim(conn, "other", job_types=[job_type], clock=clock)
    assert again is not None
    assert (again.id, again.attempts) == (job_id, 2)


def test_unknown_job_type_goes_to_dead_letter(app_db: Database) -> None:
    job_type = _type()
    [job_id] = _enqueue(app_db, job_type, 1)
    assert Worker(app_db, {}, job_types=[job_type]).run_once()
    with app_db.system_transaction() as conn:
        job = jobs.get(conn, job_id)
    assert job is not None
    assert job.status == "dead"
    assert "non_retryable_error" in (job.dead_letter_reason or "")


def test_outbox_commits_with_the_change_and_relays_once(app_db: Database) -> None:
    subs = Subscriptions()
    job_type = _type()
    subs.subscribe("tests.thing_happened.v1", job_type)
    aggregate = str(uuid.uuid4())

    def publish_then_fail() -> None:
        with app_db.system_transaction() as conn:
            publish(
                conn,
                "tests.thing_happened.v1",
                aggregate_type="thing",
                aggregate_id=aggregate,
                payload={},
            )
            raise RuntimeError("rollback")

    with pytest.raises(RuntimeError):
        publish_then_fail()
    with app_db.system_transaction() as conn:
        publish(
            conn,
            "tests.thing_happened.v1",
            aggregate_type="thing",
            aggregate_id=aggregate,
            payload={"x": 1},
        )
    with app_db.system_transaction() as conn:
        assert relay_outbox(conn, subs) >= 1
    with app_db.system_transaction() as conn:
        assert relay_outbox(conn, subs) == 0
        rows = (
            conn.execute(text("SELECT payload FROM jobs WHERE job_type = :t"), {"t": job_type})
            .scalars()
            .all()
        )
        published = conn.execute(
            text("SELECT count(*) FROM outbox WHERE aggregate_id = :a"), {"a": aggregate}
        ).scalar_one()
    assert len(rows) == 1
    assert rows[0]["data"] == {"x": 1}
    assert published == 1
    with pytest.raises(ValueError, match=r"module\.event\.v1"):
        subs.subscribe("unversioned", job_type)


def test_pipeline_skips_completed_steps_and_resumes_after_failure(app_db: Database) -> None:
    sha = uuid.uuid4().hex
    calls: Counter[str] = Counter()
    fail_once = {"classify": True}

    def layout(state: dict[str, Any]) -> dict[str, Any]:
        calls["layout"] += 1
        return {"pages": 3}

    def classify(state: dict[str, Any]) -> dict[str, Any]:
        calls["classify"] += 1
        if fail_once.pop("classify", False):
            raise RuntimeError("model timeout")
        return {"type": "saas", "pages": state["layout"]["pages"]}

    steps = [Step("layout", 1, layout), Step("classify", 1, classify)]
    runner = PipelineRunner(app_db)
    with pytest.raises(RuntimeError):
        runner.run(sha, steps, {"document_id": "d1"})
    results = runner.run(sha, steps, {"document_id": "d1"})
    assert results["layout"].skipped
    assert not results["classify"].skipped
    assert results["classify"].output == {"type": "saas", "pages": 3}
    assert calls == Counter({"layout": 1, "classify": 2})
    again = runner.run(sha, steps, {"document_id": "d1"})
    assert all(r.skipped for r in again.values())
    bumped = runner.run(sha, [Step("layout", 1, layout), Step("classify", 2, classify)], {})
    assert not bumped["classify"].skipped
    with app_db.system_transaction() as conn:
        attempts = conn.execute(
            text(
                "SELECT attempts FROM pipeline_steps WHERE file_sha256 = :s"
                " AND step_name = 'classify'"
                " AND step_version = 1"
            ),
            {"s": sha},
        ).scalar_one()
    assert attempts == 2
