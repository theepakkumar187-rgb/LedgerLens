"""Seed the default connectors and retention rules (used by `make seed` and the e2e reset)."""

from __future__ import annotations

from ledgerlens.core.config import Settings, resolve_path
from ledgerlens.core.db import Database, DbContext
from ledgerlens.modules.admin import service as admin
from ledgerlens.modules.connectors import service as connectors


def seed_connectors_and_retention(db: Database, settings: Settings) -> tuple[int, int]:
    """Create missing default connectors and retention rules. Returns (connectors, rules)."""
    with db.transaction(DbContext.system()) as conn:
        created_connectors = connectors.ensure_default_connectors(conn)
        created_rules = admin.ensure_default_rules(conn)
    for spec in connectors.DEFAULT_CONNECTORS:
        folder = spec.config.get("folder")
        if spec.kind == "drop_folder" and isinstance(folder, str):
            (resolve_path(settings.connector_drop_folder_path) / folder).mkdir(
                parents=True, exist_ok=True
            )
    return created_connectors, created_rules
