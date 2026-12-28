"""The authenticated caller as seen by services and RLS."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from ledgerlens.core.db import DbContext

ROLES: tuple[str, ...] = ("Admin", "Owner", "Finance", "Viewer")


@dataclass(frozen=True)
class Department:
    id: uuid.UUID
    code: str
    name: str


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    subject: str
    email: str
    display_name: str
    roles: frozenset[str]
    departments: tuple[Department, ...]
    all_departments: bool

    @property
    def department_ids(self) -> tuple[uuid.UUID, ...]:
        return tuple(d.id for d in self.departments)

    def has_role(self, role: str) -> bool:
        return role in self.roles

    def can_see_department(self, department_id: uuid.UUID | None) -> bool:
        if self.all_departments:
            return True
        return department_id is not None and department_id in self.department_ids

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
    )
