"""Permission registry and route permission declarations (deny by default).

Every API route declares exactly one permission with `require_permission("x:y")` (or `public()`
for unauthenticated endpoints such as health checks). `validate_route_permissions(app)` runs at
startup and refuses to start the app if any route has none. The permission matrix test reads the
same metadata through `route_permissions(app)`.

Modules register their permissions with `register_permission` at import time.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.routing import APIRoute, iter_route_contexts
from sqlalchemy import Connection

from ledgerlens.core.auth.principal import ROLES, Principal
from ledgerlens.core.auth.tokens import bearer_token
from ledgerlens.core.db import apply_context
from ledgerlens.core.errors import Forbidden, Unauthorized
from ledgerlens.core.logging import bind_request_context

PUBLIC = "public"
AUTHENTICATED = "authenticated"


@dataclass(frozen=True)
class PermissionSpec:
    name: str
    description: str
    roles: frozenset[str]


_REGISTRY: dict[str, PermissionSpec] = {}


def register_permission(name: str, description: str, roles: Iterable[str]) -> PermissionSpec:
    role_set = frozenset(roles)
    unknown = role_set - set(ROLES)
    if unknown:
        raise ValueError(f"unknown roles for {name}: {sorted(unknown)}")
    if ":" not in name:
        raise ValueError(f"permission names look like 'resource:action': {name!r}")
    existing = _REGISTRY.get(name)
    if existing and existing.roles != role_set:
        raise ValueError(f"permission {name} registered twice with different roles")
    spec = PermissionSpec(name, description, role_set)
    _REGISTRY[name] = spec
    return spec


def permission_registry() -> dict[str, PermissionSpec]:
    return dict(_REGISTRY)


def permissions_for_roles(roles: Iterable[str]) -> list[str]:
    role_set = set(roles)
    return sorted(name for name, spec in _REGISTRY.items() if spec.roles & role_set)


def role_has_permission(role: str, permission: str) -> bool:
    if permission in (PUBLIC, AUTHENTICATED):
        return True
    spec = _REGISTRY.get(permission)
    return spec is not None and role in spec.roles


def principal_has_permission(principal: Principal, permission: str) -> bool:
    if permission in (PUBLIC, AUTHENTICATED):
        return True
    spec = _REGISTRY.get(permission)
    return spec is not None and bool(spec.roles & principal.roles)


def principal_for_permission(principal: Principal, permission: str) -> Principal:
    """`principal` restricted to the grants of the roles that hold `permission`, so its
    departments (and its RLS context) are only those where it may use that permission."""
    if permission in (PUBLIC, AUTHENTICATED):
        return principal
    spec = _REGISTRY.get(permission)
    return principal.restricted_to(spec.roles if spec else ())


@contextmanager
def permission_scope(
    conn: Connection, principal: Principal, permission: str
) -> Iterator[Principal]:
    """Run part of a transaction with the RLS context for one permission, then restore the
    caller's context. Used where one route shows data guarded by several permissions."""
    scoped = principal_for_permission(principal, permission)
    if scoped is principal:
        yield principal
        return
    apply_context(conn, scoped.db_context())
    try:
        yield scoped
    finally:
        apply_context(conn, principal.db_context())


# Core permissions. Feature modules add their own.
register_permission("me:read", "Read own profile", ROLES)
register_permission("jobs:read", "Read jobs you started (Admin: all jobs)", ROLES)
register_permission("jobs:manage", "Retry dead-lettered jobs", ["Admin"])
register_permission("audit:read", "Read the audit and access logs", ["Admin"])

# Area permissions. The web app builds its navigation and route guards from the permissions in
# /api/v1/me, so each functional area has a read permission from the start. Feature modules reuse
# these names on their read routes and add finer write permissions next to them.
_ALL = ROLES
register_permission("dashboard:read", "See the dashboard", _ALL)
register_permission("contracts:read", "Read contracts in your departments", _ALL)
register_permission(
    "review:read", "Work the extraction review queue", ["Admin", "Owner", "Finance"]
)
register_permission(
    "invoices:read", "Read invoices in your departments", ["Admin", "Owner", "Finance"]
)
register_permission("exceptions:read", "Read invoice matching exceptions", ["Admin", "Finance"])
register_permission(
    "budget:read", "Read budget lines and allocations", ["Admin", "Owner", "Finance"]
)
register_permission("vendors:read", "Read vendors", _ALL)
register_permission("search:use", "Search documents you can see", _ALL)
register_permission("chat:use", "Ask questions about documents you can see", _ALL)
register_permission("alerts:read", "Read renewal and budget alerts", ["Admin", "Owner", "Finance"])
register_permission("admin:access", "Open the administration area", ["Admin"])


class PermissionRequirement:
    """FastAPI dependency that authenticates the caller and checks one permission.

    Returns the `Principal` (or None for public routes), so it can be used either in
    `dependencies=[...]` or as a parameter.
    """

    def __init__(self, permission: str) -> None:
        if permission not in (PUBLIC, AUTHENTICATED) and permission not in _REGISTRY:
            raise ValueError(f"permission {permission!r} is not registered")
        self.permission = permission

    def __call__(self, request: Request) -> Principal | None:
        request.state.permission = self.permission
        if self.permission == PUBLIC:
            return None
        principal = authenticate_request(request)
        limiter = getattr(request.app.state, "rate_limiter", None)
        settings = getattr(request.app.state, "settings", None)
        if limiter is not None and settings is not None:
            limiter.hit(f"api:{principal.user_id}", settings.api_rate_limit_per_min, 60)
        if not principal_has_permission(principal, self.permission):
            raise Forbidden(code="auth.forbidden")
        return principal_for_permission(principal, self.permission)

    def __repr__(self) -> str:
        return f"PermissionRequirement({self.permission!r})"


def require_permission(permission: str) -> Any:
    """`Depends(...)` for a permission. Use in `dependencies=[...]` or as
    `principal: Annotated[Principal, require_permission("x:y")]`."""
    return Depends(PermissionRequirement(permission))


def public() -> Any:
    return Depends(PermissionRequirement(PUBLIC))


def authenticate_request(request: Request) -> Principal:
    cached = getattr(request.state, "principal", None)
    if isinstance(cached, Principal):
        return cached
    token = bearer_token(request.headers.get("authorization"))
    if token is None:
        raise Unauthorized()
    authenticator = request.app.state.authenticator
    principal: Principal = authenticator.authenticate(token)
    request.state.principal = principal
    bind_request_context(user_id=str(principal.user_id))
    return principal


def route_principal(request: Request) -> Principal:
    """The caller restricted to the permission declared by the matched route (see
    `principal_for_permission`). Independent of dependency order."""
    principal = authenticate_request(request)
    route = request.scope.get("route")
    dependant = getattr(route, "dependant", None)
    names = {r.permission for r in _find_requirements(dependant)} if dependant else set()
    if len(names) != 1:
        return principal
    return principal_for_permission(principal, next(iter(names)))


def _find_requirements(dependant: Any) -> list[PermissionRequirement]:
    found: list[PermissionRequirement] = []
    call = getattr(dependant, "call", None)
    if isinstance(call, PermissionRequirement):
        found.append(call)
    for sub in getattr(dependant, "dependencies", []) or []:
        found.extend(_find_requirements(sub))
    return found


def _api_routes(app: FastAPI) -> list[tuple[str, list[str], list[PermissionRequirement]]]:
    """(path, methods, permission requirements) for every API route, including routes of
    included routers with their router-level dependencies."""
    result: list[tuple[str, list[str], list[PermissionRequirement]]] = []
    for ctx in iter_route_contexts(app.routes):
        if not isinstance(ctx.original_route, APIRoute):
            continue
        path = str(ctx.path)
        methods = sorted(ctx.methods or [])
        result.append((path, methods, _find_requirements(ctx.dependant)))
    return result


def route_permissions(app: FastAPI) -> dict[tuple[str, str], str]:
    """Map (METHOD, path) to the declared permission for every API route."""
    result: dict[tuple[str, str], str] = {}
    for path, methods, reqs in _api_routes(app):
        names = {r.permission for r in reqs}
        if len(names) != 1:
            continue
        for method in methods:
            result[(method, path)] = next(iter(names))
    return result


class MissingPermissionError(RuntimeError):
    pass


def validate_route_permissions(app: FastAPI) -> None:
    """Raise if any API route declares no permission, or more than one."""
    problems: list[str] = []
    for path, methods, reqs in _api_routes(app):
        names = {r.permission for r in reqs}
        label = ",".join(methods)
        if not names:
            problems.append(f"{label} {path} declares no permission")
        elif len(names) > 1:
            problems.append(f"{label} {path} declares several permissions {sorted(names)}")
    if problems:
        raise MissingPermissionError(
            "Every route must declare exactly one permission: " + "; ".join(problems)
        )


__all__ = [
    "AUTHENTICATED",
    "PUBLIC",
    "MissingPermissionError",
    "PermissionRequirement",
    "PermissionSpec",
    "authenticate_request",
    "permission_registry",
    "permission_scope",
    "permissions_for_roles",
    "principal_for_permission",
    "principal_has_permission",
    "public",
    "register_permission",
    "require_permission",
    "role_has_permission",
    "route_permissions",
    "route_principal",
    "validate_route_permissions",
]
