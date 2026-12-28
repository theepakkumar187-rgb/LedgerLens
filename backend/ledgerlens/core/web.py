"""Shared HTTP building blocks for module routers: request unit of work, camelCase schemas,
ETag / If-Match, cursor pagination.

`UoW` gives a route one database transaction with the caller's RLS context. Mutating requests
(POST, PUT, PATCH, DELETE) always leave an audit row in that transaction: services write specific
rows with `uow.audit(...)`; if none was written, a generic row is added before commit.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from sqlalchemy import Connection

from ledgerlens.core.audit import write_access, write_audit
from ledgerlens.core.auth.principal import Principal, system_principal
from ledgerlens.core.authz import authenticate_request
from ledgerlens.core.db import Database
from ledgerlens.core.errors import BadRequest, PreconditionFailed, PreconditionRequired
from ledgerlens.core.events import publish

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class ApiModel(BaseModel):
    """Base for request and response bodies: snake_case in Python, camelCase on the wire."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
        extra="forbid",
    )


class OpenApiModel(ApiModel):
    """For JSON shapes that may carry extra keys (problem extensions, delivery details)."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
        extra="allow",
    )


class MoneyModel(ApiModel):
    amount: str = Field(pattern=r"^-?\d{1,15}(\.\d{1,4})?$", examples=["1234.5000"])
    currency: str = Field(pattern=r"^[A-Z]{3}$", examples=["EUR"])


@dataclass
class UnitOfWork:
    conn: Connection
    principal: Principal
    request_id: str | None
    trace_id: str | None
    audit_ids: list[uuid.UUID] = field(default_factory=list)

    @classmethod
    def system(cls, conn: Connection) -> UnitOfWork:
        """A unit of work for seeds, imports and worker steps (no user; audit actor is null)."""
        return cls(conn=conn, principal=system_principal(), request_id=None, trace_id=None)

    @property
    def actor_id(self) -> uuid.UUID | None:
        """The acting user for created_by/updated_by columns; None for the system."""
        return None if self.principal.is_system else self.principal.user_id

    def audit(
        self,
        action: str,
        entity_type: str,
        entity_id: str | uuid.UUID | None = None,
        *,
        department_id: uuid.UUID | None = None,
        before: Any = None,
        after: Any = None,
    ) -> uuid.UUID:
        audit_id = write_audit(
            self.conn,
            actor_user_id=self.actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            department_id=department_id,
            before=before,
            after=after,
            request_id=self.request_id,
            trace_id=self.trace_id,
        )
        self.audit_ids.append(audit_id)
        return audit_id

    def access(
        self,
        action: str,
        resource_type: str,
        resource_id: str | uuid.UUID | None = None,
        *,
        department_id: uuid.UUID | None = None,
        details: dict[str, Any] | None = None,
    ) -> uuid.UUID:
        return write_access(
            self.conn,
            user_id=self.actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            department_id=department_id,
            request_id=self.request_id,
            details=details,
        )

    def publish(
        self,
        event_name: str,
        *,
        aggregate_type: str,
        aggregate_id: str | uuid.UUID,
        payload: dict[str, Any],
    ) -> uuid.UUID:
        return publish(
            self.conn,
            event_name,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            payload=payload,
            actor_user_id=self.actor_id,
            request_id=self.request_id,
        )


def get_uow(request: Request) -> Iterator[UnitOfWork]:
    principal = authenticate_request(request)
    db: Database = request.app.state.db
    with db.transaction(principal.db_context()) as conn:
        uow = UnitOfWork(
            conn=conn,
            principal=principal,
            request_id=getattr(request.state, "request_id", None),
            trace_id=getattr(request.state, "trace_id", None),
        )
        yield uow
        if request.method in MUTATING_METHODS and not uow.audit_ids:
            route = request.scope.get("route")
            uow.audit(
                f"http.{request.method.lower()}",
                "http_request",
                after={
                    "path": request.url.path,
                    "route": getattr(route, "path", None),
                    "permission": getattr(request.state, "permission", None),
                },
            )


UoW = Annotated[UnitOfWork, Depends(get_uow, scope="function")]


def get_db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


# ---------------------------------------------------------------- ETag / If-Match


def make_etag(entity_id: uuid.UUID | str, row_version: int) -> str:
    return f'"{entity_id}.{row_version}"'


def check_if_match(if_match: str | None, current_etag: str) -> None:
    """428 when If-Match is missing, 412 when it does not match the current ETag."""
    if if_match is None or not if_match.strip():
        raise PreconditionRequired()
    candidates = [c.strip() for c in if_match.split(",")]
    if "*" in candidates:
        return
    normalised = {c.removeprefix("W/") for c in candidates}
    if current_etag not in normalised:
        raise PreconditionFailed(extra={"currentEtag": current_etag})


# ---------------------------------------------------------------- cursor pagination

MAX_PAGE_LIMIT = 200


def encode_cursor(position: dict[str, Any]) -> str:
    raw = json.dumps(position, separators=(",", ":"), sort_keys=True, default=str).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> dict[str, Any] | None:
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise BadRequest("invalid cursor", code="pagination.invalid_cursor") from exc
    if not isinstance(data, dict):
        raise BadRequest("invalid cursor", code="pagination.invalid_cursor")
    return data


def decode_position(cursor: str | None) -> tuple[str, uuid.UUID] | None:
    """A (sort key, id) keyset position from a cursor made by `encode_position`."""
    position = decode_cursor(cursor)
    if position is None:
        return None
    try:
        return str(position["k"]), uuid.UUID(str(position["id"]))
    except (KeyError, ValueError) as exc:
        raise BadRequest("invalid cursor", code="pagination.invalid_cursor") from exc


def encode_position(position: tuple[str, uuid.UUID] | None) -> str | None:
    if position is None:
        return None
    return encode_cursor({"k": position[0], "id": str(position[1])})
