"""Mirror of IdP identities in `users` and `user_roles` (just-in-time provisioning).

Role assignments from the IdP use `source = 'idp'`. Assignments are never deleted; removed ones get
`revoked_at`, and every change writes an audit row in the same transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import Connection, text

from ledgerlens.core.audit import write_audit
from ledgerlens.core.auth.principal import Department
from ledgerlens.core.ids import new_id
from ledgerlens.core.time import Clock, system_clock


def upsert_user(
    conn: Connection,
    *,
    subject: str,
    email: str,
    display_name: str,
    clock: Clock = system_clock,
) -> tuple[uuid.UUID, bool]:
    """Insert or refresh a user. Returns (user_id, created)."""
    now = clock.now()
    row = conn.execute(
        text(
            "INSERT INTO users (id, external_subject, email, display_name, last_login_at,"
            " created_at, updated_at)"
            " VALUES (:id, :subject, :email, :name, :now, :now, :now)"
            " ON CONFLICT (external_subject) DO UPDATE SET email = EXCLUDED.email,"
            "  display_name = EXCLUDED.display_name, last_login_at = EXCLUDED.last_login_at,"
            "  updated_at = EXCLUDED.updated_at, row_version = users.row_version + 1"
            " RETURNING id, (xmax = 0) AS created"
        ),
        {"id": new_id(), "subject": subject, "email": email, "name": display_name, "now": now},
    ).one()
    user_id = uuid.UUID(str(row[0]))
    if row[1]:
        write_audit(
            conn,
            actor_user_id=None,
            action="user.provisioned",
            entity_type="user",
            entity_id=user_id,
            after={"subject": subject, "email": email, "displayName": display_name},
        )
    return user_id, bool(row[1])


def departments_by_code(conn: Connection, codes: Iterable[str]) -> list[Department]:
    code_list = sorted(set(codes))
    if not code_list:
        return []
    rows = conn.execute(
        text(
            "SELECT id, code, name FROM departments"
            " WHERE code = ANY(:codes) AND archived_at IS NULL ORDER BY code"
        ),
        {"codes": code_list},
    ).all()
    return [Department(id=r[0], code=r[1], name=r[2]) for r in rows]


def all_departments(conn: Connection) -> list[Department]:
    rows = conn.execute(
        text("SELECT id, code, name FROM departments WHERE archived_at IS NULL ORDER BY code")
    ).all()
    return [Department(id=r[0], code=r[1], name=r[2]) for r in rows]


def sync_roles(
    conn: Connection,
    user_id: uuid.UUID,
    grants: set[tuple[str, uuid.UUID | None]],
    *,
    clock: Clock = system_clock,
) -> None:
    """Make the user's active IdP role assignments equal to `grants` (role name, department).

    Active local overrides are left alone; a grant the IdP also gives is not added twice."""
    now = clock.now()
    active = {
        (r[1], r[2]): (r[0], r[3])
        for r in conn.execute(
            text(
                "SELECT ur.id, ro.name, ur.department_id, ur.source FROM user_roles ur"
                " JOIN roles ro ON ro.id = ur.role_id"
                " WHERE ur.user_id = :uid AND ur.revoked_at IS NULL"
            ),
            {"uid": user_id},
        ).all()
    }
    current = {key: value[0] for key, value in active.items() if value[1] == "idp"}
    for role, dept in grants - set(active):
        conn.execute(
            text(
                "INSERT INTO user_roles (id, user_id, role_id, department_id, source, granted_at,"
                " created_at, updated_at)"
                " SELECT :id, :uid, ro.id, :dept, 'idp', :now, :now, :now FROM roles ro"
                " WHERE ro.name = :role"
                " ON CONFLICT (user_id, role_id, department_id) DO UPDATE SET revoked_at = NULL,"
                "  source = 'idp', granted_at = EXCLUDED.granted_at,"
                "  updated_at = EXCLUDED.updated_at, row_version = user_roles.row_version + 1"
            ),
            {"id": new_id(), "uid": user_id, "dept": dept, "role": role, "now": now},
        )
        write_audit(
            conn,
            actor_user_id=None,
            action="user_role.granted",
            entity_type="user",
            entity_id=user_id,
            department_id=dept,
            after={"role": role, "departmentId": dept, "source": "idp"},
        )
    for key in set(current) - grants:
        conn.execute(
            text(
                "UPDATE user_roles SET revoked_at = :now, updated_at = :now,"
                " row_version = row_version + 1 WHERE id = :id"
            ),
            {"id": current[key], "now": now},
        )
        write_audit(
            conn,
            actor_user_id=None,
            action="user_role.revoked",
            entity_type="user",
            entity_id=user_id,
            department_id=key[1],
            before={"role": key[0], "departmentId": key[1], "source": "idp"},
        )


def local_grants(conn: Connection, user_id: uuid.UUID) -> list[tuple[str, Department | None]]:
    """Active local overrides (role, department or None) granted by an Admin in LedgerLens."""
    rows = conn.execute(
        text(
            "SELECT ro.name, d.id, d.code, d.name FROM user_roles ur"
            " JOIN roles ro ON ro.id = ur.role_id"
            " LEFT JOIN departments d ON d.id = ur.department_id AND d.archived_at IS NULL"
            " WHERE ur.user_id = :uid AND ur.source = 'local' AND ur.revoked_at IS NULL"
            "   AND (ur.department_id IS NULL OR d.id IS NOT NULL)"
        ),
        {"uid": user_id},
    ).all()
    return [(r[0], Department(id=r[1], code=r[2], name=r[3]) if r[1] else None) for r in rows]
