"""Permission matrix generated from route metadata: every route x every role.

A role that lacks a route's permission must get 403; a role that has it must not. Requests
without a token get 401 on every non-public route. New routes are covered automatically.
"""

from __future__ import annotations

import re
import uuid

import pytest
from fastapi.testclient import TestClient

from ledgerlens.api.app import create_app
from ledgerlens.core.authz import PUBLIC, role_has_permission, route_permissions
from ledgerlens.devtools.mock_users import MOCK_USERS
from tests.conftest import make_settings

pytestmark = pytest.mark.integration

ROUTES = sorted(route_permissions(create_app(make_settings())).items())
PROTECTED = [(key, perm) for key, perm in ROUTES if perm != PUBLIC]
_PARAM = re.compile(r"\{[^}]+\}")


def _url(path: str) -> str:
    return _PARAM.sub(lambda _: str(uuid.uuid4()), path)


def test_every_api_v1_route_is_protected() -> None:
    assert PROTECTED
    assert all(path.startswith("/api/v1/") for (_, path), _ in PROTECTED)
    public_api = [path for (_, path), perm in ROUTES if perm == PUBLIC and path.startswith("/api/")]
    assert public_api == []


def test_matrix_covers_every_route_and_every_role() -> None:
    """The matrix below runs for every (method, path) the app serves and for a mock user of
    every role, so a new route or role cannot slip past it."""
    from fastapi.routing import APIRoute, iter_route_contexts

    from ledgerlens.core.auth.principal import ROLES

    app = create_app(make_settings())
    served = {
        (method, str(ctx.path))
        for ctx in iter_route_contexts(app.routes)
        if isinstance(ctx.original_route, APIRoute)
        for method in ctx.methods or []
    }
    assert served == {key for key, _ in ROUTES}
    roles = {
        {
            "LL-Admins": "Admin",
            "LL-Finance": "Finance",
            "LL-Owners-IT": "Owner",
            "LL-Viewers-IT": "Viewer",
            "LL-Viewers-OPS": "Viewer",
        }[u.groups[0]]
        for u in MOCK_USERS
    }
    assert roles == set(ROLES)


@pytest.mark.parametrize(
    ("route", "permission"), PROTECTED, ids=[f"{m} {p}" for (m, p), _ in PROTECTED]
)
def test_unauthenticated_requests_get_401(
    client: TestClient, route: tuple[str, str], permission: str
) -> None:
    method, path = route
    assert client.request(method, _url(path)).status_code == 401


@pytest.mark.parametrize("username", [u.username for u in MOCK_USERS])
@pytest.mark.parametrize(
    ("route", "permission"), PROTECTED, ids=[f"{m} {p}" for (m, p), _ in PROTECTED]
)
def test_permission_matrix(
    client: TestClient,
    auth_headers: dict[str, dict[str, str]],
    username: str,
    route: tuple[str, str],
    permission: str,
) -> None:
    method, path = route
    user = next(u for u in MOCK_USERS if u.username == username)
    roles = {
        "LL-Admins": "Admin",
        "LL-Finance": "Finance",
        "LL-Owners-IT": "Owner",
        "LL-Viewers-IT": "Viewer",
        "LL-Viewers-OPS": "Viewer",
    }
    role = roles[user.groups[0]]
    response = client.request(method, _url(path), headers=auth_headers[username])
    if role_has_permission(role, permission):
        assert response.status_code not in (401, 403), f"{username} denied {method} {path}"
    else:
        assert response.status_code == 403, f"{username} allowed {method} {path}"
