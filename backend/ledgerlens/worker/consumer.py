"""Queue consumer: claims one job at a time and runs its handler outside any transaction."""

from __future__ import annotations

import random
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ledgerlens.core import jobs
from ledgerlens.core.db import Database
from ledgerlens.core.events import Subscriptions, relay_outbox
from ledgerlens.core.jobs import Job, PermanentJobError, RetryLater
from ledgerlens.core.logging import bind_request_context, get_logger
from ledgerlens.core.time import Clock, system_clock

log = get_logger("worker.consumer")


@dataclass
class JobContext:
    job: Job
    db: Database
    clock: Clock
    worker_id: str

    def progress(self, current: int, total: int, message: str = "") -> None:
        with self.db.system_transaction() as conn:
            jobs.update_progress(
                conn, self.job.id, current=current, total=total, message=message, clock=self.clock
            )


Handler = Callable[[JobContext], dict[str, Any]]


class Worker:
    def __init__(
        self,
        db: Database,
        handlers: dict[str, Handler],
        *,
        subscriptions: Subscriptions | None = None,
        worker_id: str | None = None,
        clock: Clock = system_clock,
        lease_seconds: int = 300,
        rng: random.Random | None = None,
        job_types: list[str] | None = None,
    ) -> None:
        self.db = db
        self.handlers = handlers
        self.subscriptions = subscriptions or Subscriptions()
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.clock = clock
        self.lease_seconds = lease_seconds
        self.rng = rng
        self.job_types = job_types

    def relay(self) -> int:
        with self.db.system_transaction() as conn:
            return relay_outbox(conn, self.subscriptions, clock=self.clock)

    def claim(self) -> Job | None:
        with self.db.system_transaction() as conn:
            return jobs.claim(
                conn,
                self.worker_id,
                lease_seconds=self.lease_seconds,
                job_types=self.job_types,
                clock=self.clock,
            )

    def run_once(self) -> bool:
        """Claim and run one job. Returns False when nothing was due."""
        job = self.claim()
        if job is None:
            return False
        self.execute(job)
        return True

    def execute(self, job: Job) -> str:
        bind_request_context(job_id=str(job.id), job_type=job.job_type)
        if job.attempts > job.max_attempts:
            return self._fail(job, "lease expired after the last attempt", retryable=False)
        handler = self.handlers.get(job.job_type)
        if handler is None:
            return self._fail(job, f"no handler for job type {job.job_type}", retryable=False)
        try:
            result = handler(JobContext(job, self.db, self.clock, self.worker_id))
        except PermanentJobError as exc:
            return self._fail(job, f"{type(exc).__name__}: {exc}", retryable=False)
        except RetryLater as exc:
            return self._fail(
                job, f"RetryLater: {exc.reason}", retryable=True, min_delay=exc.seconds
            )
        except Exception as exc:  # any handler failure is retried with backoff
            return self._fail(job, f"{type(exc).__name__}: {exc}", retryable=True)
        with self.db.system_transaction() as conn:
            jobs.complete(conn, job.id, result or {}, clock=self.clock)
        log.info("job_succeeded", attempt=job.attempts)
        return "succeeded"

    def _fail(self, job: Job, error: str, *, retryable: bool, min_delay: float = 0.0) -> str:
        with self.db.system_transaction() as conn:
            status = jobs.fail(
                conn,
                job,
                error,
                retryable=retryable,
                clock=self.clock,
                rng=self.rng,
                min_delay_seconds=min_delay,
            )
        log.warning(
            "job_failed", attempt=job.attempts, next_status=status, error_type=error.split(":")[0]
        )
        return status
