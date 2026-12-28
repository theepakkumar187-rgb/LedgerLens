"""Chat service: conversations, and answering one question.

Answering a question:
  1. plan       `chat_plan.v1` rewrites the question as a standalone question and routes it to
                retrieval, one fixed read-only query tool, or a clarifying question
  2. retrieve   hybrid retrieval (vector + full text, reciprocal rank fusion, reranker) with
                the caller's department filter inside SQL
  3. answer     `chat_answer.v1` answers from the retrieved passages only (passed as untrusted
                document blocks) and cites source, page and an exact quote per statement;
                citations are checked against the passages and the page is taken from where
                the quote really is; "not found" and clarifying answers are first-class
  4. store      the user and assistant messages, the sources shown (access log)

Without a model (recorded mode with no recording for the input, or no provider configured)
the offline planner and an extractive answer (quoted passages with citations) are used, and the
message is marked offline. Tool answers are computed and written by code, never by the model.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, RowMapping

from ledgerlens.ai.embeddings import Embedder, Reranker
from ledgerlens.ai.extraction import find_quote
from ledgerlens.ai.model_client import ModelClient
from ledgerlens.ai.prompts import DocumentBlock, load_prompt
from ledgerlens.ai.types import (
    ModelError,
    ModelOutputInvalid,
    ProviderNotConfigured,
    RecordingNotFound,
)
from ledgerlens.core.audit import write_access, write_audit
from ledgerlens.core.auth.principal import Principal
from ledgerlens.core.authz import principal_for_permission, principal_has_permission
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database
from ledgerlens.core.errors import AppError, NotFound, ValidationProblem
from ledgerlens.core.logging import get_logger
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import UnitOfWork, make_etag
from ledgerlens.modules.allocations import service as allocations_service
from ledgerlens.modules.chat import repository as repo
from ledgerlens.modules.chat.domain import (
    NOT_FOUND_TEXT,
    TOOL_LABELS,
    AnswerType,
    CheckedCitation,
    Plan,
    Source,
    ToolCall,
    check_citations,
    conversation_title,
    offline_answer,
    partial_string_field,
    plan_from_model,
    plan_offline,
    stream_pieces,
)
from ledgerlens.modules.contracts import service as contracts_service
from ledgerlens.modules.documents import service as documents_service
from ledgerlens.modules.invoices import service as invoices_service
from ledgerlens.modules.search import service as search_service

log = get_logger("chat.service")

PLAN_PROMPT = ("chat_plan", "v1")
ANSWER_PROMPT = ("chat_answer", "v1")
OFFLINE_ERRORS = (RecordingNotFound, ProviderNotConfigured)
TOOL_PERMISSIONS = {
    "spend_by_vendor": "invoices:read",
    "renewals_in_window": "contracts:read",
    "totals_by_department": "budget:read",
}

Emit = Callable[[str, Any], None]


class ConversationNotFound(NotFound):
    code = "chat.conversation_not_found"
    title = "Conversation not found"


# --------------------------------------------------------------------------- views


@dataclass(frozen=True)
class Conversation:
    id: uuid.UUID
    title: str
    message_count: int
    last_message_at: datetime | None
    created_at: datetime
    updated_at: datetime
    row_version: int

    @property
    def etag(self) -> str:
        return make_etag(self.id, self.row_version)

    @classmethod
    def from_row(cls, row: RowMapping) -> Conversation:
        return cls(
            id=row["id"],
            title=row["title"],
            message_count=row["message_count"],
            last_message_at=row["last_message_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            row_version=row["row_version"],
        )


@dataclass(frozen=True)
class Message:
    id: uuid.UUID
    conversation_id: uuid.UUID
    role: str
    content: str
    status: str
    answer_type: str | None
    route: str | None
    standalone_question: str | None
    tool: dict[str, Any] | None
    citations: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    offline: bool
    model_id: str | None
    prompt_version: str | None
    error_code: str | None
    latency_ms: int | None
    created_at: datetime

    @classmethod
    def from_row(cls, row: RowMapping) -> Message:
        return cls(
            id=row["id"],
            conversation_id=row["conversation_id"],
            role=row["role"],
            content=row["content"],
            status=row["status"],
            answer_type=row["answer_type"],
            route=row["route"],
            standalone_question=row["standalone_question"],
            tool=row["tool"],
            citations=list(row["citations"] or []),
            sources=list(row["sources"] or []),
            offline=row["offline"],
            model_id=row["model_id"],
            prompt_version=row["prompt_version"],
            error_code=row["error_code"],
            latency_ms=row["latency_ms"],
            created_at=row["created_at"],
        )


# --------------------------------------------------------------------------- conversations


def create_conversation(
    uow: UnitOfWork, title: str | None, clock: Clock = system_clock
) -> Conversation:
    now = clock.now()
    conversation_id = repo.insert_conversation(
        uow.conn, uow.principal.user_id, conversation_title(title or "New conversation"), now
    )
    uow.audit("chat.conversation_created", "chat_conversation", conversation_id)
    return get_conversation(uow.conn, uow.principal, conversation_id)


def get_conversation(
    conn: Connection, principal: Principal, conversation_id: uuid.UUID
) -> Conversation:
    row = repo.get_conversation(conn, conversation_id, principal.user_id)
    if row is None:
        raise ConversationNotFound("conversation not found")
    return Conversation.from_row(row)


def list_conversations(
    conn: Connection,
    principal: Principal,
    *,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
) -> tuple[list[Conversation], tuple[str, uuid.UUID] | None]:
    rows = repo.list_conversations(conn, principal.user_id, after=after, limit=limit + 1)
    page = rows[:limit]
    nxt = (str(page[-1]["sort_key"]), page[-1]["id"]) if len(rows) > limit and page else None
    return [Conversation.from_row(r) for r in page], nxt


def conversation_messages(
    conn: Connection, principal: Principal, conversation_id: uuid.UUID
) -> list[Message]:
    get_conversation(conn, principal, conversation_id)
    return [Message.from_row(r) for r in repo.messages(conn, conversation_id)]


def rename_conversation(
    uow: UnitOfWork, conversation_id: uuid.UUID, title: str, clock: Clock = system_clock
) -> Conversation:
    before = get_conversation(uow.conn, uow.principal, conversation_id)
    repo.update_conversation(
        uow.conn, conversation_id, now=clock.now(), title=conversation_title(title)
    )
    uow.audit(
        "chat.conversation_renamed",
        "chat_conversation",
        conversation_id,
        before={"title": before.title},
        after={"title": conversation_title(title)},
    )
    return get_conversation(uow.conn, uow.principal, conversation_id)


def archive_conversation(
    uow: UnitOfWork, conversation_id: uuid.UUID, clock: Clock = system_clock
) -> None:
    get_conversation(uow.conn, uow.principal, conversation_id)
    repo.update_conversation(
        uow.conn, conversation_id, now=clock.now(), archived_by=uow.principal.user_id
    )
    uow.audit("chat.conversation_archived", "chat_conversation", conversation_id)


def _load_message(conn: Connection, message_id: uuid.UUID) -> Message:
    row = repo.get_message(conn, message_id)
    if row is None:  # written in the same transaction, so this means a bug
        raise RuntimeError("chat message vanished after insert")
    return Message.from_row(row)


def check_question(settings: Settings, content: str) -> str:
    question = content.strip()
    if not question:
        raise ValidationProblem(
            [{"pointer": "/content", "detail": "Type a question."}], detail="The question is empty."
        )
    if len(question) > settings.chat_max_question_chars:
        limit = settings.chat_max_question_chars
        raise ValidationProblem(
            [{"pointer": "/content", "detail": f"Keep questions under {limit} characters."}],
            detail="The question is too long.",
        )
    return question


# --------------------------------------------------------------------------- answering


@dataclass
class Outcome:
    answer_type: AnswerType
    content: str
    route: str
    standalone_question: str | None = None
    tool: dict[str, Any] | None = None
    citations: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    offline: bool = False
    model_id: str | None = None
    prompt_version: str | None = None
    input_hash: str | None = None
    error_code: str | None = None
    status: str = "complete"


@dataclass
class ChatEngine:
    db: Database
    settings: Settings
    model_client: ModelClient
    embedder: Embedder
    reranker: Reranker
    clock: Clock = system_clock

    def ask(
        self,
        principal: Principal,
        conversation_id: uuid.UUID,
        question: str,
        *,
        emit: Emit,
        request_id: str | None = None,
    ) -> Message:
        """Store the question, answer it (emitting `message`, `status` and `delta` events) and
        store the answer. Model and tool failures become a failed assistant message."""
        started = time.perf_counter()
        now = self.clock.now()
        with self.db.transaction(principal.db_context()) as conn:
            conversation = repo.get_conversation(
                conn, conversation_id, principal.user_id, lock=True
            )
            if conversation is None:
                raise ConversationNotFound("conversation not found")
            history = repo.recent_messages(
                conn, conversation_id, self.settings.chat_history_messages
            )
            user_message_id = repo.insert_message(
                conn,
                {
                    "conversation_id": conversation_id,
                    "user_id": principal.user_id,
                    "role": "user",
                    "content": question,
                    "status": "complete",
                },
                now,
            )
            first = conversation["message_count"] == 0
            repo.update_conversation(
                conn,
                conversation_id,
                now=now,
                title=conversation_title(question) if first else None,
                add_messages=1,
            )
            user_message = _load_message(conn, user_message_id)
            write_audit(
                conn,
                actor_user_id=principal.user_id,
                action="chat.question_asked",
                entity_type="chat_conversation",
                entity_id=conversation_id,
                after={"messageId": str(user_message_id), "chars": len(question)},
                request_id=request_id,
            )
        emit("message", user_message)
        try:
            outcome = self._answer(principal, question, history, emit, request_id)
        except AppError as exc:
            log.warning("chat_answer_failed", code=exc.code)
            outcome = Outcome(
                "error",
                exc.title if exc.status != 429 else str(exc) or exc.title,
                "error",
                error_code=exc.code,
                status="failed",
            )
        except Exception as exc:
            log.exception("chat_answer_crashed", error_type=type(exc).__name__)
            outcome = Outcome(
                "error",
                "The answer could not be completed. Try again in a moment.",
                "error",
                error_code="chat.failed",
                status="failed",
            )
        latency = int((time.perf_counter() - started) * 1000)
        with self.db.transaction(principal.db_context()) as conn:
            message_id = repo.insert_message(
                conn,
                {
                    "conversation_id": conversation_id,
                    "user_id": principal.user_id,
                    "role": "assistant",
                    "content": outcome.content,
                    "status": outcome.status,
                    "answer_type": outcome.answer_type,
                    "route": outcome.route,
                    "standalone_question": outcome.standalone_question,
                    "tool": outcome.tool,
                    "citations": outcome.citations,
                    "sources": outcome.sources,
                    "offline": outcome.offline,
                    "model_id": outcome.model_id,
                    "prompt_version": outcome.prompt_version,
                    "input_hash": outcome.input_hash,
                    "error_code": outcome.error_code,
                    "latency_ms": latency,
                },
                self.clock.now(),
            )
            repo.update_conversation(conn, conversation_id, now=self.clock.now(), add_messages=1)
            if outcome.sources:
                write_access(
                    conn,
                    user_id=principal.user_id,
                    action="chat.sources_shown",
                    resource_type="chat_message",
                    resource_id=message_id,
                    request_id=request_id,
                    details={
                        "documents": sorted({s["documentId"] for s in outcome.sources}),
                        "chunks": [s["chunkId"] for s in outcome.sources],
                        "cited": [c["ref"] for c in outcome.citations],
                    },
                )
            message = _load_message(conn, message_id)
        log.info(
            "chat_answered",
            route=outcome.route,
            answer_type=outcome.answer_type,
            offline=outcome.offline,
            sources=len(outcome.sources),
            citations=len(outcome.citations),
            latency_ms=latency,
        )
        return message

    # ------------------------------------------------------------------ steps

    def _plan(
        self, principal: Principal, question: str, history: list[RowMapping], request_id: str | None
    ) -> tuple[Plan, dict[str, Any]]:
        previous = [r["content"] for r in history if r["role"] == "user"]
        conversation = [{"role": r["role"], "content": r["content"][:1500]} for r in history]
        documents = (
            [DocumentBlock("conversation", json.dumps(conversation, ensure_ascii=False, indent=1))]
            if conversation
            else []
        )
        try:
            result = self.model_client.complete(
                load_prompt(*PLAN_PROMPT),
                {"question": question},
                documents,
                user_id=principal.user_id,
                request_id=request_id,
            )
        except OFFLINE_ERRORS:
            return plan_offline(question, previous), {}
        except ModelError as exc:
            log.warning("chat_plan_failed", code=exc.code)
            return plan_offline(question, previous), {}
        return plan_from_model(result.data, question), {
            "planModelId": result.model_id,
            "planInputHash": result.input_hash,
        }

    def _answer(
        self,
        principal: Principal,
        question: str,
        history: list[RowMapping],
        emit: Emit,
        request_id: str | None,
    ) -> Outcome:
        emit("status", {"stage": "planning"})
        plan, _meta = self._plan(principal, question, history, request_id)
        if plan.route == "clarify":
            text = plan.clarifying_question or "Which document do you mean?"
            for piece in stream_pieces(text):
                emit("delta", {"text": piece})
            return Outcome(
                "clarify",
                text,
                "clarify",
                standalone_question=plan.standalone_question,
                offline=plan.offline,
            )
        if plan.route == "tool" and plan.tool is not None:
            emit("status", {"stage": "querying", "tool": plan.tool.name})
            outcome = self._run_tool(principal, plan.tool)
            outcome.standalone_question = plan.standalone_question
            outcome.offline = plan.offline
            for piece in stream_pieces(outcome.content):
                emit("delta", {"text": piece})
            return outcome
        emit("status", {"stage": "retrieving"})
        with self.db.transaction(principal.db_context()) as conn:
            retrieval = search_service.retrieve(
                conn,
                search_service.departments_for(principal),
                plan.standalone_question,
                embedder=self.embedder,
                reranker=self.reranker,
                candidates_per_leg=self.settings.chat_candidates_per_leg,
                top_k=self.settings.chat_context_chunks,
            )
        chunks = retrieval.chunks
        sources_out = [
            {
                "ref": c.ref,
                "chunkId": str(c.chunk_id),
                "documentId": str(c.document_id),
                "contractId": str(c.contract_id) if c.contract_id else None,
                "invoiceId": str(c.invoice_id) if c.invoice_id else None,
                "documentType": c.document_type,
                "title": c.title,
                "filename": c.filename,
                "sectionTitle": c.section_title,
                "pageStart": c.page_start,
                "pageEnd": c.page_end,
            }
            for c in chunks
        ]
        if not chunks:
            for piece in stream_pieces(NOT_FOUND_TEXT):
                emit("delta", {"text": piece})
            return Outcome(
                "not_found",
                NOT_FOUND_TEXT,
                "retrieval",
                standalone_question=plan.standalone_question,
                offline=plan.offline,
            )
        emit("status", {"stage": "answering", "sources": len(chunks)})
        sources = [
            Source(
                c.ref,
                c.text,
                c.page_start,
                c.page_end,
                tuple((int(s["page"]), int(s["start"]), int(s["end"])) for s in c.page_spans),
                f"{c.title or ''} {c.filename}",
            )
            for c in chunks
        ]
        blocks = [
            DocumentBlock(c.ref, c.prompt_text(), page=c.page_start, label=c.label) for c in chunks
        ]
        streamed = ""

        def on_partial(json_text: str) -> None:
            nonlocal streamed
            current = partial_string_field(json_text, "answer") or ""
            if len(current) > len(streamed) and current.startswith(streamed):
                emit("delta", {"text": current[len(streamed) :]})
                streamed = current

        try:
            result = self.model_client.complete(
                load_prompt(*ANSWER_PROMPT),
                {"question": plan.standalone_question},
                blocks,
                user_id=principal.user_id,
                request_id=request_id,
                on_partial=on_partial,
            )
        except (*OFFLINE_ERRORS, ModelError) as exc:
            # No model, or a live outage (timeouts, 5xx, overload): answer from the passages,
            # labelled offline. Invalid model output is not an outage and still fails.
            if isinstance(exc, ModelOutputInvalid):
                raise
            if not isinstance(exc, OFFLINE_ERRORS):
                log.warning("chat_answer_failed_using_offline_answer", code=exc.code)
            if streamed:
                # Part of a live answer was already streamed; the client clears it.
                emit("status", {"stage": "fallback"})
            offline = offline_answer(plan.standalone_question, sources)
            for piece in stream_pieces(offline.text):
                emit("delta", {"text": piece})
            return Outcome(
                offline.answer_type,
                offline.text,
                "retrieval",
                standalone_question=plan.standalone_question,
                citations=self._citations_out(principal, chunks, offline.citations),
                sources=sources_out,
                offline=True,
            )
        data = result.data
        text = str(data["answer"]).strip()
        if text.startswith(streamed) and len(text) > len(streamed):
            emit("delta", {"text": text[len(streamed) :]})
        answer_type: AnswerType = data["answer_type"]
        checked: list[CheckedCitation] = []
        if answer_type == "clarify":
            text = str(data.get("clarifying_question") or text).strip()
        elif answer_type == "answered":
            check = check_citations(data.get("citations") or [], sources)
            checked = check.citations
            if not checked:
                answer_type = "unverified"
        if answer_type == "not_found" and not text:
            text = NOT_FOUND_TEXT
        return Outcome(
            answer_type,
            text,
            "retrieval",
            standalone_question=plan.standalone_question,
            citations=self._citations_out(principal, chunks, checked),
            sources=sources_out,
            offline=False,
            model_id=result.model_id,
            prompt_version=f"{result.prompt_name}.{result.prompt_version}",
            input_hash=result.input_hash,
        )

    def _citations_out(
        self,
        principal: Principal,
        chunks: list[search_service.RetrievedChunk],
        citations: list[CheckedCitation],
    ) -> list[dict[str, Any]]:
        """Citations with the document, page and a highlight box from the page's words."""
        by_ref = {c.ref: c for c in chunks}
        documents: dict[uuid.UUID, Any] = {}
        out = []
        with self.db.transaction(principal.db_context()) as conn:
            for citation in citations:
                chunk = by_ref[citation.ref]
                if chunk.document_id not in documents:
                    documents[chunk.document_id] = documents_service.load_extracted(
                        conn, chunk.document_id
                    )
                document = documents[chunk.document_id]
                match = find_quote(document, citation.quote, page_hint=citation.page)
                page = citation.page
                bbox = None
                if match is not None:
                    page = match.page_number
                    size = document.page(page)
                    bbox = {
                        **match.bbox.to_json(),
                        "lines": [b.to_json() for b in match.line_boxes],
                        "pageWidth": round(size.width, 2),
                        "pageHeight": round(size.height, 2),
                    }
                out.append(
                    {
                        "ref": citation.ref,
                        "documentId": str(chunk.document_id),
                        "contractId": str(chunk.contract_id) if chunk.contract_id else None,
                        "invoiceId": str(chunk.invoice_id) if chunk.invoice_id else None,
                        "documentType": chunk.document_type,
                        "title": chunk.title,
                        "filename": chunk.filename,
                        "sectionTitle": chunk.section_title,
                        "page": page,
                        "quote": citation.quote,
                        "bbox": bbox,
                    }
                )
        return out

    # ------------------------------------------------------------------ tools

    def _run_tool(self, principal: Principal, tool: ToolCall) -> Outcome:
        label = TOOL_LABELS[tool.name]
        if not principal_has_permission(principal, TOOL_PERMISSIONS[tool.name]):
            return Outcome(
                "not_allowed",
                f"{label} is not available to your role. Ask Finance or an Admin for these"
                " figures.",
                "tool",
                tool={**tool.to_json(), "label": label, "columns": [], "rows": []},
            )
        today = self.clock.now().date()
        scoped = principal_for_permission(principal, TOOL_PERMISSIONS[tool.name])
        with self.db.transaction(scoped.db_context()) as conn:
            if tool.name == "renewals_in_window":
                content, columns, rows = _renewals(conn, tool, today)
            elif tool.name == "spend_by_vendor":
                content, columns, rows = _spend(conn, tool)
            else:
                fiscal_year = tool.fiscal_year or allocations_service.current_fiscal_year(
                    today, self.settings.fiscal_year_start_month
                )
                content, columns, rows = _department_totals(conn, tool, fiscal_year)
        return Outcome(
            "tool",
            content,
            "tool",
            tool={**tool.to_json(), "label": label, "columns": columns, "rows": rows},
        )


def _money(amount: Decimal, currency: str) -> str:
    return f"{currency} {amount:,.2f}"


def _renewals(
    conn: Connection, tool: ToolCall, today: date
) -> tuple[str, list[str], list[dict[str, Any]]]:
    days = tool.days or 90
    until = today + timedelta(days=days)
    due = sorted(
        (
            (view, view.renewal_date)
            for view in contracts_service.head_terms(conn, today)
            if view.renewal_date is not None and today <= view.renewal_date <= until
        ),
        key=lambda item: (item[1], item[0].title or ""),
    )
    rows = []
    for view, renewal in due:
        notice = (
            renewal - timedelta(days=view.notice_period_days)
            if view.notice_period_days is not None
            else None
        )
        rows.append(
            {
                "contractId": str(view.id),
                "Contract": view.title or "Untitled contract",
                "Vendor": view.vendor_name or "Unknown vendor",
                "Department": view.department_name,
                "Renews or ends": renewal.isoformat(),
                "Notice deadline": notice.isoformat() if notice else "Not stated",
                "Annual value": _money(view.annual_value_amount, view.annual_value_currency)
                if view.annual_value_amount is not None and view.annual_value_currency
                else "Not stated",
            }
        )
    if not rows:
        content = (
            f"No contracts you can see renew or end in the next {days} days"
            f" (until {until.isoformat()})."
        )
    else:
        noun = "contract renews or ends" if len(rows) == 1 else "contracts renew or end"
        content = (
            f"{len(rows)} {noun} in the next {days} days (until {until.isoformat()}). "
            + " ".join(
                f"{r['Contract']} ({r['Vendor']}): {r['Renews or ends']}, notice by"
                f" {r['Notice deadline']}."
                for r in rows[:5]
            )
        )
    columns = [
        "Contract",
        "Vendor",
        "Department",
        "Renews or ends",
        "Notice deadline",
        "Annual value",
    ]
    return content, columns, rows


def _spend(conn: Connection, tool: ToolCall) -> tuple[str, list[str], list[dict[str, Any]]]:
    found = invoices_service.spend_by_vendor(conn, fiscal_year=tool.fiscal_year, vendor=tool.vendor)
    period = f" in {tool.fiscal_year}" if tool.fiscal_year else ""
    rows = [
        {
            "Vendor": s.vendor_name,
            "Invoiced (net)": _money(s.amount, s.currency),
            "Invoices": str(s.invoices),
        }
        for s in found
    ]
    who = f" with {tool.vendor}" if tool.vendor else ""
    if not rows:
        content = f"I found no invoiced spend{who}{period} in your departments."
    elif len(rows) == 1:
        content = (
            f"Invoiced spend{who}{period}: {rows[0]['Invoiced (net)']} net of VAT and credit"
            f" notes, across {rows[0]['Invoices']} invoices ({rows[0]['Vendor']})."
        )
    else:
        content = (
            f"Invoiced spend by vendor{who}{period}, net of VAT and credit notes: "
            + "; ".join(f"{r['Vendor']} {r['Invoiced (net)']}" for r in rows[:8])
            + "."
        )
    return content, ["Vendor", "Invoiced (net)", "Invoices"], rows


def _department_totals(
    conn: Connection, tool: ToolCall, fiscal_year: str
) -> tuple[str, list[str], list[dict[str, Any]]]:
    burn = allocations_service.burn_by_department(conn, fiscal_year)
    if tool.department_code:
        burn = [b for b in burn if b.department_code == tool.department_code]
    rows = [
        {
            "Department": b.department_name,
            "Budget": _money(b.budget, b.currency),
            "Spent": _money(b.spent, b.currency),
            "Remaining": _money(b.remaining, b.currency),
        }
        for b in burn
    ]
    if not rows:
        content = f"There is no active budget for {fiscal_year} in your departments."
    else:
        content = (
            f"Budget totals for {fiscal_year}: "
            + "; ".join(
                f"{r['Department']} budget {r['Budget']}, spent {r['Spent']}, remaining"
                f" {r['Remaining']}"
                for r in rows
            )
            + "."
        )
    return content, ["Department", "Budget", "Spent", "Remaining"], rows


__all__ = [
    "ANSWER_PROMPT",
    "PLAN_PROMPT",
    "ChatEngine",
    "Conversation",
    "ConversationNotFound",
    "Emit",
    "Message",
    "archive_conversation",
    "check_question",
    "conversation_messages",
    "create_conversation",
    "get_conversation",
    "list_conversations",
    "rename_conversation",
]
