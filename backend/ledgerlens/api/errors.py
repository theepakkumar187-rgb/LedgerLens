"""Exception handlers: everything leaves the API as RFC 9457 Problem Details."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ledgerlens.core.errors import AppError, problem
from ledgerlens.core.logging import get_logger

PROBLEM_JSON = "application/problem+json"
log = get_logger("api.errors")

_HTTP_CODES = {
    400: ("bad_request", "Bad request"),
    401: ("auth.unauthenticated", "Authentication required"),
    403: ("auth.forbidden", "You do not have access to this action"),
    404: ("not_found", "Not found"),
    405: ("method_not_allowed", "Method not allowed"),
    406: ("not_acceptable", "Not acceptable"),
    413: ("payload_too_large", "Payload too large"),
    415: ("unsupported_media_type", "Unsupported media type"),
}


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def problem_response(
    body: dict[str, Any], status: int, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON, headers=headers)


def app_error_response(
    err: AppError, *, instance: str | None, request_id: str | None
) -> JSONResponse:
    return problem_response(
        err.to_problem(instance=instance, request_id=request_id), err.status, err.headers
    )


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return app_error_response(exc, instance=request.url.path, request_id=_request_id(request))

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {
                "pointer": "/" + "/".join(str(part) for part in err.get("loc", ())),
                "detail": str(err.get("msg", "invalid")),
                "type": str(err.get("type", "invalid")),
            }
            for err in exc.errors()
        ]
        body = problem(
            status=422,
            code="validation_failed",
            title="The request is not valid",
            detail="One or more fields are invalid.",
            instance=request.url.path,
            request_id=_request_id(request),
            extra={"errors": errors},
        )
        return problem_response(body, 422)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, title = _HTTP_CODES.get(exc.status_code, ("http_error", "Request failed"))
        detail = exc.detail if isinstance(exc.detail, str) and exc.detail != title else None
        body = problem(
            status=exc.status_code,
            code=code,
            title=title,
            detail=detail,
            instance=request.url.path,
            request_id=_request_id(request),
        )
        return problem_response(body, exc.status_code, dict(exc.headers or {}))

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_error", error_type=type(exc).__name__)
        body = problem(
            status=500,
            code="internal_error",
            title="Internal server error",
            detail="Something went wrong. Quote the request id when reporting it.",
            instance=request.url.path,
            request_id=_request_id(request),
        )
        return problem_response(body, 500)
