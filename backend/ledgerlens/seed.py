"""Seed synthetic data for local development: `make seed` (`python -m ledgerlens.seed`).

Provisions the mock OIDC users with their roles and departments, exactly as their first sign-in
would. Later features add sample documents, budgets and invoices here. Safe to run repeatedly.
"""

from __future__ import annotations

from typing import Any

from ledgerlens.core.auth import Authenticator, GroupMapping, TokenVerifier
from ledgerlens.core.config import get_settings
from ledgerlens.core.db import Database
from ledgerlens.core.logging import configure_logging, get_logger
from ledgerlens.devtools.mock_users import MOCK_USERS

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


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    if settings.app_env not in ("local", "test"):
        raise SystemExit("seed data is only for local and test environments")
    db = Database(settings.effective_app_database_url, pool_size=2)
    try:
        count = seed_users(db, GroupMapping.from_settings(settings))
    finally:
        db.dispose()
    log.info("seeded_users", count=count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
