"""Jobs for search, summaries and the index: `search.reindex` (reembed: new vectors for chunks
of another embedding model; rebuild: chunk and embed every document again; sync: index the
documents that are not indexed yet), `contracts.summarize` (page-cited summary with the
faithfulness check)."""

from __future__ import annotations

import uuid
from typing import Any

from ledgerlens.ai.embeddings import build_embedder
from ledgerlens.ai.model_client import build_model_client
from ledgerlens.core.config import Settings
from ledgerlens.core.db import DbContext
from ledgerlens.core.jobs import PermanentJobError
from ledgerlens.core.logging import get_logger
from ledgerlens.modules.contracts import service as contracts
from ledgerlens.modules.documents import service as documents
from ledgerlens.modules.search import service as search
from ledgerlens.worker.consumer import Handler, JobContext

log = get_logger("worker.search_jobs")
INDEXABLE_STATUSES = ("processed", "needs_review")


def build_reindex_handler(settings: Settings) -> Handler:
    def handle(ctx: JobContext) -> dict[str, Any]:
        embedder = build_embedder(settings)
        mode = str(ctx.job.payload.get("mode", "reembed"))
        if mode == "reembed":
            count = search.reembed(
                ctx.db,
                embedder,
                clock=ctx.clock,
                progress=lambda done: ctx.progress(done, done, f"{done} chunks re-embedded"),
            )
            return {"mode": mode, "chunks": count, "embedModel": embedder.model_id}
        if mode not in ("rebuild", "sync"):
            raise PermanentJobError(f"unknown reindex mode {mode}")
        ids: list[uuid.UUID] = []
        after = None
        while True:
            with ctx.db.transaction(DbContext.system()) as conn:
                batch = documents.list_documents(conn, after=after, limit=200)
            if not batch:
                break
            ids += [
                d.id
                for d in batch
                if d.status in INDEXABLE_STATUSES and d.status_reason != "split_into_agreements"
            ]
            for d in batch:
                if d.status_reason == "split_into_agreements":
                    # A bundle's text is indexed through its split-out agreements.
                    search.remove_from_index(ctx.db, d.id, clock=ctx.clock)
            after = (batch[-1].created_at, batch[-1].id)
        indexed = 0
        for number, document_id in enumerate(ids, start=1):
            ctx.progress(number - 1, len(ids), "Rebuilding the search index")
            result = search.index_document(
                ctx.db, embedder, document_id, clock=ctx.clock, force=mode == "rebuild"
            )
            indexed += bool(result.get("indexed"))
        ctx.progress(len(ids), len(ids), "done")
        return {"mode": mode, "documents": len(ids), "indexed": indexed}

    return handle


def build_summarize_handler(settings: Settings) -> Handler:
    def handle(ctx: JobContext) -> dict[str, Any]:
        contract_id = uuid.UUID(str(ctx.job.payload["contractId"]))
        client = build_model_client(settings, db=ctx.db, clock=ctx.clock)
        ctx.progress(0, 1, "Summarising")
        summary_id = contracts.generate_summary(
            ctx.db,
            settings,
            client,
            contract_id,
            actor=ctx.job.requested_by,
            job_id=ctx.job.id,
            clock=ctx.clock,
        )
        ctx.progress(1, 1, "done")
        return {"contractId": str(contract_id), "summaryId": str(summary_id)}

    return handle
