"""The authenticated caller as seen by services and RLS."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, replace

from ledgerlens.core.db import DbContext

ROLES: tuple[str, ...] = ("Admin", "Owner", "Finance", "Viewer")


@dataclass(frozen=True)
class Department:
    id: uuid.UUID
    code: str
    name: str


@dataclass(frozen=True)
class RoleGrant:
    """One role granted to the caller, and where it applies.

    `all_departments` grants (Admin, Finance) apply everywhere. Other grants apply only in
    `department`; a department-scoped role without a department applies nowhere.
    """

    role: str
    department: Department | None = None
    all_departments: bool = False


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    subject: str
    email: str
    display_name: str
    roles: frozenset[str]
    departments: tuple[Department, ...]
    all_departments: bool
    # Per-department role grants. When empty (hand-built principals in tests), every role is
    # taken to apply in every listed department, which is the single-group case.
    grants: tuple[RoleGrant, ...] = ()

    @property
    def department_ids(self) -> tuple[uuid.UUID, ...]:
        return tuple(d.id for d in self.departments)

    def has_role(self, role: str) -> bool:
        return role in self.roles

    def can_see_department(self, department_id: uuid.UUID | None) -> bool:
        if self.all_departments:
            return True
        return department_id is not None and department_id in self.department_ids

    def restricted_to(self, roles: Iterable[str]) -> Principal:
        """The same caller with only the grants of `roles`, so departments (and RLS) cover only
        the places where one of those roles was granted.

        Routes run with the principal restricted to the roles that hold the route's permission.
        Owner in IT and Viewer in OPS therefore edits IT contracts but only reads OPS ones.
        """
        allowed = frozenset(roles)
        if not self.grants:
            kept_roles = self.roles & allowed
            if kept_roles == self.roles:
                return self
            return replace(
                self,
                roles=kept_roles,
                departments=self.departments if kept_roles else (),
                all_departments=self.all_departments and bool(kept_roles),
            )
        kept = tuple(g for g in self.grants if g.role in allowed)
        if kept == self.grants:
            return self
        all_flag = any(g.all_departments for g in kept)
        if all_flag:
            departments = self.departments
        else:
            scoped = {g.department.id for g in kept if g.department is not None}
            departments = tuple(d for d in self.departments if d.id in scoped)
        return replace(
            self,
            roles=frozenset(g.role for g in kept),
            departments=departments,
            all_departments=all_flag,
            grants=kept,
        )

    def db_context(self) -> DbContext:
        return DbContext(
            user_id=self.user_id,
            roles=tuple(sorted(self.roles)),
            department_ids=self.department_ids,
            all_departments=self.all_departments,
        )

    @property
    def is_system(self) -> bool:
        return self.subject == SYSTEM_SUBJECT


SYSTEM_SUBJECT = "system"
SYSTEM_USER_ID = uuid.UUID(int=0)


def system_principal() -> Principal:
    """The actor for seeds, imports and worker steps: all departments, no user row. Audit rows
    written for it have no actor."""
    return Principal(
        user_id=SYSTEM_USER_ID,
        subject=SYSTEM_SUBJECT,
        email="system@ledgerlens.local",
        display_name="LedgerLens",
        roles=frozenset({"Admin"}),
        departments=(),
        all_departments=True,
        grants=(RoleGrant("Admin", None, all_departments=True),),
    )
