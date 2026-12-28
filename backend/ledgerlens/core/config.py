"""Application settings loaded from environment variables (and `.env` locally).

Relative paths in settings (recordings, mapping files, keys) are resolved against the repository
root, so the same `.env` works whether a command runs from the root or from `backend/`.
"""

import os
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = REPO_ROOT / "backend"


def _env_files() -> tuple[str, ...]:
    candidates = [REPO_ROOT / ".env", Path(".env")]
    return tuple(str(p) for p in candidates if p.is_file() and os.access(p, os.R_OK))


def resolve_path(value: str | Path) -> Path:
    """Resolve a configured path: absolute stays, relative is taken from the repo root."""
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_env_files(), env_file_encoding="utf-8", extra="ignore"
    )

    # Fails closed: without APP_ENV the process runs as production, where the mock OIDC provider,
    # seeds and the e2e reset refuse to run. .env.example sets APP_ENV=local for development.
    app_env: Literal["local", "test", "staging", "production"] = "production"
    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "json"
    api_base_url: str = "http://localhost:8000"
    web_base_url: str = "http://localhost:5173"
    # Comma-separated allow list.
    cors_allowed_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5180,http://127.0.0.1:5180"
    )

    # Owner / migration connection. The API and worker connect as the app role below.
    database_url: str = "postgresql+psycopg://ledgerlens:ledgerlens@localhost:5432/ledgerlens"
    app_db_user: str = "ledgerlens_app"
    app_db_password: SecretStr = SecretStr("ledgerlens_app")
    # Optional explicit app URL; when empty it is derived from database_url and app_db_*.
    app_database_url: str | None = None
    db_pool_size: int = 10

    # Identity
    oidc_provider: Literal["mock", "entra", "generic"] = "mock"
    oidc_issuer: str = "http://localhost:8000/mock-oidc"
    oidc_client_id: str = "ledgerlens-web"
    oidc_audience: str = "ledgerlens-api"
    oidc_jwks_url: str | None = None
    oidc_group_mapping_file: str | None = None
    # Mock provider signing key (PEM). Created on first start; empty means an in-memory key.
    oidc_mock_key_file: str | None = ".local/mock-oidc/signing-key.pem"
    oidc_token_ttl_seconds: int = 3600

    # API guardrails
    api_rate_limit_per_min: int = 600
    chat_rate_limit_per_min: int = 20
    idempotency_ttl_hours: int = 24

    # AI
    # auto = anthropic when ANTHROPIC_API_KEY is set, otherwise recorded.
    model_provider: Literal["auto", "anthropic", "recorded", "fake"] = "auto"
    anthropic_api_key: SecretStr | None = None
    anthropic_model_fast: str = "claude-haiku-4-5-20251001"
    anthropic_model_strong: str = "claude-sonnet-4-5-20250929"
    anthropic_timeout_seconds: float = 120.0
    anthropic_max_attempts: int = 4
    model_recordings_path: str = "backend/tests/fixtures/recordings"
    record_mode: bool = False
    llm_daily_spend_cap: Decimal = Decimal("20")

    # auto = voyage when VOYAGE_API_KEY is set, otherwise the offline hash embedder / no rerank.
    embeddings_provider: Literal["auto", "voyage", "local", "hash"] = "auto"
    embeddings_dimensions: int = 1024
    voyage_api_key: SecretStr | None = None
    voyage_embed_model: str = "voyage-3"
    voyage_rerank_model: str = "rerank-2"
    rerank_provider: Literal["auto", "none", "voyage", "local"] = "auto"

    # Search and chat
    search_max_results: int = 200
    # Hybrid retrieval for chat: candidates per leg, chunks after rerank (8 to 12).
    chat_candidates_per_leg: int = Field(default=40, ge=5, le=200)
    chat_context_chunks: int = Field(default=10, ge=8, le=12)
    chat_history_messages: int = Field(default=6, ge=0, le=20)
    chat_max_question_chars: int = 2000

    # Long documents (path C): above long_document_chars the contract is split into parts;
    # above long_document_approval_pages an Admin approves the cost estimate first.
    long_document_chars: int = 150_000
    long_document_part_chars: int = 40_000
    long_document_approval_pages: int = 150

    # Documents: object store, upload limits and optional local tools
    # local = filesystem under object_store_local_path; s3 = S3 or MinIO (docker-compose).
    object_store_backend: Literal["local", "s3"] = "local"
    object_store_local_path: str = ".local/objects"
    object_store_endpoint: str | None = None
    object_store_bucket: str = "ledgerlens-documents"
    object_store_access_key: SecretStr | None = None
    object_store_secret_key: SecretStr | None = None
    object_store_region: str = "us-east-1"
    upload_max_bytes: int = 50 * 1024 * 1024
    upload_max_pages: int = 500
    # auto = ClamAV (clamdscan/clamscan) when installed, otherwise documents are flagged unscanned.
    virus_scanner: Literal["auto", "clamav", "none"] = "auto"
    # LibreOffice (soffice) converts DOCX/XLSX to PDF when installed; otherwise they are flagged.
    libreoffice_binary: str | None = None
    # Characters of document text sent to the extraction prompt (longer documents are cut and
    # flagged; long-document handling arrives with search and chat).
    extraction_max_chars: int = 150_000

    # Finance: fiscal years are named after the calendar year they end in (start month 4 means
    # FY2027 runs from 1 April 2026 to 31 March 2027).
    fiscal_year_start_month: int = Field(default=4, ge=1, le=12)
    # Allocations at or above this computed confidence, within budget, post without a person.
    allocation_auto_confirm_threshold: Decimal = Decimal("0.90")
    bulk_max_items: int = 500
    # Bulk requests running at the same time per API process (429 above it).
    bulk_max_concurrent: int = 2

    # Alerts and notifications
    alerts_max_rules: int = 25
    holiday_calendar: str = "GB"
    # file writes .eml files (local default), smtp sends to Mailpit or a relay, log only logs ids.
    mail_backend: Literal["file", "smtp", "log"] = "file"
    mail_file_path: str = ".local/mail"
    mail_smtp_host: str = "localhost"
    mail_smtp_port: int = 1025
    mail_from: str = "ledgerlens@example.com"
    # Teams messages are only logged; a Teams webhook sender is not built yet.
    teams_backend: Literal["log"] = "log"

    # Connectors. The SharePoint/OneDrive, mailbox, ManageEngine and PPM connectors replay the
    # fixture files in connector_fixtures_path until real credentials exist; the drop-folder
    # connector reads PDFs from a folder per connector under connector_drop_folder_path.
    connector_fixtures_path: str = "samples/connectors"
    # Files the fixtures refer to (the generated samples, `make samples`).
    connector_fixture_files_path: str = "samples/out"
    connector_drop_folder_path: str = ".local/drop-folder"
    # Seconds to wait when a source answers 429 without a Retry-After header.
    connector_default_retry_after_seconds: int = 60
    # Pages listed per sync run (guards against a source that never stops paging).
    connector_max_pages_per_run: int = 200

    # Retention: at most this many rules (one per document type).
    retention_max_rules: int = 10

    # Worker
    worker_poll_interval_seconds: float = 1.0
    worker_lease_seconds: int = 300
    scheduler_tick_seconds: float = 30.0

    # Observability
    otel_exporter_otlp_endpoint: str | None = None
    otel_service_name: str = "ledgerlens-api"

    feature_flags: dict[str, bool] = Field(default_factory=dict)

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]

    @property
    def effective_app_database_url(self) -> str:
        if self.app_database_url:
            return self.app_database_url
        url = make_url(self.database_url).set(
            username=self.app_db_user, password=self.app_db_password.get_secret_value()
        )
        return url.render_as_string(hide_password=False)

    @property
    def effective_model_provider(self) -> Literal["anthropic", "recorded", "fake"]:
        if self.model_provider == "auto":
            key = self.anthropic_api_key.get_secret_value() if self.anthropic_api_key else ""
            return "anthropic" if key.strip() else "recorded"
        return self.model_provider

    def _voyage_key(self) -> str:
        return self.voyage_api_key.get_secret_value().strip() if self.voyage_api_key else ""

    @property
    def effective_embeddings_provider(self) -> Literal["voyage", "local", "hash"]:
        if self.embeddings_provider == "auto":
            return "voyage" if self._voyage_key() else "hash"
        return self.embeddings_provider

    @property
    def effective_rerank_provider(self) -> Literal["none", "voyage", "local"]:
        if self.rerank_provider == "auto":
            return "voyage" if self._voyage_key() else "none"
        return self.rerank_provider

    def flag(self, name: str, default: bool = False) -> bool:
        return self.feature_flags.get(name, default)


@lru_cache
def get_settings() -> Settings:
    return Settings()
