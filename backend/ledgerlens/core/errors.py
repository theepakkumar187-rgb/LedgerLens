"""Application errors rendered as RFC 9457 Problem Details with stable machine codes.

Codes are part of the API contract (the web app maps them to UI states). Never rename a code;
add a new one instead.
"""

from __future__ import annotations

from typing import Any

PROBLEM_TYPE_BASE = "https://ledgerlens.example/problems/"


class AppError(Exception):
    status: int = 500
    code: str = "internal_error"
    title: str = "Internal server error"

    def __init__(
        self,
        detail: str | None = None,
        *,
        code: str | None = None,
        title: str | None = None,
        status: int | None = None,
        extra: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail or self.title)
        if code is not None:
            self.code = code
        if title is not None:
            self.title = title
        if status is not None:
            self.status = status
        self.detail = detail or self.title
        self.extra = extra or {}
        self.headers = headers or {}

    def to_problem(
        self, instance: str | None = None, request_id: str | None = None
    ) -> dict[str, Any]:
        return problem(
            status=self.status,
            code=self.code,
            title=self.title,
            detail=self.detail,
            instance=instance,
            request_id=request_id,
            extra=self.extra,
        )


def problem(
    *,
    status: int,
    code: str,
    title: str,
    detail: str | None = None,
    instance: str | None = None,
    request_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "type": PROBLEM_TYPE_BASE + code.replace(".", "/"),
        "title": title,
        "status": status,
        "code": code,
    }
    if detail:
        body["detail"] = detail
    if instance:
        body["instance"] = instance
    if request_id:
        body["requestId"] = request_id
    if extra:
        body.update(extra)
    return body


class BadRequest(AppError):
    status = 400
    code = "bad_request"
    title = "Bad request"


class Unauthorized(AppError):
    status = 401
    code = "auth.unauthenticated"
    title = "Authentication required"

    def __init__(self, detail: str | None = None, **kwargs: Any) -> None:
        kwargs.setdefault("headers", {"WWW-Authenticate": 'Bearer realm="ledgerlens"'})
        super().__init__(detail, **kwargs)


class Forbidden(AppError):
    status = 403
    code = "auth.forbidden"
    title = "You do not have access to this action"


class NotFound(AppError):
    status = 404
    code = "not_found"
    title = "Not found"


class Conflict(AppError):
    status = 409
    code = "conflict"
    title = "Conflict"


class PreconditionFailed(AppError):
    status = 412
    code = "precondition_failed"
    title = "The resource was changed by someone else"


class PreconditionRequired(AppError):
    status = 428
    code = "precondition_required"
    title = "If-Match header is required"


class ValidationProblem(AppError):
    status = 422
    code = "validation_failed"
    title = "The request is not valid"

    def __init__(self, errors: list[dict[str, str]], detail: str | None = None) -> None:
        super().__init__(detail, extra={"errors": errors})


class IdempotencyKeyReused(AppError):
    status = 422
    code = "idempotency.key_reused"
    title = "Idempotency-Key was already used with a different request"


class IdempotencyInProgress(AppError):
    status = 409
    code = "idempotency.in_progress"
    title = "A request with this Idempotency-Key is still being processed"


class RateLimited(AppError):
    status = 429
    code = "rate_limited"
    title = "Too many requests"

    def __init__(self, retry_after_seconds: int, detail: str | None = None) -> None:
        retry = max(1, int(retry_after_seconds))
        super().__init__(
            detail or f"Try again in {retry} seconds.",
            extra={"retryAfter": retry},
            headers={"Retry-After": str(retry)},
        )


class ServiceUnavailable(AppError):
    status = 503
    code = "service_unavailable"
    title = "Service unavailable"
