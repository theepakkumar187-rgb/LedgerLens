"""Liveness and readiness probes."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from ledgerlens.api.middleware import METRICS_REGISTRY
from ledgerlens.core.authz import public
from ledgerlens.core.config import BACKEND_ROOT
from ledgerlens.core.db import Database
from ledgerlens.core.web import ApiModel

router = APIRouter(tags=["health"])


class LiveResponse(ApiModel):
    status: str


class ReadyResponse(ApiModel):
    status: str
    checks: dict[str, str]


@lru_cache
def migration_heads() -> frozenset[str]:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    return frozenset(ScriptDirectory.from_config(config).get_heads())


@router.get("/health/live", dependencies=[public()])
def health_live() -> LiveResponse:
    return LiveResponse(status="ok")


@router.get(
    "/health/ready",
    dependencies=[public()],
    response_model=ReadyResponse,
    responses={503: {"model": ReadyResponse, "description": "Not ready"}},
)
def health_ready(request: Request) -> Any:
    db: Database = request.app.state.db
    checks: dict[str, str] = {}
    try:
        with db.system_transaction() as conn:
            versions = {
                str(v)
                for v in conn.execute(text("SELECT version_num FROM alembic_version")).scalars()
            }
        checks["database"] = "ok"
        checks["migrations"] = "ok" if versions == set(migration_heads()) else "pending"
    except Exception:  # readiness must report, not raise
        checks["database"] = "unavailable"
        checks["migrations"] = "unknown"
    if all(v == "ok" for v in checks.values()):
        return ReadyResponse(status="ok", checks=checks)
    body = ReadyResponse(status="unavailable", checks=checks)
    return JSONResponse(body.model_dump(by_alias=True), status_code=503)


@router.get("/metrics", dependencies=[public()], include_in_schema=False)
def metrics() -> Response:
    return Response(generate_latest(METRICS_REGISTRY), media_type=CONTENT_TYPE_LATEST)
