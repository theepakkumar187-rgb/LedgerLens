"""Archive documents and contracts in the end-to-end test database before a Playwright run.

    python -m ledgerlens.devtools.e2e_reset

Rows are archived, never deleted (standards section 4), so every e2e run can upload the same
sample files again. Refuses to run unless APP_ENV is local or test and the database name ends
in `_test`, so the development and production databases are never touched.
"""

from __future__ import annotations

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from ledgerlens.core.config import get_settings


def main() -> int:
    settings = get_settings()
    url = make_url(settings.database_url)
    if settings.app_env not in ("local", "test") or not str(url.database or "").endswith("_test"):
        raise SystemExit("e2e_reset only runs against a *_test database in local or test")
    engine = create_engine(settings.database_url)
    try:
        with engine.begin() as conn:
            for table in ("contracts", "documents"):
                conn.execute(
                    text(
                        f"UPDATE {table} SET archived_at = now(), updated_at = now(),"  # noqa: S608
                        " row_version = row_version + 1 WHERE archived_at IS NULL"
                    )
                )
            conn.execute(
                text(
                    "UPDATE departments SET archived_at = now()"
                    " WHERE code ~ '^T[0-9a-f]{8}$' AND archived_at IS NULL"
                )
            )
            conn.execute(text("UPDATE jobs SET status = 'cancelled' WHERE status = 'queued'"))
    finally:
        engine.dispose()
    print(f"archived e2e documents and contracts in {url.database}")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
