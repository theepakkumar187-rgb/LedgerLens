"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ledgerlens import __version__
from ledgerlens.api.errors import install_exception_handlers
from ledgerlens.api.middleware import IdempotencyMiddleware, RequestContextMiddleware
from ledgerlens.api.routers import health, jobs, me
from ledgerlens.core.auth import (
    Authenticator,
    GroupMapping,
    JwksUrlResolver,
    StaticJwksResolver,
    TokenVerifier,
)
from ledgerlens.core.authz import validate_route_permissions
from ledgerlens.core.config import Settings, get_settings
from ledgerlens.core.db import Database
from ledgerlens.core.logging import configure_logging
from ledgerlens.core.ratelimit import RateLimiter
from ledgerlens.core.storage import ObjectStore, build_object_store
from ledgerlens.core.telemetry import configure_tracing
from ledgerlens.modules.admin import api as admin_api
from ledgerlens.modules.alerts import api as alerts_api
from ledgerlens.modules.allocations import api as allocations_api
from ledgerlens.modules.budget import api as budget_api
from ledgerlens.modules.chat import api as chat_api
from ledgerlens.modules.connectors import api as connectors_api
from ledgerlens.modules.contracts import api as contracts_api
from ledgerlens.modules.dashboard import api as dashboard_api
from ledgerlens.modules.documents import api as documents_api
from ledgerlens.modules.invoices import api as invoices_api
from ledgerlens.modules.search import api as search_api
from ledgerlens.modules.vendors import api as vendors_api


def _build_verifier(settings: Settings, mock_jwks: dict[str, object] | None) -> TokenVerifier:
    if mock_jwks is not None:
        resolver: StaticJwksResolver | JwksUrlResolver = StaticJwksResolver(mock_jwks)
    else:
        if not settings.oidc_jwks_url:
            raise RuntimeError("OIDC_JWKS_URL is required unless OIDC_PROVIDER=mock")
        resolver = JwksUrlResolver(settings.oidc_jwks_url)
    return TokenVerifier(
        issuer=settings.oidc_issuer, audience=settings.oidc_audience, resolver=resolver
    )


def create_app(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    object_store: ObjectStore | None = None,
    extra_routers: Sequence[APIRouter] = (),
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Routes may be added after create_app (tests, plugins): check again before serving.
        validate_route_permissions(app)
        yield
        app.state.db.dispose()

    app = FastAPI(
        title="LedgerLens API",
        version=__version__,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = db or Database(
        settings.effective_app_database_url, pool_size=settings.db_pool_size
    )
    app.state.rate_limiter = RateLimiter()
    app.state.object_store = object_store or build_object_store(settings)

    mock_jwks = None
    if settings.oidc_provider == "mock":
        if settings.app_env not in ("local", "test"):
            raise RuntimeError(
                "the mock OIDC provider is only allowed when APP_ENV is local or test"
                f" (APP_ENV is {settings.app_env!r}). For development set APP_ENV=local in .env;"
                " otherwise configure OIDC_PROVIDER=entra or generic."
            )
        from ledgerlens.devtools.mock_oidc import MockOidcProvider, build_router

        provider = MockOidcProvider.from_settings(settings)
        app.state.mock_oidc = provider
        mock_jwks = provider.jwks()
        app.include_router(build_router(provider))
    app.state.authenticator = Authenticator(
        _build_verifier(settings, mock_jwks), GroupMapping.from_settings(settings), app.state.db
    )

    install_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(me.router)
    app.include_router(jobs.router)
    app.include_router(documents_api.router)
    app.include_router(contracts_api.router)
    app.include_router(vendors_api.router)
    app.include_router(budget_api.router)
    app.include_router(invoices_api.router)
    app.include_router(allocations_api.router)
    app.include_router(alerts_api.router)
    app.include_router(dashboard_api.router)
    app.include_router(search_api.router)
    app.include_router(chat_api.router)
    app.include_router(connectors_api.router)
    app.include_router(admin_api.router)
    for router in extra_routers:
        app.include_router(router)

    app.add_middleware(IdempotencyMiddleware)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        # Local and test: any loopback origin (Vite may pick another port when 5173 is busy, and
        # e2e uses its own port). Staging and production use the explicit allow list only.
        allow_origin_regex=(
            r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
            if settings.app_env in ("local", "test")
            else None
        ),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "If-Match",
            "Idempotency-Key",
            "X-Request-Id",
        ],
        expose_headers=["ETag", "Location", "Retry-After", "X-Request-Id", "Idempotent-Replayed"],
        max_age=600,
    )
    configure_tracing(app, settings)
    validate_route_permissions(app)
    return app


def __getattr__(name: str) -> FastAPI:
    # `uvicorn ledgerlens.api.app:app` builds the app lazily so importing this module (tests,
    # OpenAPI export) does not read settings or open connections.
    if name == "app":
        return create_app()
    raise AttributeError(name)
