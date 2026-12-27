"""Shared fixtures.

Integration and API tests run against the real local Postgres (`make up`) in the
`ledgerlens_test` database (DATABASE_URL_TEST), migrated to head once per session. They connect
as the app role, like the API does, so grants and RLS are exercised.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

# Test configuration wins over any developer .env.
os.environ["APP_ENV"] = "test"
os.environ["OIDC_PROVIDER"] = "mock"
os.environ["OIDC_MOCK_KEY_FILE"] = ""
os.environ["OIDC_GROUP_MAPPING_FILE"] = ""
os.environ["MODEL_PROVIDER"] = "recorded"
os.environ["RECORD_MODE"] = os.environ.get("RECORD_MODE", "0")
os.environ["EMBEDDINGS_PROVIDER"] = "hash"
os.environ["RERANK_PROVIDER"] = "none"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = ""
TEST_DATABASE_URL = os.environ.get(
    "DATABASE_URL_TEST", "postgresql+psycopg://ledgerlens:ledgerlens@127.0.0.1:5432/ledgerlens_test"
)
os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import Engine, create_engine, text  # noqa: E402

from ledgerlens.api.app import create_app  # noqa: E402
from ledgerlens.core.config import BACKEND_ROOT, Settings  # noqa: E402
from ledgerlens.core.db import Database  # noqa: E402
from ledgerlens.devtools.mock_oidc import MockOidcProvider  # noqa: E402

# Tables that hold only test state and can be emptied between sessions. audit_log and
# access_log are append-only (trigger) and are never cleared.
_RESETTABLE = (
    "scheduler_runs",
    "schedules",
    "pipeline_steps",
    "jobs",
    "outbox",
    "idempotency_keys",
    "llm_calls",
)


def make_settings(**overrides: object) -> Settings:
    return Settings(database_url=TEST_DATABASE_URL, **overrides)  # type: ignore[arg-type]


@pytest.fixture(scope="session")
def owner_engine() -> Iterator[Engine]:
    engine = create_engine(TEST_DATABASE_URL, pool_size=2)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # the test DB must be up: fail loudly, never skip silently
        pytest.fail(f"Postgres test database not reachable ({exc}). Run `make up`.")
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def migrated(owner_engine: Engine) -> Engine:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(Path(BACKEND_ROOT) / "migrations"))
    os.environ["LEDGERLENS_MIGRATION_URL"] = TEST_DATABASE_URL
    command.upgrade(config, "head")
    with owner_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(_RESETTABLE)}"))
    return owner_engine


@pytest.fixture(scope="session")
def settings() -> Settings:
    return make_settings()


@pytest.fixture(scope="session")
def app_db(migrated: Engine, settings: Settings) -> Iterator[Database]:
    db = Database(settings.effective_app_database_url, pool_size=5)
    yield db
    db.dispose()


@pytest.fixture(scope="session")
def client(app_db: Database, settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings, db=app_db)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def oidc(client: TestClient) -> MockOidcProvider:
    provider: MockOidcProvider = client.app.state.mock_oidc  # type: ignore[attr-defined]
    return provider


@pytest.fixture
def auth_headers(oidc: MockOidcProvider) -> dict[str, dict[str, str]]:
    from ledgerlens.devtools.mock_users import MOCK_USERS

    return {
        u.username: {"Authorization": f"Bearer {oidc.mint_access_token(u.username)}"}
        for u in MOCK_USERS
    }
