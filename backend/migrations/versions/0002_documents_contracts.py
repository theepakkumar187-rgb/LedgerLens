"""Documents and contracts: uploaded documents with page text and coordinates, pipeline runs,
contract versions with field provenance, clauses and the append-only field edit history.

Pipeline step state reuses `pipeline_steps` from 0001. Every table holding department data has
row-level security by department.

Revision ID: 0002_documents_contracts
Revises: 0001_base
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from ledgerlens.core.config import get_settings
from ledgerlens.core.rls import department_rls_statements
from ledgerlens.core.schema import append_only_statements, common_columns, grant_statements, ident

revision: str = "0002_documents_contracts"
down_revision: str | None = "0001_base"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = pg.UUID(as_uuid=True)
TS = sa.TIMESTAMP(timezone=True)
JSONB = pg.JSONB()

NEXT_RENEWAL_SQL = """
CREATE OR REPLACE FUNCTION contract_next_renewal(
  end_date date, auto_renew boolean, term_months integer, today date
) RETURNS date LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE
  d date := end_date;
  i integer := 0;
BEGIN
  IF end_date IS NULL THEN
    RETURN NULL;
  END IF;
  IF NOT coalesce(auto_renew, false) OR coalesce(term_months, 0) <= 0 THEN
    RETURN end_date;
  END IF;
  -- Roll the term forward from the original end date (no month-end drift), at most 50 years.
  WHILE d < today AND i < 600 LOOP
    i := i + 1;
    d := (end_date + make_interval(months => term_months * i))::date;
  END LOOP;
  RETURN d;
END
$$;
"""

DEPARTMENT_TABLES = (
    "documents",
    "document_pages",
    "pipeline_runs",
    "contracts",
    "contract_fields",
    "contract_clauses",
    "field_edits",
)


def _exec(statements: list[str]) -> None:
    for statement in statements:
        op.execute(statement)


def _department() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("department_id", UUID, sa.ForeignKey("departments.id"), nullable=False)


def upgrade() -> None:
    role = get_settings().app_db_user
    op.execute(NEXT_RENEWAL_SQL)
    op.execute(
        "GRANT EXECUTE ON FUNCTION contract_next_renewal(date, boolean, integer, date)"
        f" TO {ident(role)}"
    )

    # ------------------------------------------------------------ documents
    op.create_table(
        "documents",
        *common_columns(),
        _department(),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("pdf_storage_key", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("document_type", sa.Text(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("has_text_layer", sa.Boolean(), nullable=True),
        sa.Column("ocr_status", sa.Text(), nullable=True),
        sa.Column("scan_status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("near_duplicate_of", UUID, sa.ForeignKey("documents.id"), nullable=True),
        sa.Column("near_duplicate_score", sa.Numeric(5, 4), nullable=True),
        sa.Column("shingle_sketch", pg.ARRAY(sa.BigInteger()), nullable=True),
        sa.Column("sections", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("flags", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("classification", JSONB, nullable=True),
        sa.Column("uploaded_by", UUID, nullable=True),
        sa.Column("job_id", UUID, nullable=True),
        sa.Column("processed_at", TS, nullable=True),
        sa.Column("archived_at", TS, nullable=True),
        sa.Column("archived_by", UUID, nullable=True),
        sa.CheckConstraint(
            "status IN ('received', 'processing', 'processed', 'needs_review', 'rejected',"
            " 'failed')",
            name="ck_documents_status",
        ),
        sa.CheckConstraint(
            "scan_status IN ('pending', 'clean', 'infected', 'not_scanned')",
            name="ck_documents_scan_status",
        ),
        sa.CheckConstraint("source IN ('upload', 'seed', 'connector')", name="ck_documents_source"),
    )
    op.create_index(
        "uq_documents_department_sha256",
        "documents",
        ["department_id", "sha256"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index("ix_documents_created_at", "documents", ["created_at"])
    op.create_index("ix_documents_uploaded_by", "documents", ["uploaded_by", "created_at"])

    op.create_table(
        "document_pages",
        *common_columns(),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id"), nullable=False),
        _department(),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("width", sa.Float(), nullable=False),
        sa.Column("height", sa.Float(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("words", JSONB, nullable=False),
        sa.Column("has_text_layer", sa.Boolean(), nullable=False),
        sa.Column("ocr_status", sa.Text(), nullable=False),
        sa.Column("ocr_confidence", sa.Float(), nullable=True),
        sa.UniqueConstraint("document_id", "page_number", name="uq_document_pages_page"),
    )

    op.create_table(
        "pipeline_runs",
        *common_columns(),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id"), nullable=False),
        _department(),
        sa.Column("job_id", UUID, nullable=True),
        sa.Column("pipeline_key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("current_step", sa.Text(), nullable=True),
        sa.Column("steps", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("finished_at", TS, nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')", name="ck_pipeline_runs_status"
        ),
    )
    op.create_index("ix_pipeline_runs_document", "pipeline_runs", ["document_id", "started_at"])

    # ------------------------------------------------------------ contracts
    op.create_table(
        "contracts",
        *common_columns(),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id"), nullable=False, unique=True),
        _department(),
        sa.Column("family_id", UUID, nullable=False),
        sa.Column("family_key", sa.Text(), nullable=False),
        sa.Column("parent_id", UUID, sa.ForeignKey("contracts.id"), nullable=True),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("is_head", sa.Boolean(), nullable=False),
        sa.Column("extraction_schema_version", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        # Effective values as of this version (precedence applied across the family).
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("contract_number", sa.Text(), nullable=True),
        sa.Column("contract_type", sa.Text(), nullable=True),
        sa.Column("document_kind", sa.Text(), nullable=True),
        sa.Column("vendor_name", sa.Text(), nullable=True),
        sa.Column("customer_name", sa.Text(), nullable=True),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("auto_renew", sa.Boolean(), nullable=True),
        sa.Column("renewal_term_months", sa.Integer(), nullable=True),
        sa.Column("notice_period_days", sa.Integer(), nullable=True),
        sa.Column("annual_value_amount", sa.Numeric(19, 4), nullable=True),
        sa.Column("annual_value_currency", sa.CHAR(3), nullable=True),
        sa.Column("payment_terms_days", sa.Integer(), nullable=True),
        sa.Column("governing_law", sa.Text(), nullable=True),
        sa.Column("min_confidence", sa.Numeric(5, 4), nullable=True),
        sa.Column("review_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("model_id", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("input_hash", sa.Text(), nullable=True),
        sa.Column("archived_at", TS, nullable=True),
        sa.Column("archived_by", UUID, nullable=True),
        sa.CheckConstraint(
            "status IN ('in_review', 'ready', 'superseded')", name="ck_contracts_status"
        ),
        sa.UniqueConstraint("family_id", "version_no", name="uq_contracts_family_version"),
    )
    op.create_index("ix_contracts_family", "contracts", ["family_id", "version_no"])
    op.create_index(
        "ix_contracts_head",
        "contracts",
        ["department_id", "id"],
        postgresql_where=sa.text("is_head AND archived_at IS NULL"),
    )
    op.create_index("ix_contracts_family_key", "contracts", ["department_id", "family_key"])

    op.create_table(
        "contract_fields",
        *common_columns(),
        sa.Column("contract_id", UUID, sa.ForeignKey("contracts.id"), nullable=False),
        _department(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("value_type", sa.Text(), nullable=False),
        sa.Column("value", JSONB, nullable=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("bbox", JSONB, nullable=True),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
        sa.Column("confidence_factors", JSONB, nullable=False),
        sa.Column("model_id", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("input_hash", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("review_reasons", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        # What the model proposed before verification, shown to reviewers.
        sa.Column("proposed_value", JSONB, nullable=True),
        sa.Column("proposed_page", sa.Integer(), nullable=True),
        sa.Column("proposed_quote", sa.Text(), nullable=True),
        sa.CheckConstraint("source IN ('ai', 'manual')", name="ck_contract_fields_source"),
        sa.CheckConstraint(
            "status IN ('verified', 'needs_review', 'not_found', 'edited', 'confirmed')",
            name="ck_contract_fields_status",
        ),
        sa.UniqueConstraint("contract_id", "name", name="uq_contract_fields_name"),
    )
    op.create_index(
        "ix_contract_fields_review",
        "contract_fields",
        ["confidence", "id"],
        postgresql_where=sa.text("status = 'needs_review'"),
    )

    op.create_table(
        "contract_clauses",
        *common_columns(),
        sa.Column("contract_id", UUID, sa.ForeignKey("contracts.id"), nullable=False),
        _department(),
        sa.Column("clause_type", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("bbox", JSONB, nullable=True),
        sa.Column("verified", sa.Boolean(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
    )
    op.create_index("ix_contract_clauses_contract", "contract_clauses", ["contract_id"])

    op.create_table(
        "field_edits",
        *common_columns(),
        sa.Column("field_id", UUID, sa.ForeignKey("contract_fields.id"), nullable=False),
        sa.Column("contract_id", UUID, sa.ForeignKey("contracts.id"), nullable=False),
        _department(),
        sa.Column("field_name", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("before_value", JSONB, nullable=True),
        sa.Column("after_value", JSONB, nullable=True),
        sa.Column("before_status", sa.Text(), nullable=False),
        sa.Column("after_status", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("edited_by", UUID, nullable=True),
        sa.Column("edited_at", TS, nullable=False),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.CheckConstraint("action IN ('edit', 'confirm')", name="ck_field_edits_action"),
    )
    op.create_index("ix_field_edits_contract", "field_edits", ["contract_id", "edited_at"])

    # ------------------------------------------------------------ security
    for table in DEPARTMENT_TABLES:
        _exec(department_rls_statements(table))
    for table in DEPARTMENT_TABLES[:-1]:
        _exec(grant_statements(table, ["SELECT", "INSERT", "UPDATE"], role))
    _exec(append_only_statements("field_edits", role))


def downgrade() -> None:
    for table in reversed(DEPARTMENT_TABLES):
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS contract_next_renewal(date, boolean, integer, date)")
