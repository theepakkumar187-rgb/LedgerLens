"""Row-level security helpers for department-scoped tables.

Department-scoped tables carry a `department_id uuid` column. The policy lets a row through when
the transaction's `app.departments` setting contains that department, or is `*` (Admin, Finance
and system contexts). `app_can_see_department` is created by the base migration.

Migrations call `department_rls_statements(table)` and execute each statement.
"""

from __future__ import annotations

import re

_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

RLS_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION app_can_see_department(dept uuid) RETURNS boolean
LANGUAGE sql STABLE PARALLEL SAFE AS $$
  SELECT CASE
    WHEN coalesce(current_setting('app.departments', true), '') = '*' THEN true
    WHEN dept IS NULL THEN false
    ELSE dept::text = ANY (
      string_to_array(coalesce(current_setting('app.departments', true), ''), ',')
    )
  END
$$;
"""


def _ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"invalid SQL identifier: {name!r}")
    return name


def department_rls_statements(table: str, column: str = "department_id") -> list[str]:
    """Enable RLS on `table` with a department isolation policy for reads and writes."""
    t = _ident(table)
    c = _ident(column)
    return [
        f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY",
        f"DROP POLICY IF EXISTS {t}_department_isolation ON {t}",
        f"CREATE POLICY {t}_department_isolation ON {t} "
        f"USING (app_can_see_department({c})) WITH CHECK (app_can_see_department({c}))",
    ]
