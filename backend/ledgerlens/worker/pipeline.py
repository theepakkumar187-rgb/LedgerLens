"""Pipeline runner: ordered steps with stored input/output keyed by (file_sha256, step, version).

A step that already succeeded for its key is skipped and its stored output reused, so a retried
job resumes where it failed and any single step can be re-run by bumping its version. Step
functions run outside a database transaction. Store references and small values in step output,
never full document text.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from ledgerlens.core.db import Database, dumps
from ledgerlens.core.ids import new_id
from ledgerlens.core.logging import get_logger
from ledgerlens.core.time import Clock, system_clock

log = get_logger("worker.pipeline")

StepFn = Callable[[dict[str, Any]], dict[str, Any]]
ProgressFn = Callable[[int, int, str], None]


@dataclass(frozen=True)
class Step:
    name: str
    version: int
    fn: StepFn


@dataclass(frozen=True)
class StepResult:
    name: str
    output: dict[str, Any]
    skipped: bool


class PipelineRunner:
    def __init__(self, db: Database, *, clock: Clock = system_clock) -> None:
        self.db = db
        self.clock = clock

    def run(
        self,
        file_sha256: str,
        steps: list[Step],
        initial: dict[str, Any],
        *,
        job_id: Any = None,
        progress: ProgressFn | None = None,
    ) -> dict[str, StepResult]:
        """Run steps in order. Each step receives {"input": initial, "<earlier step>": output}."""
        state: dict[str, Any] = {"input": initial}
        results: dict[str, StepResult] = {}
        for index, step in enumerate(steps):
            if progress:
                progress(index, len(steps), step.name)
            result = self.run_step(file_sha256, step, state, job_id=job_id)
            state[step.name] = result.output
            results[step.name] = result
        if progress:
            progress(len(steps), len(steps), "done")
        return results

    def run_step(
        self, file_sha256: str, step: Step, step_input: dict[str, Any], *, job_id: Any = None
    ) -> StepResult:
        key = {"sha": file_sha256, "name": step.name, "version": step.version}
        with self.db.system_transaction() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT status, output FROM pipeline_steps WHERE file_sha256 = :sha"
                        " AND step_name = :name AND step_version = :version"
                    ),
                    key,
                )
                .mappings()
                .first()
            )
            if row is not None and row["status"] == "succeeded":
                return StepResult(step.name, row["output"] or {}, skipped=True)
            now = self.clock.now()
            conn.execute(
                text(
                    "INSERT INTO pipeline_steps (id, job_id, file_sha256, step_name, step_version,"
                    " status, input, attempts, started_at, created_at, updated_at)"
                    " VALUES (:id, :job_id, :sha, :name, :version, 'running',"
                    " CAST(:input AS jsonb),"
                    " 1, :now, :now, :now)"
                    " ON CONFLICT (file_sha256, step_name, step_version) DO UPDATE SET"
                    "  status = 'running', input = EXCLUDED.input, job_id = EXCLUDED.job_id,"
                    "  attempts = pipeline_steps.attempts + 1, started_at = EXCLUDED.started_at,"
                    "  error = NULL, updated_at = EXCLUDED.updated_at,"
                    "  row_version = pipeline_steps.row_version + 1"
                ),
                {**key, "id": new_id(), "job_id": job_id, "input": dumps(step_input), "now": now},
            )
        started = time.perf_counter()
        try:
            output = step.fn(step_input)
        except Exception as exc:
            self._finish(key, "failed", None, f"{type(exc).__name__}: {exc}", started)
            log.warning("pipeline_step_failed", step=step.name, version=step.version)
            raise
        self._finish(key, "succeeded", output, None, started)
        return StepResult(step.name, output, skipped=False)

    def _finish(
        self,
        key: dict[str, Any],
        status: str,
        output: dict[str, Any] | None,
        error: str | None,
        started: float,
    ) -> None:
        with self.db.system_transaction() as conn:
            conn.execute(
                text(
                    "UPDATE pipeline_steps SET status = :status, output = CAST(:output AS jsonb),"
                    " error = :error, finished_at = :now, duration_ms = :ms, updated_at = :now,"
                    " row_version = row_version + 1 WHERE file_sha256 = :sha"
                    " AND step_name = :name AND step_version = :version"
                ),
                {
                    **key,
                    "status": status,
                    "output": dumps(output) if output is not None else None,
                    "error": error[:4000] if error else None,
                    "now": self.clock.now(),
                    "ms": int((time.perf_counter() - started) * 1000),
                },
            )
