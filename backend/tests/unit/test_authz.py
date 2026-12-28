import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from ledgerlens.api.app import create_app
from ledgerlens.core.auth import GroupMapping
from ledgerlens.core.authz import (
    MissingPermissionError,
    permissions_for_roles,
    public,
    register_permission,
    require_permission,
    role_has_permission,
    route_permissions,
    validate_route_permissions,
)
from tests.conftest import make_settings


def _router_without_permission() -> APIRouter:
    router = APIRouter(prefix="/api/v1/unguarded")

    @router.get("")
    def unguarded() -> dict[str, str]:
        return {"oops": "no permission declared"}

    return router


def test_app_refuses_to_start_when_a_route_has_no_permission() -> None:
    with pytest.raises(
        MissingPermissionError, match="GET /api/v1/unguarded declares no permission"
    ):
        create_app(make_settings(), extra_routers=[_router_without_permission()])


def test_lifespan_rechecks_routes_added_after_create_app() -> None:
    app = create_app(make_settings())
    app.include_router(_router_without_permission())
    with pytest.raises(MissingPermissionError), TestClient(app):
        pass


def test_route_with_two_permissions_is_rejected() -> None:
    app = FastAPI()

    @app.get("/x", dependencies=[require_permission("me:read"), require_permission("jobs:read")])
    def x() -> None:
        return None

    with pytest.raises(MissingPermissionError, match="several permissions"):
        validate_route_permissions(app)


def test_route_permissions_lists_every_route() -> None:
    app = create_app(make_settings())
    perms = route_permissions(app)
    assert perms[("GET", "/api/v1/me")] == "me:read"
    assert perms[("POST", "/api/v1/jobs/{job_id}/retries")] == "jobs:manage"
    assert perms[("GET", "/health/live")] == "public"


def test_unregistered_permission_and_bad_roles_fail_fast() -> None:
    with pytest.raises(ValueError, match="not registered"):
        require_permission("nothing:here")
    with pytest.raises(ValueError, match="unknown roles"):
        register_permission("x:y", "bad", ["Superuser"])
    assert public() is not None


def test_role_permissions() -> None:
    assert role_has_permission("Admin", "jobs:manage")
    assert not role_has_permission("Viewer", "jobs:manage")
    assert "me:read" in permissions_for_roles(["Viewer"])
    assert "audit:read" not in permissions_for_roles(["Finance"])


AREA_PERMISSIONS = [
    "dashboard:read",
    "contracts:read",
    "review:read",
    "invoices:read",
    "exceptions:read",
    "budget:read",
    "vendors:read",
    "search:use",
    "chat:use",
    "alerts:read",
    "admin:access",
]


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("Admin", set(AREA_PERMISSIONS)),
        ("Owner", set(AREA_PERMISSIONS) - {"exceptions:read", "admin:access"}),
        ("Finance", set(AREA_PERMISSIONS) - {"admin:access"}),
        (
            "Viewer",
            {"dashboard:read", "contracts:read", "vendors:read", "search:use", "chat:use"},
        ),
    ],
)
def test_area_permissions_per_role(role: str, expected: set[str]) -> None:
    # The web navigation is filtered by these; keep in sync with web/src/app/navigation.ts.
    granted = set(permissions_for_roles([role])) & set(AREA_PERMISSIONS)
    assert granted == expected


@pytest.mark.parametrize(
    ("permission", "roles"),
    [
        ("documents:upload", {"Admin", "Owner", "Finance"}),
        ("documents:read", {"Admin", "Owner", "Finance", "Viewer"}),
        ("contracts:edit", {"Admin", "Owner", "Finance"}),
        ("vendors:manage", {"Admin", "Finance"}),
        ("budget:import", {"Admin", "Finance"}),
        ("allocations:confirm", {"Admin", "Finance"}),
        ("alerts:manage", {"Admin", "Finance"}),
        ("alerts:acknowledge", {"Admin", "Owner", "Finance"}),
        ("documents:approve", {"Admin"}),
        ("search:manage", {"Admin"}),
        ("contracts:summarize", {"Admin", "Owner", "Finance", "Viewer"}),
        ("connectors:manage", {"Admin"}),
        ("users:manage", {"Admin"}),
        ("retention:manage", {"Admin"}),
        ("usage:read", {"Admin"}),
        ("audit:read", {"Admin"}),
        ("jobs:manage", {"Admin"}),
        ("budget:export", {"Admin", "Finance"}),
    ],
)
def test_document_and_contract_write_permissions(permission: str, roles: set[str]) -> None:
    create_app(make_settings())  # importing the modules registers their permissions
    granted = {
        r for r in ("Admin", "Owner", "Finance", "Viewer") if role_has_permission(r, permission)
    }
    assert granted == roles


def test_document_and_contract_routes_declare_their_permissions() -> None:
    perms = route_permissions(create_app(make_settings()))
    assert perms[("POST", "/api/v1/documents")] == "documents:upload"
    assert perms[("GET", "/api/v1/documents/{document_id}/file")] == "documents:read"
    assert perms[("GET", "/api/v1/contracts")] == "contracts:read"
    assert perms[("PATCH", "/api/v1/contracts/{contract_id}/fields/{field_name}")] == (
        "contracts:edit"
    )
    assert perms[("GET", "/api/v1/review-queue")] == "review:read"
    assert perms[("GET", "/api/v1/dashboard")] == "dashboard:read"
    assert perms[("GET", "/api/v1/invoices")] == "invoices:read"
    assert perms[("GET", "/api/v1/allocation-exceptions")] == "exceptions:read"
    assert perms[("GET", "/api/v1/budget-balances")] == "budget:read"
    assert perms[("GET", "/api/v1/vendors")] == "vendors:read"
    assert perms[("GET", "/api/v1/alerts")] == "alerts:read"
    assert perms[("POST", "/api/v1/allocations/{allocation_id}/confirmations")] == (
        "allocations:confirm"
    )
    assert perms[("POST", "/api/v1/budget-imports/{import_id}/commits")] == "budget:import"
    assert perms[("GET", "/api/v1/search")] == "search:use"
    assert perms[("POST", "/api/v1/search-index/rebuilds")] == "search:manage"
    assert perms[("POST", "/api/v1/chat/conversations/{conversation_id}/messages")] == "chat:use"
    assert perms[("GET", "/api/v1/chat/conversations")] == "chat:use"
    assert perms[("POST", "/api/v1/documents/{document_id}/cost-approvals")] == (
        "documents:approve"
    )
    assert perms[("GET", "/api/v1/contracts/{contract_id}/summary")] == "contracts:read"
    assert perms[("POST", "/api/v1/contracts/{contract_id}/summaries")] == "contracts:summarize"
    assert perms[("POST", "/api/v1/connectors/{connector_id}/syncs")] == "connectors:manage"
    assert perms[("POST", "/api/v1/users/{user_id}/role-grants")] == "users:manage"
    assert perms[("GET", "/api/v1/audit-log")] == "audit:read"
    assert perms[("GET", "/api/v1/access-log")] == "audit:read"
    assert perms[("GET", "/api/v1/jobs")] == "jobs:manage"
    assert perms[("GET", "/api/v1/llm-usage")] == "usage:read"
    assert perms[("POST", "/api/v1/retention-runs")] == "retention:manage"
    assert perms[("GET", "/api/v1/budget-burn/monthly-export")] == "budget:export"
    assert perms[("GET", "/api/v1/external-projects")] == "budget:read"


def test_default_group_mapping() -> None:
    mapping = GroupMapping.from_settings(make_settings())
    owner = mapping.map_groups(["LL-Owners-IT", "Unknown-Group"])
    assert owner.roles == {"Owner"}
    assert owner.department_codes == {"IT"}
    assert not owner.all_departments
    assert mapping.map_groups(["LL-Finance"]).all_departments
    assert mapping.map_groups(["nothing"]).roles == frozenset()
    with pytest.raises(ValueError, match="unknown role"):
        GroupMapping.from_dict({"groups": {"G": {"role": "Root"}}})
