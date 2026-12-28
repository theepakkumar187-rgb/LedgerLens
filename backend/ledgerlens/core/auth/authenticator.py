"""Turns a bearer token into a `Principal`: verify, map groups, mirror the user in the database."""

from __future__ import annotations

import hashlib
import threading
import time
from typing import Any

from ledgerlens.core.auth.mapping import GroupMapping
from ledgerlens.core.auth.principal import Department, Principal, RoleGrant
from ledgerlens.core.auth.tokens import TokenVerifier
from ledgerlens.core.auth.users import (
    all_departments,
    departments_by_code,
    local_grants,
    sync_roles,
    upsert_user,
)
from ledgerlens.core.db import Database
from ledgerlens.core.errors import Unauthorized

CACHE_TTL_SECONDS = 300.0


class Authenticator:
    def __init__(self, verifier: TokenVerifier, mapping: GroupMapping, db: Database) -> None:
        self.verifier = verifier
        self.mapping = mapping
        self.db = db
        self._cache: dict[str, tuple[float, Principal]] = {}
        self._lock = threading.Lock()

    def authenticate(self, token: str) -> Principal:
        claims = self.verifier.verify(token)
        return self.principal_for_claims(claims)

    def principal_for_claims(self, claims: dict[str, Any]) -> Principal:
        subject = str(claims["sub"])
        groups = claims.get("groups") or []
        if not isinstance(groups, list):
            raise Unauthorized("groups claim must be a list", code="auth.invalid_token")
        email = str(claims.get("email") or claims.get("preferred_username") or "")
        name = str(claims.get("name") or email or subject)
        cache_key = hashlib.sha256(
            "\x1f".join([subject, email, name, *sorted(str(g) for g in groups)]).encode()
        ).hexdigest()
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(cache_key)
            if hit and now - hit[0] < CACHE_TTL_SECONDS:
                return hit[1]
        principal = self._sync(subject, email, name, [str(g) for g in groups])
        with self._lock:
            if len(self._cache) > 10_000:
                self._cache.clear()
            self._cache[cache_key] = (now, principal)
        return principal

    def _sync(self, subject: str, email: str, name: str, groups: list[str]) -> Principal:
        mapped = self.mapping.map_groups(groups)
        with self.db.system_transaction() as conn:
            user_id, _ = upsert_user(conn, subject=subject, email=email, display_name=name)
            scoped = departments_by_code(conn, mapped.department_codes)
            by_code = {d.code: d for d in scoped}
            grants: set[tuple[str, Any]] = set()
            role_grants: set[RoleGrant] = set()
            for group in groups:
                grant = self.mapping.groups.get(group)
                if grant is None:
                    continue
                if grant.department and grant.department not in by_code:
                    continue
                department = by_code.get(grant.department or "")
                grants.add((grant.role, department.id if department else None))
                role_grants.add(self._grant(grant.role, department))
            sync_roles(conn, user_id, grants)
            # Local overrides (Admin > Users and roles) add grants on top of the IdP groups. They
            # are audited when granted or revoked.
            for role, department in local_grants(conn, user_id):
                role_grants.add(self._grant(role, department))
            roles = {g.role for g in role_grants}
            all_departments_flag = any(g.all_departments for g in role_grants)
            if all_departments_flag:
                departments = all_departments(conn)
            else:
                merged = {g.department.id: g.department for g in role_grants if g.department}
                departments = sorted(merged.values(), key=lambda d: d.code)
        return Principal(
            user_id=user_id,
            subject=subject,
            email=email,
            display_name=name,
            roles=frozenset(roles),
            departments=tuple(departments),
            all_departments=all_departments_flag,
            grants=tuple(
                sorted(
                    role_grants, key=lambda g: (g.role, g.department.code if g.department else "")
                )
            ),
        )

    def _grant(self, role: str, department: Department | None) -> RoleGrant:
        if role in self.mapping.all_department_roles:
            return RoleGrant(role, None, all_departments=True)
        return RoleGrant(role, department)

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()
