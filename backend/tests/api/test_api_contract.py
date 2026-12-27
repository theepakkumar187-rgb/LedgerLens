"""OpenAPI contract: committed spec is current, JSON is camelCase, rate limits return 429."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ledgerlens.api.app import create_app
from ledgerlens.core.config import BACKEND_ROOT
from ledgerlens.core.db import Database
from ledgerlens.devtools.mock_oidc import MockOidcProvider
from tests.conftest import make_settings


def _spec() -> dict[str, Any]:
    return create_app(make_settings()).openapi()


def test_committed_openapi_matches_the_code() -> None:
    committed = json.loads((BACKEND_ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert committed == json.loads(json.dumps(_spec(), sort_keys=True)), "run `make openapi`"


def test_schemas_use_camel_case_and_paths_are_versioned() -> None:
    spec = _spec()
    me = spec["components"]["schemas"]["MeResponse"]["properties"]
    assert {"displayName", "allDepartments"} <= set(me)
    paths = spec["paths"]
    assert all(p.startswith(("/api/v1/", "/health/")) for p in paths)
    assert str(spec["openapi"]).startswith("3.1")


@pytest.mark.integration
def test_rate_limit_returns_429_with_retry_after(app_db: Database) -> None:
    app = create_app(make_settings(api_rate_limit_per_min=3), db=app_db)
    provider: MockOidcProvider = app.state.mock_oidc
    headers = {"Authorization": f"Bearer {provider.mint_access_token('viewer.it')}"}
    with TestClient(app) as client:
        statuses = [client.get("/api/v1/me", headers=headers).status_code for _ in range(4)]
        limited = client.get("/api/v1/me", headers=headers)
    assert statuses == [200, 200, 200, 429]
    assert int(limited.headers["retry-after"]) >= 1
    assert limited.json()["code"] == "rate_limited"


@pytest.mark.parametrize(
    ("app_env", "allowed"), [("local", True), ("test", True), ("staging", False)]
)
def test_cors_allows_any_loopback_origin_only_in_local_and_test(
    app_env: str, allowed: bool
) -> None:
    settings = make_settings(
        app_env=app_env, oidc_provider="generic", oidc_jwks_url="https://idp.example/jwks"
    )
    app = create_app(settings, db=Database("postgresql+psycopg://u:p@127.0.0.1:1/none"))
    # No `with`: the lifespan (database checks) is not needed for a CORS preflight.
    client = TestClient(app)
    resp = client.options(
        "/api/v1/me",
        headers={
            "Origin": "http://127.0.0.1:5199",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert (resp.headers.get("access-control-allow-origin") == "http://127.0.0.1:5199") is allowed
