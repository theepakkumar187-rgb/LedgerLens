"""RLS, grants and append-only tables, checked as the real app role."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from ledgerlens.core.audit import write_audit
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.ids import new_id
from ledgerlens.core.rls import department_rls_statements
from ledgerlens.core.schema import grant_statements

pytestmark = pytest.mark.integration


def _departments(engine: Engine) -> dict[str, uuid.UUID]:
    with engine.connect() as conn:
        return {r[0]: r[1] for r in conn.execute(text("SELECT code, id FROM departments"))}


@pytest.fixture(scope="module")
def scoped_table(migrated: Engine) -> str:
    """A department-scoped table using the same RLS helper the feature migrations use."""
    name = "test_dept_scoped"
    with migrated.begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS {name}"))
        conn.execute(
            text(f"CREATE TABLE {name} (id uuid PRIMARY KEY, department_id uuid, label text)")
        )
        for statement in [
            *department_rls_statements(name),
            *grant_statements(name, ["SELECT", "INSERT", "UPDATE"]),
        ]:
            conn.execute(text(statement))
        depts = _departments(migrated)
        for code in ("IT", "OPS"):
            conn.execute(
                text(f"INSERT INTO {name} VALUES (:id, :dept, :label)"),  # noqa: S608
                {"id": new_id(), "dept": depts[code], "label": code},
            )
    return name


def _labels(db: Database, ctx: DbContext, table: str) -> list[str]:
    with db.transaction(ctx) as conn:
        return sorted(r[0] for r in conn.execute(text(f"SELECT label FROM {table}")))  # noqa: S608


def test_app_role_is_not_owner_and_cannot_bypass_rls(app_db: Database) -> None:
    with app_db.system_transaction() as conn:
        row = conn.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).one()
        owners = conn.execute(
            text(
                "SELECT count(*) FROM pg_tables"
                " WHERE schemaname = 'public' AND tableowner = current_user"
            )
        ).scalar_one()
    assert tuple(row) == (False, False)
    assert owners == 0


def test_rls_hides_other_department_rows(
    app_db: Database, migrated: Engine, scoped_table: str
) -> None:
    depts = _departments(migrated)
    viewer_it = DbContext(user_id=new_id(), roles=("Viewer",), department_ids=(depts["IT"],))
    viewer_ops = DbContext(user_id=new_id(), roles=("Viewer",), department_ids=(depts["OPS"],))
    admin = DbContext(user_id=new_id(), roles=("Admin",), all_departments=True)
    nobody = DbContext(user_id=new_id(), roles=("Viewer",))
    assert _labels(app_db, viewer_it, scoped_table) == ["IT"]
    assert _labels(app_db, viewer_ops, scoped_table) == ["OPS"]
    assert _labels(app_db, admin, scoped_table) == ["IT", "OPS"]
    assert _labels(app_db, nobody, scoped_table) == []


def test_rls_blocks_writes_into_other_departments(
    app_db: Database, migrated: Engine, scoped_table: str
) -> None:
    depts = _departments(migrated)
    viewer_it = DbContext(user_id=new_id(), roles=("Owner",), department_ids=(depts["IT"],))
    with (
        pytest.raises(ProgrammingError, match="row-level security"),
        app_db.transaction(viewer_it) as conn,
    ):
        conn.execute(
            text(f"INSERT INTO {scoped_table} VALUES (:id, :dept, 'sneaky')"),  # noqa: S608
            {"id": new_id(), "dept": depts["OPS"]},
        )
    with app_db.transaction(viewer_it) as conn:
        updated = conn.execute(
            text(f"UPDATE {scoped_table} SET label = 'changed' WHERE label = 'OPS'")  # noqa: S608
        ).rowcount
    assert updated == 0


def test_audit_log_is_append_only_for_the_app_role(app_db: Database) -> None:
    with app_db.system_transaction() as conn:
        audit_id = write_audit(conn, actor_user_id=None, action="test.append", entity_type="test")
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        app_db.system_transaction() as conn,
    ):
        conn.execute(
            text("UPDATE audit_log SET action = 'tampered' WHERE id = :id"), {"id": audit_id}
        )
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        app_db.system_transaction() as conn,
    ):
        conn.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": audit_id})
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        app_db.system_transaction() as conn,
    ):
        conn.execute(text("UPDATE access_log SET action = 'x'"))


def test_audit_log_is_append_only_even_for_the_owner(migrated: Engine, app_db: Database) -> None:
    with app_db.system_transaction() as conn:
        audit_id = write_audit(conn, actor_user_id=None, action="test.owner", entity_type="test")
    with pytest.raises(DBAPIError, match="append-only"), migrated.begin() as conn:
        conn.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": audit_id})


def test_app_role_cannot_delete_business_rows(app_db: Database) -> None:
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        app_db.system_transaction() as conn,
    ):
        conn.execute(text("DELETE FROM users WHERE false"))
