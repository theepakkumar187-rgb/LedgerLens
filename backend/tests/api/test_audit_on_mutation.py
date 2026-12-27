"""Every mutating request leaves an audit row in its own transaction, even if the route forgot."""

from __future__ import annotations

import uuid

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from ledgerlens.api.app import create_app
from ledgerlens.core.authz import require_permission
from ledgerlens.core.db import Database
from ledgerlens.core.errors import Conflict
from ledgerlens.core.web import UoW
from tests.conftest import make_settings

pytestmark = pytest.mark.integration


def _router() -> APIRouter:
    router = APIRouter(prefix="/api/v1/test-mutations")

    @router.post("", dependencies=[require_permission("jobs:manage")], status_code=201)
    def create(uow: UoW) -> dict[str, str]:
        uow.publish("tests.mutation_made.v1", aggregate_type="test", aggregate_id="m1", payload={})
        return {"ok": "yes"}

    @router.post("/failing", dependencies=[require_permission("jobs:manage")])
    def failing(uow: UoW) -> dict[str, str]:
        uow.publish(
            "tests.mutation_failed.v1", aggregate_type="test", aggregate_id="m2", payload={}
        )
        raise Conflict("nope", code="test.conflict")

    return router


def test_generic_audit_row_and_rollback(app_db: Database, migrated: Engine) -> None:
    app = create_app(make_settings(), db=app_db, extra_routers=[_router()])
    token = app.state.mock_oidc.mint_access_token("admin")
    headers = {"Authorization": f"Bearer {token}"}
    ok_id, bad_id = f"rq-ok-{uuid.uuid4().hex}", f"rq-bad-{uuid.uuid4().hex}"
    with TestClient(app) as client:
        ok = client.post("/api/v1/test-mutations", headers={**headers, "X-Request-Id": ok_id})
        bad = client.post(
            "/api/v1/test-mutations/failing", headers={**headers, "X-Request-Id": bad_id}
        )
    assert ok.status_code == 201
    assert bad.status_code == 409
    with migrated.connect() as conn:
        rows = conn.execute(
            text("SELECT action, after FROM audit_log WHERE request_id = :r"), {"r": ok_id}
        ).all()
        failed = conn.execute(
            text("SELECT count(*) FROM audit_log WHERE request_id = :r"), {"r": bad_id}
        ).scalar_one()
        events = (
            conn.execute(
                text(
                    "SELECT event_name FROM outbox WHERE event_name LIKE 'tests.mutation_%'"
                    " ORDER BY occurred_at"
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == 1
    assert rows[0][0] == "http.post"
    assert rows[0][1]["permission"] == "jobs:manage"
    assert failed == 0
    assert "tests.mutation_made.v1" in events
    assert "tests.mutation_failed.v1" not in events
