"""Roles are granted per department: a user with groups in two departments (or an Admin local
override) gets each role only where it was granted, in permission checks and in RLS."""

from __future__ import annotations

from collections.abc import Iterator
from typing import cast

import pytest
from sqlalchemy import Engine, text

from ledgerlens.core.auth.authenticator import Authenticator
from ledgerlens.core.auth.mapping import GroupMapping
from ledgerlens.core.auth.principal import Department, Principal
from ledgerlens.core.auth.tokens import SigningKeyResolver, TokenVerifier
from ledgerlens.core.authz import principal_for_permission, principal_has_permission
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database
from ledgerlens.core.ids import new_id
from ledgerlens.core.time import system_clock
from ledgerlens.modules.admin import repository as admin_repo
from tests.chat_support import archive_departments, create_department, upload

pytestmark = pytest.mark.integration

# These tests build principals from claims directly, so the verifier is never used.
_VERIFIER = TokenVerifier(
    issuer="unused", audience="unused", resolver=cast(SigningKeyResolver, None)
)


@pytest.fixture
def two_departments(migrated: Engine) -> Iterator[tuple[Department, Department]]:
    first = create_department(migrated, "Grants A")
    second = create_department(migrated, "Grants B")
    yield first, second
    archive_departments(migrated, [first, second])


def _authenticator(app_db: Database, a: Department, b: Department) -> Authenticator:
    mapping = GroupMapping.from_dict(
        {
            "allDepartmentRoles": ["Admin", "Finance"],
            "groups": {
                "G-Owners-A": {"role": "Owner", "department": a.code},
                "G-Viewers-B": {"role": "Viewer", "department": b.code},
            },
        }
    )
    return Authenticator(_VERIFIER, mapping, app_db)


def _principal(auth: Authenticator, groups: list[str]) -> Principal:
    subject = f"grants|{new_id().hex}"
    return auth.principal_for_claims(
        {"sub": subject, "email": f"{subject[-8:]}@example.test", "name": "Mixed", "groups": groups}
    )


def _visible_documents(app_db: Database, principal: Principal, department: Department) -> int:
    with app_db.transaction(principal.db_context()) as conn:
        return int(
            conn.execute(
                text("SELECT count(*) FROM documents WHERE department_id = :d"),
                {"d": department.id},
            ).scalar_one()
        )


def test_owner_in_one_department_and_viewer_in_another_writes_only_where_owner(
    app_db: Database, settings: Settings, two_departments: tuple[Department, Department]
) -> None:
    a, b = two_departments
    upload(app_db, settings, a.id, "contracts/C01-brightwave-crm-subscription.pdf")
    upload(app_db, settings, b.id, "contracts/C01-brightwave-crm-subscription.pdf")
    principal = _principal(_authenticator(app_db, a, b), ["G-Owners-A", "G-Viewers-B"])

    assert principal.roles == {"Owner", "Viewer"}
    assert set(principal.department_ids) == {a.id, b.id}
    for permission in ("contracts:edit", "documents:upload", "contracts:summarize"):
        assert principal_has_permission(principal, permission)
        scoped = principal_for_permission(principal, permission)
        assert scoped.department_ids == (a.id,), permission
        assert scoped.roles == {"Owner"}
        assert not scoped.can_see_department(b.id)
        # RLS follows the scoped principal: department B rows are invisible to a write route.
        assert _visible_documents(app_db, scoped, a) == 1
        assert _visible_documents(app_db, scoped, b) == 0
    for permission in ("invoices:read", "budget:read", "review:read", "alerts:read"):
        assert principal_for_permission(principal, permission).department_ids == (a.id,)
    read = principal_for_permission(principal, "contracts:read")
    assert set(read.department_ids) == {a.id, b.id}
    assert _visible_documents(app_db, read, b) == 1
    # A permission none of the roles holds leaves no departments at all.
    assert principal_for_permission(principal, "exceptions:read").department_ids == ()


def test_admin_local_override_applies_only_in_its_department(
    app_db: Database, settings: Settings, two_departments: tuple[Department, Department]
) -> None:
    a, b = two_departments
    auth = _authenticator(app_db, a, b)
    viewer = _principal(auth, ["G-Viewers-B"])
    with app_db.system_transaction() as conn:
        admin_repo.insert_local_grant(conn, viewer.user_id, "Owner", a.id, None, system_clock.now())
    auth.clear_cache()
    principal = auth.principal_for_claims(
        {
            "sub": viewer.subject,
            "email": viewer.email,
            "name": viewer.display_name,
            "groups": ["G-Viewers-B"],
        }
    )
    assert principal.roles == {"Owner", "Viewer"}
    edit = principal_for_permission(principal, "contracts:edit")
    assert edit.department_ids == (a.id,)
    assert not edit.can_see_department(b.id)
    assert set(principal_for_permission(principal, "contracts:read").department_ids) == {
        a.id,
        b.id,
    }


def test_all_department_roles_keep_every_department(
    app_db: Database, two_departments: tuple[Department, Department]
) -> None:
    a, b = two_departments
    mapping = GroupMapping.from_dict(
        {
            "groups": {
                "G-Finance": {"role": "Finance"},
                "G-Viewers-B": {"role": "Viewer", "department": b.code},
            }
        }
    )
    auth = Authenticator(_VERIFIER, mapping, app_db)
    principal = _principal(auth, ["G-Finance", "G-Viewers-B"])
    assert principal.all_departments
    edit = principal_for_permission(principal, "contracts:edit")
    assert edit.all_departments
    assert edit.can_see_department(a.id)
    assert principal_for_permission(principal, "contracts:read").all_departments
