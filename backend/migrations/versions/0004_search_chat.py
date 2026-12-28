"""Search, chat, summaries and long documents.

- `search_documents` (one row per indexed document: metadata used by search filters) and
  `document_chunks` (section-based chunks with a contextual line, an embedding vector(1024) with
  its model, a generated English tsvector and the department access tag).
- `chat_conversations` and `chat_messages`, visible only to the user who owns them (RLS).
- `contract_summaries` with page-cited lines and the faithfulness check result.
- documents: cost estimate and Admin approval for very long documents, and the parent of
  documents split out of a bundle of agreements.

Revision ID: 0004_search_chat
Revises: 0003_finance
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from ledgerlens.core.config import get_settings
from ledgerlens.core.rls import department_rls_statements
from ledgerlens.core.schema import common_columns, grant_statements, ident

revision: str = "0004_search_chat"
down_revision: str | None = "0003_finance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = pg.UUID(as_uuid=True)
TS = sa.TIMESTAMP(timezone=True)
JSONB = pg.JSONB()
EMBEDDING_DIMENSIONS = 1024

OWNER_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION app_is_current_user(owner uuid) RETURNS boolean
LANGUAGE sql STABLE PARALLEL SAFE AS $$
  SELECT owner::text = coalesce(current_setting('app.user_id', true), '')
      OR 'system' = ANY (string_to_array(coalesce(current_setting('app.roles', true), ''), ','))
$$;
"""

DEPARTMENT_TABLES = ("search_documents", "document_chunks", "contract_summaries")
OWNER_TABLES = ("chat_conversations", "chat_messages")


def _exec(statements: list[str]) -> None:
    for statement in statements:
        op.execute(statement)


def _department() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("department_id", UUID, sa.ForeignKey("departments.id"), nullable=False)


def _archive() -> list[sa.Column]:  # type: ignore[type-arg]
    return [sa.Column("archived_at", TS, nullable=True), sa.Column("archived_by", UUID)]


def _owner_rls(table: str) -> list[str]:
    t = ident(table)
    return [
        f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY",
        f"DROP POLICY IF EXISTS {t}_owner ON {t}",
        f"CREATE POLICY {t}_owner ON {t} USING (app_is_current_user(user_id))"
        " WITH CHECK (app_is_current_user(user_id))",
    ]


def upgrade() -> None:
    role = get_settings().app_db_user
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(OWNER_FUNCTION_SQL)
    op.execute(f"GRANT EXECUTE ON FUNCTION app_is_current_user(uuid) TO {ident(role)}")

    # ------------------------------------------------------------ documents (long documents)
    op.add_column("documents", sa.Column("cost_estimate", JSONB, nullable=True))
    op.add_column("documents", sa.Column("cost_approved_by", UUID, nullable=True))
    op.add_column("documents", sa.Column("cost_approved_at", TS, nullable=True))
    op.add_column(
        "documents",
        sa.Column("parent_document_id", UUID, sa.ForeignKey("documents.id"), nullable=True),
    )
    op.add_column("documents", sa.Column("parent_first_page", sa.Integer(), nullable=True))
    op.drop_constraint("ck_documents_status", "documents", type_="check")
    op.create_check_constraint(
        "ck_documents_status",
        "documents",
        "status IN ('received', 'processing', 'processed', 'needs_review', 'rejected',"
        " 'failed', 'awaiting_approval')",
    )
    op.drop_constraint("ck_documents_source", "documents", type_="check")
    op.create_check_constraint(
        "ck_documents_source", "documents", "source IN ('upload', 'seed', 'connector', 'split')"
    )
    op.drop_constraint("ck_pipeline_runs_status", "pipeline_runs", type_="check")
    op.create_check_constraint(
        "ck_pipeline_runs_status",
        "pipeline_runs",
        "status IN ('running', 'succeeded', 'failed', 'waiting')",
    )
    op.create_index(
        "ix_documents_awaiting_approval",
        "documents",
        ["created_at"],
        postgresql_where=sa.text("status = 'awaiting_approval' AND archived_at IS NULL"),
    )

    # ------------------------------------------------------------ search
    op.create_table(
        "search_documents",
        *common_columns(),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id"), nullable=False),
        _department(),
        sa.Column("document_type", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("vendor_name", sa.Text(), nullable=True),
        sa.Column("contract_type", sa.Text(), nullable=True),
        sa.Column("document_date", sa.Date(), nullable=True),
        sa.Column("contract_id", UUID, nullable=True),
        sa.Column("invoice_id", UUID, nullable=True),
        sa.Column("uploaded_at", TS, nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("embed_model", sa.Text(), nullable=False),
        sa.Column("chunker_version", sa.Integer(), nullable=False),
        sa.Column("indexed_at", TS, nullable=False),
        *_archive(),
    )
    op.create_index(
        "uq_search_documents_document",
        "search_documents",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index("ix_search_documents_department", "search_documents", ["department_id"])

    op.create_table(
        "document_chunks",
        *common_columns(),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id"), nullable=False),
        # The access tag: retrieval filters on it in SQL, RLS is the backstop.
        _department(),
        sa.Column("chunk_no", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("section_title", sa.Text(), nullable=True),
        sa.Column("section_kind", sa.Text(), nullable=True),
        sa.Column("page_start", sa.Integer(), nullable=False),
        sa.Column("page_end", sa.Integer(), nullable=False),
        sa.Column("context", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page_spans", JSONB, nullable=False),
        sa.Column("boxes", JSONB, nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("embed_model", sa.Text(), nullable=False),
        sa.Column("embed_dimensions", sa.Integer(), nullable=False),
        *_archive(),
        sa.CheckConstraint("kind IN ('text', 'table')", name="ck_document_chunks_kind"),
    )
    op.execute(f"ALTER TABLE document_chunks ADD COLUMN embedding vector({EMBEDDING_DIMENSIONS})")
    op.execute(
        "ALTER TABLE document_chunks ADD COLUMN tsv tsvector GENERATED ALWAYS AS"
        " (to_tsvector('english', context || ' ' || text)) STORED"
    )
    op.create_index(
        "uq_document_chunks_no",
        "document_chunks",
        ["document_id", "chunk_no"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index("ix_document_chunks_department", "document_chunks", ["department_id"])
    op.create_index("ix_document_chunks_tsv", "document_chunks", ["tsv"], postgresql_using="gin")
    op.execute(
        "CREATE INDEX ix_document_chunks_embedding ON document_chunks"
        " USING hnsw (embedding vector_cosine_ops)"
    )

    # ------------------------------------------------------------ chat
    op.create_table(
        "chat_conversations",
        *common_columns(),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("message_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_message_at", TS, nullable=True),
        *_archive(),
    )
    op.create_index(
        "ix_chat_conversations_user", "chat_conversations", ["user_id", "updated_at", "id"]
    )

    op.create_table(
        "chat_messages",
        *common_columns(),
        sa.Column("conversation_id", UUID, sa.ForeignKey("chat_conversations.id"), nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("answer_type", sa.Text(), nullable=True),
        sa.Column("route", sa.Text(), nullable=True),
        sa.Column("standalone_question", sa.Text(), nullable=True),
        sa.Column("tool", JSONB, nullable=True),
        sa.Column("citations", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("sources", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("offline", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("model_id", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("input_hash", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_chat_messages_role"),
        sa.CheckConstraint("status IN ('complete', 'failed')", name="ck_chat_messages_status"),
    )
    op.create_index(
        "ix_chat_messages_conversation", "chat_messages", ["conversation_id", "created_at", "id"]
    )

    # ------------------------------------------------------------ summaries
    op.create_table(
        "contract_summaries",
        *common_columns(),
        sa.Column("contract_id", UUID, sa.ForeignKey("contracts.id"), nullable=False),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id"), nullable=False),
        _department(),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("sections", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("faithfulness", sa.Numeric(5, 4), nullable=True),
        sa.Column("verified_lines", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("total_lines", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("truncated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("model_id", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("input_hash", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("generated_by", UUID, nullable=True),
        sa.Column("generated_at", TS, nullable=False),
        *_archive(),
        sa.CheckConstraint(
            "status IN ('ready', 'needs_review', 'failed')", name="ck_contract_summaries_status"
        ),
        sa.CheckConstraint("source IN ('model', 'offline')", name="ck_contract_summaries_source"),
    )
    op.create_index(
        "ix_contract_summaries_contract", "contract_summaries", ["contract_id", "generated_at"]
    )

    # ------------------------------------------------------------ security
    for table in DEPARTMENT_TABLES:
        _exec(department_rls_statements(table))
    for table in OWNER_TABLES:
        _exec(_owner_rls(table))
    for table in DEPARTMENT_TABLES + OWNER_TABLES:
        _exec(grant_statements(table, ["SELECT", "INSERT", "UPDATE"], role))


def downgrade() -> None:
    for table in ("contract_summaries", "chat_messages", "chat_conversations"):
        op.drop_table(table)
    op.drop_table("document_chunks")
    op.drop_table("search_documents")
    op.drop_index("ix_documents_awaiting_approval", table_name="documents")
    op.drop_constraint("ck_pipeline_runs_status", "pipeline_runs", type_="check")
    op.create_check_constraint(
        "ck_pipeline_runs_status", "pipeline_runs", "status IN ('running', 'succeeded', 'failed')"
    )
    op.drop_constraint("ck_documents_source", "documents", type_="check")
    op.create_check_constraint(
        "ck_documents_source", "documents", "source IN ('upload', 'seed', 'connector')"
    )
    op.drop_constraint("ck_documents_status", "documents", type_="check")
    op.create_check_constraint(
        "ck_documents_status",
        "documents",
        "status IN ('received', 'processing', 'processed', 'needs_review', 'rejected', 'failed')",
    )
    for column in (
        "parent_first_page",
        "parent_document_id",
        "cost_approved_at",
        "cost_approved_by",
        "cost_estimate",
    ):
        op.drop_column("documents", column)
    op.execute("DROP FUNCTION IF EXISTS app_is_current_user(uuid)")
