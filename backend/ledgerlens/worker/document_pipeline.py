"""`documents.process` job: the document pipeline from upload to contract record.

Steps (each stored in `pipeline_steps` keyed by (`<sha256>:<document id>`, step, version), so a
retried job resumes after the last step that succeeded):

    scan -> normalise -> layout -> dedupe -> sections -> classify      (documents module)
    -> extract -> verify -> link -> persist                            (contracts module)

A step can end the pipeline early with the document's final status (rejected, needs review, or
processed for documents that are not contracts). Progress is reported on the job, so the web app
can stream it over SSE.
"""

from __future__ import annotations

import uuid
from typing import Any

from ledgerlens.ai.model_client import build_model_client
from ledgerlens.ai.types import ProviderNotConfigured, RecordingNotFound
from ledgerlens.core.config import Settings
from ledgerlens.core.db import DbContext
from ledgerlens.core.jobs import PermanentJobError
from ledgerlens.core.logging import get_logger
from ledgerlens.core.storage import ObjectStore, build_object_store
from ledgerlens.modules.contracts.service import ContractSteps
from ledgerlens.modules.documents import service as documents
from ledgerlens.worker.consumer import Handler, JobContext
from ledgerlens.worker.pipeline import PipelineRunner, Step

log = get_logger("worker.document_pipeline")


def pipeline_key(sha256: str, document_id: uuid.UUID) -> str:
    return f"{sha256}:{document_id}"


def build_document_handler(settings: Settings, *, store: ObjectStore | None = None) -> Handler:
    object_store = store or build_object_store(settings)

    def handle(ctx: JobContext) -> dict[str, Any]:
        db = ctx.db
        document_id = uuid.UUID(str(ctx.job.payload["documentId"]))
        with db.transaction(DbContext.system()) as conn:
            document = documents.find_document(conn, document_id)
        if document is None:
            raise PermanentJobError("document not found")
        client = build_model_client(settings, db=db, clock=ctx.clock)
        steps = [
            Step(name, version, fn)
            for name, version, fn in (
                documents.DocumentSteps(db, object_store, settings, client, clock=ctx.clock).steps()
                + ContractSteps(db, settings, client, clock=ctx.clock).steps()
            )
        ]
        key = pipeline_key(document.sha256, document.id)
        run_id = documents.start_run(db, document.id, ctx.job.id, key, ctx.clock)
        runner = PipelineRunner(db, clock=ctx.clock)
        state: dict[str, Any] = {
            "input": {"documentId": str(document.id), "jobId": str(ctx.job.id)}
        }
        summary: list[dict[str, Any]] = []
        total = len(steps)
        current = steps[0]
        try:
            for index, step in enumerate(steps):
                current = step
                ctx.progress(index, total, step.name)
                documents.record_run(
                    db,
                    run_id,
                    status="running",
                    current_step=step.name,
                    steps=summary,
                    clock=ctx.clock,
                )
                result = runner.run_step(key, step, state, job_id=ctx.job.id)
                state[step.name] = result.output
                summary.append(
                    {"name": step.name, "status": "succeeded", "skipped": result.skipped}
                )
                if result.output.get("stop"):
                    break
        except Exception as exc:
            summary.append({"name": current.name, "status": "failed"})
            permanent = isinstance(exc, RecordingNotFound | ProviderNotConfigured)
            documents.record_run(
                db,
                run_id,
                status="failed",
                current_step=current.name,
                steps=summary,
                error=type(exc).__name__,
                clock=ctx.clock,
            )
            if permanent or ctx.job.attempts >= ctx.job.max_attempts:
                reason = getattr(exc, "code", None) or "pipeline_error"
                with db.transaction(DbContext.system()) as conn:
                    documents.mark_document(
                        conn, document.id, status="failed", reason=str(reason), clock=ctx.clock
                    )
            if permanent:
                raise PermanentJobError(str(exc)) from exc
            raise
        ctx.progress(total, total, "done")
        documents.record_run(
            db, run_id, status="succeeded", current_step=None, steps=summary, clock=ctx.clock
        )
        last = state.get(current.name, {})
        outcome = (
            (str(last["status"]), str(last["reason"]))
            if last.get("stop")
            else ("processed", "contract_extracted")
        )
        with db.transaction(DbContext.system()) as conn:
            final = documents.get_document(conn, document.id)
            if final.status == "processing":
                # Every step was already done (a re-run): restore the recorded outcome.
                documents.mark_document(
                    conn, document.id, status=outcome[0], reason=outcome[1], clock=ctx.clock
                )
                final = documents.get_document(conn, document.id)
        persisted = state.get("persist", {})
        log.info(
            "document_processed",
            document_id=str(document.id),
            status=final.status,
            steps=len(summary),
            skipped=sum(1 for s in summary if s.get("skipped")),
        )
        return {
            "documentId": str(document.id),
            "status": final.status,
            "statusReason": final.status_reason,
            "documentType": final.document_type,
            "contractId": persisted.get("contractId"),
            "reviewCount": state.get("verify", {}).get("reviewCount"),
        }

    return handle
