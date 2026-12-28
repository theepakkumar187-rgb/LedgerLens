"""Pure rules for administration: local role grants, retention rules and log filters."""

from __future__ import annotations

from dataclasses import dataclass

ROLES = ("Admin", "Owner", "Finance", "Viewer")
#: Roles that always see every department (Admin and Finance), so a grant has no department.
ALL_DEPARTMENT_ROLES = frozenset({"Admin", "Finance"})
#: Document types a retention rule can cover (one rule per type).
RETENTION_DOCUMENT_TYPES = ("contract", "invoice", "purchase_order", "other")
RETENTION_MIN_DAYS = 1
RETENTION_MAX_DAYS = 36500


@dataclass(frozen=True)
class GrantProblem:
    pointer: str
    detail: str


def check_grant(
    role: str, department_id: object | None, all_department_roles: frozenset[str]
) -> list[GrantProblem]:
    """A local grant names a role; department roles need a department, all-department roles
    must not have one."""
    problems: list[GrantProblem] = []
    if role not in ROLES:
        problems.append(GrantProblem("/role", "Choose Admin, Owner, Finance or Viewer."))
        return problems
    if role in all_department_roles and department_id is not None:
        problems.append(
            GrantProblem("/departmentId", f"{role} sees every department; leave it empty.")
        )
    if role not in all_department_roles and department_id is None:
        problems.append(GrantProblem("/departmentId", f"Choose the department for {role}."))
    return problems


def check_retention_rule(document_type: str, retain_days: int) -> list[GrantProblem]:
    problems: list[GrantProblem] = []
    if document_type not in RETENTION_DOCUMENT_TYPES:
        problems.append(
            GrantProblem("/documentType", "Choose contract, invoice, purchase order or other.")
        )
    if not RETENTION_MIN_DAYS <= retain_days <= RETENTION_MAX_DAYS:
        problems.append(GrantProblem("/retainDays", "Keep documents between 1 and 36500 days."))
    return problems


def like_prefix(value: str) -> str:
    """A LIKE pattern matching values that start with `value` (wildcards escaped)."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"{escaped}%"


def like_contains(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
