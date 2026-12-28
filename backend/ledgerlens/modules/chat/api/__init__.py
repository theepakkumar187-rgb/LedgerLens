"""Chat API: conversations and answers streamed with Server-Sent Events.

`POST /api/v1/chat/conversations/{id}/messages` answers with `text/event-stream`:

    event: message  data: the stored user message (MessageOut)
    event: status   data: {"stage": "planning" | "querying" | "retrieving" | "answering", ...}
    event: delta    data: {"text": "..."}  a piece of the answer as it is written
    event: done     data: the stored assistant message (MessageOut) with checked citations
    event: error    data: Problem Details, when the answer could not be stored

Problems found before streaming starts (unknown conversation, empty question, per-user rate
limit or daily spend cap: 429 with Retry-After) are returned as Problem Details. The web app
reads the stream with fetch (EventSource cannot send the Authorization header).
"""

from __future__ import annotations

import json
import queue
import threading
import uuid
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import Field

from ledgerlens.ai.embeddings import Embedder, Reranker, build_embedder, build_reranker
from ledgerlens.ai.model_client import build_model_client
from ledgerlens.core.auth.principal import Principal
from ledgerlens.core.authz import require_permission
from ledgerlens.core.db import Database
from ledgerlens.core.errors import AppError
from ledgerlens.core.logging import get_logger
from ledgerlens.core.web import (
    MAX_PAGE_LIMIT,
    ApiModel,
    UoW,
    check_if_match,
    decode_position,
    encode_position,
)
from ledgerlens.modules.chat import service as chat

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])
log = get_logger("chat.api")

SSE_HEARTBEAT_SECONDS = 15.0


class ConversationOut(ApiModel):
    id: uuid.UUID
    title: str
    message_count: int
    last_message_at: datetime | None
    created_at: datetime
    updated_at: datetime
    etag: str


class ConversationList(ApiModel):
    items: list[ConversationOut]
    next_cursor: str | None


class ConversationCreate(ApiModel):
    title: str | None = Field(default=None, max_length=200)


class ConversationUpdate(ApiModel):
    title: str = Field(min_length=1, max_length=200)


class BoxOut(ApiModel):
    x0: float
    top: float
    x1: float
    bottom: float


class CitationBoxOut(BoxOut):
    lines: list[BoxOut] = Field(default_factory=list)
    page_width: float | None = None
    page_height: float | None = None


class CitationOut(ApiModel):
    ref: str = Field(description="The source marker used in the answer text, for example S1")
    document_id: uuid.UUID
    contract_id: uuid.UUID | None
    invoice_id: uuid.UUID | None
    document_type: str
    title: str | None
    filename: str
    section_title: str | None
    page: int
    quote: str
    bbox: CitationBoxOut | None


class SourceOut(ApiModel):
    ref: str
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    contract_id: uuid.UUID | None
    invoice_id: uuid.UUID | None
    document_type: str
    title: str | None
    filename: str
    section_title: str | None
    page_start: int
    page_end: int


class ToolResultOut(ApiModel):
    name: str
    label: str
    args: dict[str, Any]
    columns: list[str]
    rows: list[dict[str, Any]]


class MessageOut(ApiModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    role: str = Field(description="user or assistant")
    content: str
    status: str = Field(description="complete or failed")
    answer_type: str | None = Field(
        description="answered, not_found, clarify, tool, not_allowed, unverified or error"
    )
    route: str | None
    standalone_question: str | None
    tool: ToolResultOut | None
    citations: list[CitationOut]
    sources: list[SourceOut]
    offline: bool = Field(description="Answered without a model (extractive offline answer)")
    model_id: str | None
    prompt_version: str | None
    error_code: str | None
    latency_ms: int | None
    created_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]


class MessageCreate(ApiModel):
    content: str = Field(min_length=1, max_length=4000)


def _conversation_out(c: chat.Conversation) -> ConversationOut:
    return ConversationOut(
        id=c.id,
        title=c.title,
        message_count=c.message_count,
        last_message_at=c.last_message_at,
        created_at=c.created_at,
        updated_at=c.updated_at,
        etag=c.etag,
    )


def message_out(m: chat.Message) -> MessageOut:
    return MessageOut(
        id=m.id,
        conversation_id=m.conversation_id,
        role=m.role,
        content=m.content,
        status=m.status,
        answer_type=m.answer_type,
        route=m.route,
        standalone_question=m.standalone_question,
        tool=ToolResultOut.model_validate(m.tool) if m.tool else None,
        citations=[CitationOut.model_validate(c) for c in m.citations],
        sources=[SourceOut.model_validate(s) for s in m.sources],
        offline=m.offline,
        model_id=m.model_id,
        prompt_version=m.prompt_version,
        error_code=m.error_code,
        latency_ms=m.latency_ms,
        created_at=m.created_at,
    )


@router.get(
    "/conversations",
    dependencies=[require_permission("chat:use")],
    summary="Your conversations, most recent first",
)
def list_conversations(
    uow: UoW,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> ConversationList:
    items, nxt = chat.list_conversations(
        uow.conn, uow.principal, after=decode_position(cursor), limit=limit
    )
    return ConversationList(
        items=[_conversation_out(c) for c in items], next_cursor=encode_position(nxt)
    )


@router.post(
    "/conversations",
    status_code=201,
    dependencies=[require_permission("chat:use")],
    summary="Start a conversation",
)
def create_conversation(body: ConversationCreate, uow: UoW, response: Response) -> ConversationOut:
    conversation = chat.create_conversation(uow, body.title)
    response.headers["Location"] = f"/api/v1/chat/conversations/{conversation.id}"
    response.headers["ETag"] = conversation.etag
    return _conversation_out(conversation)


@router.get(
    "/conversations/{conversation_id}",
    dependencies=[require_permission("chat:use")],
    summary="A conversation with its messages",
)
def get_conversation(
    conversation_id: uuid.UUID, uow: UoW, response: Response
) -> ConversationDetail:
    conversation = chat.get_conversation(uow.conn, uow.principal, conversation_id)
    messages = chat.conversation_messages(uow.conn, uow.principal, conversation_id)
    response.headers["ETag"] = conversation.etag
    return ConversationDetail(
        **_conversation_out(conversation).model_dump(),
        messages=[message_out(m) for m in messages],
    )


@router.patch(
    "/conversations/{conversation_id}",
    dependencies=[require_permission("chat:use")],
    summary="Rename a conversation (If-Match required)",
    responses={412: {"description": "Changed elsewhere"}, 428: {"description": "If-Match missing"}},
)
def rename_conversation(
    conversation_id: uuid.UUID,
    body: ConversationUpdate,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> ConversationOut:
    current = chat.get_conversation(uow.conn, uow.principal, conversation_id)
    check_if_match(if_match, current.etag)
    conversation = chat.rename_conversation(uow, conversation_id, body.title)
    response.headers["ETag"] = conversation.etag
    return _conversation_out(conversation)


@router.delete(
    "/conversations/{conversation_id}",
    status_code=204,
    dependencies=[require_permission("chat:use")],
    summary="Archive a conversation (it no longer appears in your list)",
)
def archive_conversation(conversation_id: uuid.UUID, uow: UoW) -> Response:
    chat.archive_conversation(uow, conversation_id)
    return Response(status_code=204)


def _engine(request: Request) -> chat.ChatEngine:
    state = request.app.state
    settings = state.settings
    embedder: Embedder | None = getattr(state, "embedder", None)
    if embedder is None:
        embedder = build_embedder(settings)
        state.embedder = embedder
    reranker: Reranker | None = getattr(state, "reranker", None)
    if reranker is None:
        reranker = build_reranker(settings)
        state.reranker = reranker
    db: Database = state.db
    # Built once per app: the ModelClient holds the provider HTTP client (connection pool).
    client = getattr(state, "chat_model_client", None)
    if client is None:
        client = build_model_client(settings, db=db)
        state.chat_model_client = client
    return chat.ChatEngine(db, settings, client, embedder, reranker)


def _payload(value: Any) -> Any:
    if isinstance(value, chat.Message):
        return message_out(value).model_dump(mode="json", by_alias=True)
    return value


def _problem(exc: AppError, request_id: str | None) -> dict[str, Any]:
    return {
        "type": "about:blank",
        "title": exc.title,
        "status": exc.status,
        "detail": str(exc) or exc.title,
        "code": exc.code,
        "requestId": request_id,
    }


def _events(
    engine: chat.ChatEngine,
    principal: Principal,
    conversation_id: uuid.UUID,
    question: str,
    request_id: str | None,
) -> Iterator[str]:
    events: queue.Queue[tuple[str, Any] | None] = queue.Queue()

    def emit(event: str, payload: Any) -> None:
        events.put((event, payload))

    def run() -> None:
        try:
            message = engine.ask(
                principal, conversation_id, question, emit=emit, request_id=request_id
            )
            events.put(("done", message))
        except AppError as exc:
            events.put(("error", _problem(exc, request_id)))
        except Exception as exc:
            log.exception("chat_stream_failed", error_type=type(exc).__name__)
            events.put(
                (
                    "error",
                    _problem(
                        AppError("The answer could not be stored.", code="chat.failed"), request_id
                    ),
                )
            )
        finally:
            events.put(None)

    # The answer is produced in its own thread, so it is stored even if the client goes away.
    threading.Thread(target=run, name="chat-answer", daemon=True).start()
    sequence = 0
    while True:
        try:
            item = events.get(timeout=SSE_HEARTBEAT_SECONDS)
        except queue.Empty:
            yield ": keepalive\n\n"
            continue
        if item is None:
            return
        event, payload = item
        sequence += 1
        data = json.dumps(_payload(payload), ensure_ascii=False)
        yield f"id: {sequence}\nevent: {event}\ndata: {data}\n\n"


@router.post(
    "/conversations/{conversation_id}/messages",
    summary="Ask a question; the answer streams as Server-Sent Events",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "SSE stream: message, status, delta, done (or error) events",
        },
        404: {"description": "Conversation not found"},
        429: {"description": "Per-user chat rate limit or daily AI spend cap (Retry-After)"},
    },
)
def post_message(
    conversation_id: uuid.UUID,
    body: MessageCreate,
    request: Request,
    principal: Annotated[Principal, require_permission("chat:use")],
) -> StreamingResponse:
    settings = request.app.state.settings
    question = chat.check_question(settings, body.content)
    db: Database = request.app.state.db
    with db.transaction(principal.db_context()) as conn:
        chat.get_conversation(conn, principal, conversation_id)
    limiter = request.app.state.rate_limiter
    limiter.hit(f"chat:{principal.user_id}", settings.chat_rate_limit_per_min, 60)
    engine = _engine(request)
    engine.model_client.ensure_within_spend_cap()
    request_id = getattr(request.state, "request_id", None)
    return StreamingResponse(
        _events(engine, principal, conversation_id, question, request_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
