"""`documents.process` job: the document pipeline from upload to contract or invoice record.

Steps (each stored in `pipeline_steps` keyed by (`<sha256>:<document id>`, step, version), so a
retried job resumes after the last step that succeeded):

    scan -> normalise -> layout -> dedupe -> sections -> classify      (documents module)
    contracts: split -> extract -> verify -> link -> persist           (contracts module)
    invoices:  extract_invoice -> check_invoice -> persist_invoice     (invoices module)
               -> rank_allocation -> allocate                          (allocations module)
    then:      index (chunks and embeddings for search and chat)       (search module)

A step can end the pipeline early with the document's final status (rejected, needs review, or
processed for documents that are not contracts). A bundle of agreements is split into child
documents with their own jobs. A very long contract waits for an Admin to approve its cost
estimate (the run is "waiting"; approval queues a new job). Progress is reported on the job, so
the web app can stream it over SSE.
"""

from __future__ import annotations

import uuid
from typing import Any

from ledgerlens.ai.embeddings import build_embedder
from ledgerlens.ai.model_client import build_model_client
from ledgerlens.ai.types import ProviderNotConfigured, RecordingNotFound
from ledgerlens.core import jobs
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.jobs import PermanentJobError
from ledgerlens.core.logging import get_logger
from ledgerlens.core.storage import ObjectStore, build_object_store
from ledgerlens.core.time import Clock
from ledgerlens.modules.allocations.service import AllocationSteps
from ledgerlens.modules.contracts.service import ContractSteps
from ledgerlens.modules.documents import service as documents
from ledgerlens.modules.invoices.service import InvoiceSteps
from ledgerlens.modules.search import service as search_service
from ledgerlens.worker.consumer import Handler, JobContext
from ledgerlens.worker.pipeline import PipelineRunner, Step

log = get_logger("worker.document_pipeline")
INDEX_JOB_TYPE = "search.index"


def pipeline_key(sha256: str, document_id: uuid.UUID) -> str:
    return f"{sha256}:{document_id}"


INDEX_STEP = "index"
INDEX_STEP_VERSION = 1


def queue_index_retry(db: Database, document_id: uuid.UUID, clock: Clock) -> None:
    """Indexing failed (for example the embeddings API was down): retry it in its own job, so
    the document's processing result stands."""
    with db.transaction(DbContext.system()) as conn:
        jobs.enqueue(
            conn,
            INDEX_JOB_TYPE,
            payload={"documentId": str(document_id)},
            idempotency_key=f"{INDEX_JOB_TYPE}:{document_id}:{clock.now().isoformat()}",
            max_attempts=5,
            clock=clock,
        )


def build_index_handler(settings: Settings) -> Handler:
    embedder = build_embedder(settings)

    def handle(ctx: JobContext) -> dict[str, Any]:
        document_id = uuid.UUID(str(ctx.job.payload["documentId"]))
        return search_service.index_document(ctx.db, embedder, document_id, clock=ctx.clock)

    return handle


def build_document_handler(settings: Settings, *, store: ObjectStore | None = None) -> Handler:
    object_store = store or build_object_store(settings)
    embedder = build_embedder(settings)

    def handle(ctx: JobContext) -> dict[str, Any]:
        db = ctx.db
        document_id = uuid.UUID(str(ctx.job.payload["documentId"]))
        with db.transaction(DbContext.system()) as conn:
            document = documents.find_document(conn, document_id)
        if document is None:
            raise PermanentJobError("document not found")
        client = build_model_client(settings, db=db, clock=ctx.clock)
        position = {"index": 0, "total": 0}

        def step_progress(message: str) -> None:
            ctx.progress(position["index"], position["total"], message)

        steps = [
            Step(name, version, fn)
            for name, version, fn in documents.DocumentSteps(
                db, object_store, settings, client, clock=ctx.clock
            ).steps()
        ]
        # After classification the pipeline continues with the steps of the document's type.
        branches = {
            "contract": [
                Step(name, version, fn)
                for name, version, fn in ContractSteps(
                    db,
                    settings,
                    client,
                    store=object_store,
                    progress=step_progress,
                    clock=ctx.clock,
                ).steps()
            ],
            "invoice": [
                Step(name, version, fn)
                for name, version, fn in (
                    InvoiceSteps(db, settings, client, clock=ctx.clock).steps()
                    + AllocationSteps(db, settings, client, clock=ctx.clock).steps()
                )
            ],
        }
        key = pipeline_key(document.sha256, document.id)
        run_id = documents.start_run(db, document.id, ctx.job.id, key, ctx.clock)
        runner = PipelineRunner(db, clock=ctx.clock)
        state: dict[str, Any] = {
            "input": {"documentId": str(document.id), "jobId": str(ctx.job.id)}
        }
        summary: list[dict[str, Any]] = []
        total = len(steps) + len(branches["contract"])
        current = steps[0]
        index = 0
        try:
            while index < len(steps):
                step = steps[index]
                current = step
                position["index"], position["total"] = index, total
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
                index += 1
                if result.output.get("stop"):
                    break
                if step.name == "classify":
                    branch = branches.get(str(result.output.get("documentType")), [])
                    steps = steps + branch
                    total = len(steps)
        except documents.AwaitingApproval as waiting:
            # A very long document: an Admin approves the cost estimate, then a new job resumes
            # after the steps that already succeeded.
            summary.append({"name": current.name, "status": "waiting"})
            documents.record_run(
                db,
                run_id,
                status="waiting",
                current_step=current.name,
                steps=summary,
                clock=ctx.clock,
            )
            ctx.progress(index, total, "Waiting for an Admin to approve the cost estimate")
            return {
                "documentId": str(document.id),
                "status": "awaiting_approval",
                "statusReason": "cost_approval_required",
                "documentType": "contract",
                "costEstimate": waiting.estimate,
            }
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
        invoice = state.get("persist_invoice")
        if last.get("stop"):
            outcome = (str(last["status"]), str(last["reason"]))
        elif invoice is not None:
            outcome = (
                "needs_review" if invoice.get("status") == "needs_review" else "processed",
                f"invoice_{invoice.get('status')}",
            )
        else:
            outcome = ("processed", "contract_extracted")
        with db.transaction(DbContext.system()) as conn:
            final = documents.get_document(conn, document.id)
            if final.status == "processing":
                # Every step was already done (a re-run): restore the recorded outcome.
                documents.mark_document(
                    conn, document.id, status=outcome[0], reason=outcome[1], clock=ctx.clock
                )
                final = documents.get_document(conn, document.id)
        indexed: dict[str, Any] = {}
        if final.status != "rejected" and final.status_reason != "split_into_agreements":
            ctx.progress(total, total, "Indexing for search")
            try:
                indexed = runner.run_step(
                    key,
                    Step(
                        INDEX_STEP,
                        INDEX_STEP_VERSION,
                        lambda _state: search_service.index_document(
                            db, embedder, document.id, clock=ctx.clock
                        ),
                    ),
                    state,
                    job_id=ctx.job.id,
                ).output
            except Exception as exc:
                log.warning(
                    "document_index_failed", document_id=str(document.id), error=type(exc).__name__
                )
                queue_index_retry(db, document.id, ctx.clock)
                indexed = {"indexed": False, "reason": "queued_retry"}
            ctx.progress(total, total, "done")
        persisted = state.get("persist", {})
        allocated = state.get("allocate", {})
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
            "invoiceId": (invoice or {}).get("invoiceId"),
            "allocationId": allocated.get("allocationId"),
            "allocationStatus": allocated.get("status"),
            "searchChunks": indexed.get("chunks"),
            "children": state.get("split", {}).get("children"),
        }

    return handle
