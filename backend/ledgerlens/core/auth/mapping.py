"""IdP group to role and department mapping (ADR 0003).

File format (JSON):

    {
      "allDepartmentRoles": ["Admin", "Finance"],
      "groups": {
        "LL-Admins": {"role": "Admin"},
        "LL-Owners-IT": {"role": "Owner", "department": "IT"}
      }
    }

Roles in `allDepartmentRoles` see every department. Other roles see only the departments named by
the groups that grant them. Unknown groups are ignored (deny by default).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ledgerlens.core.auth.principal import ROLES
from ledgerlens.core.config import Settings, resolve_path
from ledgerlens.core.logging import get_logger

DEFAULT_MAPPING_FILE = Path(__file__).with_name("group_mapping.default.json")
log = get_logger("core.auth")


@dataclass(frozen=True)
class GroupGrant:
    role: str
    department: str | None


@dataclass(frozen=True)
class MappedIdentity:
    roles: frozenset[str]
    department_codes: frozenset[str]
    all_departments: bool


class GroupMapping:
    def __init__(self, groups: dict[str, GroupGrant], all_department_roles: Iterable[str]) -> None:
        self.groups = groups
        self.all_department_roles = frozenset(all_department_roles)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GroupMapping:
        groups: dict[str, GroupGrant] = {}
        for name, spec in (data.get("groups") or {}).items():
            role = spec.get("role")
            if role not in ROLES:
                raise ValueError(f"group {name!r} maps to unknown role {role!r}")
            groups[name] = GroupGrant(role=role, department=spec.get("department"))
        all_roles = data.get("allDepartmentRoles", ["Admin", "Finance"])
        for role in all_roles:
            if role not in ROLES:
                raise ValueError(f"allDepartmentRoles has unknown role {role!r}")
        return cls(groups, all_roles)

    @classmethod
    def from_file(cls, path: Path) -> GroupMapping:
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))

    @classmethod
    def from_settings(cls, settings: Settings) -> GroupMapping:
        if settings.oidc_group_mapping_file:
            path = resolve_path(settings.oidc_group_mapping_file)
            if path.is_file():
                return cls.from_file(path)
            if settings.app_env not in ("local", "test"):
                raise FileNotFoundError(f"OIDC_GROUP_MAPPING_FILE not found: {path}")
            log.info("group_mapping_file_missing_using_default", path=str(path))
        return cls.from_file(DEFAULT_MAPPING_FILE)

    def map_groups(self, groups: Iterable[str]) -> MappedIdentity:
        roles: set[str] = set()
        departments: set[str] = set()
        for group in groups:
            grant = self.groups.get(group)
            if grant is None:
                continue
            roles.add(grant.role)
            if grant.department:
                departments.add(grant.department)
        all_departments = bool(roles & self.all_department_roles)
        return MappedIdentity(frozenset(roles), frozenset(departments), all_departments)
