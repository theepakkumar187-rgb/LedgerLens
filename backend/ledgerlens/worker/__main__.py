"""Worker entry point: `python -m ledgerlens.worker [--once] [--worker-id ID]`.

Each loop relays the outbox, ticks the scheduler when due, then runs at most one job. It sleeps
for WORKER_POLL_INTERVAL_SECONDS when there is nothing to do and stops cleanly on SIGINT/SIGTERM.
"""

from __future__ import annotations

import argparse
import signal
import socket
import threading
import time
import uuid
from types import FrameType

from ledgerlens.core.config import get_settings
from ledgerlens.core.db import Database
from ledgerlens.core.logging import configure_logging, get_logger
from ledgerlens.worker.consumer import Worker
from ledgerlens.worker.registry import build_registry
from ledgerlens.worker.scheduler import Scheduler

log = get_logger("worker")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ledgerlens.worker")
    parser.add_argument("--once", action="store_true", help="drain due work once and exit")
    parser.add_argument("--worker-id", default=None)
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    worker_id = args.worker_id or f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"
    db = Database(settings.effective_app_database_url, pool_size=4)
    registry = build_registry(settings)
    worker = Worker(
        db,
        registry.handlers,
        subscriptions=registry.subscriptions,
        worker_id=worker_id,
        lease_seconds=settings.worker_lease_seconds,
    )
    scheduler = Scheduler(db, registry.schedules, worker_id=worker_id)
    scheduler.ensure()

    stop = threading.Event()

    def _stop(signum: int, _frame: FrameType | None) -> None:
        log.info("worker_stopping", signal=signum)
        stop.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    log.info("worker_started", worker_id=worker_id, job_types=sorted(registry.handlers))

    next_tick = 0.0
    while not stop.is_set():
        try:
            worker.relay()
            if time.monotonic() >= next_tick:
                scheduler.tick()
                next_tick = time.monotonic() + settings.scheduler_tick_seconds
            did_work = worker.run_once()
        except Exception:  # keep the loop alive; the failure is logged
            log.exception("worker_loop_error")
            did_work = False
        if args.once and not did_work:
            break
        if not did_work:
            stop.wait(settings.worker_poll_interval_seconds)
    db.dispose()
    log.info("worker_stopped", worker_id=worker_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
