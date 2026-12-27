"""FastAPI application factory."""

from fastapi import FastAPI

from ledgerlens import __version__


def create_app() -> FastAPI:
    app = FastAPI(title="LedgerLens API", version=__version__, openapi_url="/api/v1/openapi.json")

    @app.get("/health/live", tags=["health"])
    def health_live() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
