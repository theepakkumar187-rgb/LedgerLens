"""Seed synthetic data for local development: `make seed` (`python -m ledgerlens.seed`).

Provisions the mock OIDC users with their roles and departments, exactly as their first sign-in
would, and uploads the 10 sample contracts (`make samples`) for the worker to process. Safe to
run repeatedly: users are upserted and documents already present are skipped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ledgerlens.core.auth import Authenticator, GroupMapping, TokenVerifier
from ledgerlens.core.config import REPO_ROOT, Settings, get_settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.logging import configure_logging, get_logger
from ledgerlens.core.storage import build_object_store
from ledgerlens.devtools.mock_users import MOCK_USERS
from ledgerlens.modules.documents import service as documents

log = get_logger("seed")


class _NoTokens:
    """Seeding provisions users from known claims; it never verifies tokens."""

    def key_for(self, token: str) -> Any:
        raise RuntimeError("seed does not verify tokens")


def seed_users(db: Database, mapping: GroupMapping) -> int:
    verifier = TokenVerifier(issuer="seed", audience="seed", resolver=_NoTokens())
    authenticator = Authenticator(verifier, mapping, db)
    for user in MOCK_USERS:
        authenticator.principal_for_claims(
            {
                "sub": user.subject,
                "email": user.email,
                "name": user.display_name,
                "groups": list(user.groups),
            }
        )
    return len(MOCK_USERS)


def seed_documents(db: Database, settings: Settings) -> tuple[int, int]:
    """Upload the sample contracts (samples/out, `make samples`) as the system user.

    Returns (queued, already present). `make seed` then runs the worker until the queue is
    empty, so every contract goes through the full pipeline in recorded mode.
    """
    answer_key = REPO_ROOT / "samples" / "answer_key.json"
    if not answer_key.is_file():
        log.warning("seed_documents_skipped", reason="run `make samples` first")
        return 0, 0
    entries = json.loads(answer_key.read_text(encoding="utf-8"))["contracts"]
    store = build_object_store(settings)
    queued = present = 0
    for entry in entries:
        data = (REPO_ROOT / "samples" / "out" / entry["file"]).read_bytes()
        with db.transaction(DbContext.system()) as conn:
            department_id = documents.department_id_for_code(conn, entry["department"])
            if department_id is None:
                raise RuntimeError(f"department {entry['department']} is missing")
            try:
                documents.upload_document(
                    conn,
                    store=store,
                    settings=settings,
                    principal=None,
                    department_id=department_id,
                    filename=Path(entry["file"]).name,
                    data=data,
                    source="seed",
                )
                queued += 1
            except documents.DuplicateDocument:
                present += 1
    return queued, present


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    if settings.app_env not in ("local", "test"):
        raise SystemExit("seed data is only for local and test environments")
    db = Database(settings.effective_app_database_url, pool_size=2)
    try:
        count = seed_users(db, GroupMapping.from_settings(settings))
        queued, present = seed_documents(db, settings)
    finally:
        db.dispose()
    log.info("seeded_users", count=count)
    log.info("seeded_documents", queued=queued, already_present=present)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
