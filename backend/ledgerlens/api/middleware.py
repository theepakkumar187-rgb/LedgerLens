"""ASGI middleware: request id and trace context, security headers, request log line and metrics,
and the Idempotency-Key store for POST requests.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
import uuid
from datetime import timedelta
from typing import Any

import anyio
from prometheus_client import CollectorRegistry, Counter, Histogram
from sqlalchemy import text
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ledgerlens.api.errors import app_error_response
from ledgerlens.core.auth.tokens import bearer_token
from ledgerlens.core.db import Database, dumps
from ledgerlens.core.errors import AppError, IdempotencyInProgress, IdempotencyKeyReused
from ledgerlens.core.ids import new_id
from ledgerlens.core.logging import bind_request_context, clear_request_context, get_logger
from ledgerlens.core.time import utcnow

log = get_logger("api.http")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")

METRICS_REGISTRY = CollectorRegistry()
REQUESTS = Counter(
    "ledgerlens_http_requests_total",
    "HTTP requests",
    ["method", "route", "status"],
    registry=METRICS_REGISTRY,
)
LATENCY = Histogram(
    "ledgerlens_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    registry=METRICS_REGISTRY,
)

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
]


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        incoming = headers.get("x-request-id", "")
        request_id = incoming if _REQUEST_ID.match(incoming) else uuid.uuid4().hex
        match = _TRACEPARENT.match(headers.get("traceparent", ""))
        trace_id = match.group(1) if match else secrets.token_hex(16)
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["trace_id"] = trace_id
        clear_request_context()
        bind_request_context(request_id=request_id, trace_id=trace_id)
        started = time.perf_counter()
        status_holder = {"status": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                mutable = MutableHeaders(scope=message)
                mutable["x-request-id"] = request_id
                for key, value in SECURITY_HEADERS:
                    if key.decode() not in mutable:
                        mutable[key.decode()] = value.decode()
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - started
            route = scope.get("route")
            route_path = getattr(route, "path", None) or "unmatched"
            method = scope.get("method", "")
            REQUESTS.labels(method, route_path, str(status_holder["status"])).inc()
            LATENCY.labels(method, route_path).observe(elapsed)
            principal = state.get("principal")
            if not str(scope.get("path", "")).startswith("/health"):
                log.info(
                    "http_request",
                    method=method,
                    route=route_path,
                    status=status_holder["status"],
                    duration_ms=round(elapsed * 1000, 1),
                    user_id=str(principal.user_id) if principal is not None else None,
                )
            clear_request_context()


# -------------------------------------------------------------------- idempotency

_KEY = re.compile(r"^[\x21-\x7e]{1,255}$")
_REPLAY_HEADERS = {"content-type", "location", "etag"}


class IdempotencyMiddleware:
    """Implements `Idempotency-Key` for POST requests under /api/v1.

    Same key + same request: the stored response is replayed (`Idempotent-Replayed: true`).
    Same key + different request: 422 `idempotency.key_reused`. A request still in flight: 409.
    Keys are scoped per user and expire after IDEMPOTENCY_TTL_HOURS. 5xx responses are not stored,
    so the client can retry.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or not str(scope.get("path", "")).startswith("/api/v1/")
        ):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        key = headers.get("idempotency-key")
        if key is None:
            await self.app(scope, receive, send)
            return
        app_obj = scope["app"]
        request_id = scope.get("state", {}).get("request_id")
        path = str(scope.get("path", ""))
        if not _KEY.match(key):
            err = AppError(
                "Idempotency-Key must be 1 to 255 visible ASCII characters",
                code="idempotency.invalid_key",
                status=400,
                title="Invalid Idempotency-Key",
            )
            await app_error_response(err, instance=path, request_id=request_id)(
                scope, receive, send
            )
            return
        token = bearer_token(headers.get("authorization"))
        principal = None
        if token is not None:
            try:
                principal = await anyio.to_thread.run_sync(
                    app_obj.state.authenticator.authenticate, token
                )
            except AppError:
                principal = None
        if principal is None:
            # Not authenticated: let the route answer 401.
            await self.app(scope, receive, send)
            return
        scope.setdefault("state", {})["principal"] = principal

        body = b""
        more = True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
        query = scope.get("query_string", b"")
        digest = hashlib.sha256(
            b"\x1f".join(
                [b"POST", path.encode(), query, headers.get("content-type", "").encode(), body]
            )
        ).hexdigest()
        db: Database = app_obj.state.db
        ttl = timedelta(hours=app_obj.state.settings.idempotency_ttl_hours)

        try:
            stored = await anyio.to_thread.run_sync(
                _reserve, db, principal.user_id, key, path, digest, ttl
            )
        except AppError as err:
            await app_error_response(err, instance=path, request_id=request_id)(
                scope, receive, send
            )
            return
        if stored is not None:
            await _replay(stored, send)
            return

        sent_body = False

        async def replay_receive() -> Message:
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        captured: dict[str, Any] = {"status": 500, "headers": [], "body": b""}

        async def capture_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                captured["status"] = message["status"]
                captured["headers"] = list(message.get("headers", []))
            elif message["type"] == "http.response.body":
                captured["body"] += message.get("body", b"")
            await send(message)

        try:
            await self.app(scope, replay_receive, capture_send)
        except BaseException:
            await anyio.to_thread.run_sync(_release, db, principal.user_id, key)
            raise
        if captured["status"] >= 500:
            await anyio.to_thread.run_sync(_release, db, principal.user_id, key)
        else:
            await anyio.to_thread.run_sync(
                _store,
                db,
                principal.user_id,
                key,
                captured["status"],
                captured["headers"],
                captured["body"],
            )


def _reserve(
    db: Database, user_id: uuid.UUID, key: str, path: str, digest: str, ttl: timedelta
) -> dict[str, Any] | None:
    """Reserve the key. Returns the stored response to replay, or None to proceed."""
    now = utcnow()
    with db.system_transaction() as conn:
        conn.execute(
            text(
                "DELETE FROM idempotency_keys WHERE user_id = :u AND key = :k AND expires_at < :now"
            ),
            {"u": user_id, "k": key, "now": now},
        )
        inserted = conn.execute(
            text(
                "INSERT INTO idempotency_keys (id, user_id, key, method, path, request_hash,"
                " status,"
                " expires_at, created_by, updated_by)"
                " VALUES (:id, :u, :k, 'POST', :path, :hash, 'in_progress', :exp, :u, :u)"
                " ON CONFLICT (user_id, key) DO NOTHING RETURNING id"
            ),
            {
                "id": new_id(),
                "u": user_id,
                "k": key,
                "path": path,
                "hash": digest,
                "exp": now + ttl,
            },
        ).scalar_one_or_none()
        if inserted is not None:
            return None
        row = (
            conn.execute(
                text(
                    "SELECT request_hash, status, response_status, response_headers, response_body"
                    " FROM idempotency_keys WHERE user_id = :u AND key = :k"
                ),
                {"u": user_id, "k": key},
            )
            .mappings()
            .one()
        )
    if row["request_hash"] != digest:
        raise IdempotencyKeyReused()
    if row["status"] != "completed":
        raise IdempotencyInProgress()
    return dict(row)


def _release(db: Database, user_id: uuid.UUID, key: str) -> None:
    with db.system_transaction() as conn:
        conn.execute(
            text(
                "DELETE FROM idempotency_keys WHERE user_id = :u AND key = :k"
                " AND status = 'in_progress'"
            ),
            {"u": user_id, "k": key},
        )


def _store(
    db: Database,
    user_id: uuid.UUID,
    key: str,
    status: int,
    raw_headers: list[tuple[bytes, bytes]],
    body: bytes,
) -> None:
    keep = {
        k.decode("latin-1"): v.decode("latin-1")
        for k, v in raw_headers
        if k.decode("latin-1").lower() in _REPLAY_HEADERS
    }
    with db.system_transaction() as conn:
        conn.execute(
            text(
                "UPDATE idempotency_keys SET status = 'completed', response_status = :s,"
                " response_headers = CAST(:h AS jsonb), response_body = :b, updated_at = now(),"
                " row_version = row_version + 1 WHERE user_id = :u AND key = :k"
            ),
            {"s": status, "h": dumps(keep), "b": body, "u": user_id, "k": key},
        )


async def _replay(stored: dict[str, Any], send: Send) -> None:
    headers = [
        (k.lower().encode("latin-1"), str(v).encode("latin-1"))
        for k, v in (stored["response_headers"] or {}).items()
    ]
    body: bytes = bytes(stored["response_body"] or b"")
    headers.append((b"idempotent-replayed", b"true"))
    headers.append((b"content-length", str(len(body)).encode()))
    await send(
        {
            "type": "http.response.start",
            "status": int(stored["response_status"]),
            "headers": headers,
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})
