"""Job status, progress stream (SSE) and dead-letter retry.

Users see the jobs they started; Admin sees all. Other jobs answer 404 (no hint they exist).
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse

from ledgerlens.core import jobs as job_queue
from ledgerlens.core.auth.principal import Principal
from ledgerlens.core.authz import require_permission
from ledgerlens.core.db import Database
from ledgerlens.core.errors import Conflict, NotFound
from ledgerlens.core.web import ApiModel, UoW, make_etag

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])

SSE_POLL_SECONDS = 1.0
SSE_HEARTBEAT_SECONDS = 15.0
SSE_MAX_SECONDS = 15 * 60


class JobProgress(ApiModel):
    current: int = 0
    total: int = 0
    message: str = ""


class JobOut(ApiModel):
    id: uuid.UUID
    job_type: str
    status: str
    attempts: int
    max_attempts: int
    progress: JobProgress
    result: dict[str, Any] | None
    last_error: str | None
    dead_letter_reason: str | None
    next_run_at: datetime
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


def to_out(job: job_queue.Job) -> JobOut:
    progress = job.progress or {}
    return JobOut(
        id=job.id,
        job_type=job.job_type,
        status=job.status,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        progress=JobProgress(
            current=int(progress.get("current", 0)),
            total=int(progress.get("total", 0)),
            message=str(progress.get("message", "")),
        ),
        result=job.result,
        last_error=job.last_error,
        dead_letter_reason=job.dead_letter_reason,
        next_run_at=job.next_run_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


def _visible(job: job_queue.Job | None, principal: Principal) -> job_queue.Job:
    if job is None or not (principal.has_role("Admin") or job.requested_by == principal.user_id):
        raise NotFound("job not found", code="job.not_found")
    return job


@router.get(
    "/{job_id}",
    dependencies=[require_permission("jobs:read")],
    summary="Get a job",
)
def get_job(job_id: uuid.UUID, uow: UoW, response: Response) -> JobOut:
    job = _visible(job_queue.get(uow.conn, job_id), uow.principal)
    response.headers["ETag"] = make_etag(job.id, job.row_version)
    return to_out(job)


@router.get(
    "/{job_id}/events",
    summary="Stream job progress (Server-Sent Events)",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "SSE stream"}},
)
def stream_job(
    job_id: uuid.UUID,
    request: Request,
    principal: Annotated[Principal, require_permission("jobs:read")],
) -> StreamingResponse:
    db: Database = request.app.state.db
    with db.transaction(principal.db_context()) as conn:
        _visible(job_queue.get(conn, job_id), principal)
    return StreamingResponse(
        _events(db, job_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _load(db: Database, job_id: uuid.UUID) -> job_queue.Job | None:
    # The caller passed the access check in `stream_job`; jobs are not department rows.
    with db.system_transaction() as conn:
        return job_queue.get(conn, job_id)


async def _events(db: Database, job_id: uuid.UUID) -> AsyncIterator[str]:
    # Async, so a waiting stream holds no threadpool worker; only the short poll runs in one.
    # Starlette cancels the generator when the client disconnects.
    started = time.monotonic()
    last_version = -1
    last_sent = time.monotonic()
    while time.monotonic() - started < SSE_MAX_SECONDS:
        job = await run_in_threadpool(_load, db, job_id)
        if job is None:
            return
        if job.row_version != last_version:
            last_version = job.row_version
            payload = to_out(job).model_dump(mode="json", by_alias=True)
            yield f"id: {job.row_version}\nevent: job\ndata: {json.dumps(payload)}\n\n"
            last_sent = time.monotonic()
        if job.is_terminal:
            yield "event: end\ndata: {}\n\n"
            return
        if time.monotonic() - last_sent > SSE_HEARTBEAT_SECONDS:
            yield ": keepalive\n\n"
            last_sent = time.monotonic()
        await asyncio.sleep(SSE_POLL_SECONDS)


@router.post(
    "/{job_id}/retries",
    status_code=202,
    dependencies=[require_permission("jobs:manage")],
    summary="Retry a dead-lettered job",
)
def retry_job(job_id: uuid.UUID, uow: UoW, response: Response) -> JobOut:
    existing = _visible(job_queue.get(uow.conn, job_id), uow.principal)
    job = job_queue.requeue_dead(uow.conn, job_id, actor=uow.principal.user_id)
    if job is None:
        raise Conflict("only dead-lettered jobs can be retried", code="job.not_dead")
    uow.audit(
        "job.retried",
        "job",
        job.id,
        department_id=job.department_id,
        before={"status": existing.status, "attempts": existing.attempts},
        after={"status": job.status, "attempts": job.attempts},
    )
    response.headers["Location"] = f"/api/v1/jobs/{job.id}"
    response.headers["ETag"] = make_etag(job.id, job.row_version)
    return to_out(job)
