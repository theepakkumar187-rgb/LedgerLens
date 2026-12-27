"""Application settings loaded from environment variables (and `.env` locally)."""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://ledgerlens:ledgerlens@localhost:5432/ledgerlens"

    model_provider: Literal["anthropic", "recorded"] = "recorded"
    anthropic_api_key: SecretStr | None = None
    anthropic_model_fast: str = "claude-haiku-4-5-20251001"
    anthropic_model_strong: str = "claude-sonnet-4-5-20250929"

    embeddings_provider: Literal["voyage", "local", "hash"] = "hash"
    embeddings_dimensions: int = 1024

    llm_daily_spend_cap: float = 20.0
    chat_rate_limit_per_min: int = 20


@lru_cache
def get_settings() -> Settings:
    return Settings()
