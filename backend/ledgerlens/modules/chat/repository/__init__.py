"""SQL for chat conversations and messages. Rows are visible only to their owner (RLS)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from ledgerlens.core.db import dumps
from ledgerlens.core.ids import new_id

CONVERSATION_COLUMNS = (
    "id, user_id, title, message_count, last_message_at, created_at, updated_at, row_version"
)
MESSAGE_COLUMNS = (
    "id, conversation_id, user_id, role, content, status, answer_type, route,"
    " standalone_question, tool, citations, sources, offline, model_id, prompt_version,"
    " input_hash, error_code, latency_ms, created_at"
)


def insert_conversation(
    conn: Connection, user_id: uuid.UUID, title: str, now: datetime
) -> uuid.UUID:
    conversation_id = new_id()
    conn.execute(
        text(
            "INSERT INTO chat_conversations (id, user_id, title, created_at, updated_at,"
            " created_by, updated_by) VALUES (:id, :user, :title, :now, :now, :user, :user)"
        ),
        {"id": conversation_id, "user": user_id, "title": title, "now": now},
    )
    return conversation_id


def get_conversation(
    conn: Connection, conversation_id: uuid.UUID, user_id: uuid.UUID, *, lock: bool = False
) -> RowMapping | None:
    return (
        conn.execute(
            text(
                f"SELECT {CONVERSATION_COLUMNS} FROM chat_conversations"  # noqa: S608
                " WHERE id = :id AND user_id = :user AND archived_at IS NULL"
                + (" FOR UPDATE" if lock else "")
            ),
            {"id": conversation_id, "user": user_id},
        )
        .mappings()
        .first()
    )


def list_conversations(
    conn: Connection,
    user_id: uuid.UUID,
    *,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    where = ["user_id = :user", "archived_at IS NULL"]
    params: dict[str, Any] = {"user": user_id, "limit": limit}
    if after:
        where.append("(updated_at::text, id) < (:after_key, :after_id)")
        params["after_key"], params["after_id"] = after
    return list(
        conn.execute(
            text(
                f"SELECT {CONVERSATION_COLUMNS}, updated_at::text AS sort_key"  # noqa: S608
                f" FROM chat_conversations WHERE {' AND '.join(where)}"
                " ORDER BY updated_at::text DESC, id DESC LIMIT :limit"
            ),
            params,
        )
        .mappings()
        .all()
    )


def update_conversation(
    conn: Connection,
    conversation_id: uuid.UUID,
    *,
    now: datetime,
    title: str | None = None,
    add_messages: int = 0,
    archived_by: uuid.UUID | None = None,
) -> None:
    conn.execute(
        text(
            "UPDATE chat_conversations SET title = coalesce(:title, title),"
            " message_count = message_count + :add,"
            " last_message_at = CASE WHEN :add > 0 THEN :now ELSE last_message_at END,"
            " archived_at = CASE WHEN CAST(:archived_by AS uuid) IS NOT NULL THEN :now"
            " ELSE archived_at END, archived_by = coalesce(CAST(:archived_by AS uuid),"
            " archived_by), updated_at = :now, row_version = row_version + 1 WHERE id = :id"
        ),
        {
            "id": conversation_id,
            "title": title,
            "add": add_messages,
            "now": now,
            "archived_by": archived_by,
        },
    )


def insert_message(conn: Connection, values: dict[str, Any], now: datetime) -> uuid.UUID:
    message_id = new_id()
    row = {
        "answer_type": None,
        "route": None,
        "standalone_question": None,
        "tool": None,
        "citations": [],
        "sources": [],
        "offline": False,
        "model_id": None,
        "prompt_version": None,
        "input_hash": None,
        "error_code": None,
        "latency_ms": None,
        **values,
    }
    conn.execute(
        text(
            "INSERT INTO chat_messages (id, conversation_id, user_id, role, content, status,"
            " answer_type, route, standalone_question, tool, citations, sources, offline,"
            " model_id, prompt_version, input_hash, error_code, latency_ms, created_at,"
            " updated_at, created_by, updated_by)"
            " VALUES (:id, :conversation_id, :user_id, :role, :content, :status, :answer_type,"
            " :route, :standalone_question, CAST(:tool AS jsonb), CAST(:citations AS jsonb),"
            " CAST(:sources AS jsonb), :offline, :model_id, :prompt_version, :input_hash,"
            " :error_code, :latency_ms, :now, :now, :user_id, :user_id)"
        ),
        {
            **row,
            "id": message_id,
            "tool": dumps(row["tool"]) if row["tool"] is not None else None,
            "citations": dumps(row["citations"]),
            "sources": dumps(row["sources"]),
            "now": now,
        },
    )
    return message_id


def get_message(conn: Connection, message_id: uuid.UUID) -> RowMapping | None:
    return (
        conn.execute(
            text(f"SELECT {MESSAGE_COLUMNS} FROM chat_messages WHERE id = :id"),  # noqa: S608
            {"id": message_id},
        )
        .mappings()
        .first()
    )


def messages(conn: Connection, conversation_id: uuid.UUID, limit: int = 500) -> list[RowMapping]:
    return list(
        conn.execute(
            text(
                f"SELECT {MESSAGE_COLUMNS} FROM chat_messages"  # noqa: S608
                " WHERE conversation_id = :id ORDER BY created_at, id LIMIT :limit"
            ),
            {"id": conversation_id, "limit": limit},
        )
        .mappings()
        .all()
    )


def recent_messages(conn: Connection, conversation_id: uuid.UUID, limit: int) -> list[RowMapping]:
    rows = (
        conn.execute(
            text(
                f"SELECT {MESSAGE_COLUMNS} FROM chat_messages"  # noqa: S608
                " WHERE conversation_id = :id AND status = 'complete'"
                " ORDER BY created_at DESC, id DESC LIMIT :limit"
            ),
            {"id": conversation_id, "limit": limit},
        )
        .mappings()
        .all()
    )
    return list(reversed(rows))
