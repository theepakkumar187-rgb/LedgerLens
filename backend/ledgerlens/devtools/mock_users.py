"""Seeded synthetic users for the mock OIDC provider. Groups follow group_mapping.default.json."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MockUser:
    username: str
    display_name: str
    groups: tuple[str, ...]
    summary: str

    @property
    def subject(self) -> str:
        return f"mock|{self.username}"

    @property
    def email(self) -> str:
        return f"{self.username}@ledgerlens.example"


MOCK_USERS: tuple[MockUser, ...] = (
    MockUser("admin", "Avery Admin", ("LL-Admins",), "Admin, all departments"),
    MockUser("owner.it", "Olivia Owner", ("LL-Owners-IT",), "Owner, IT"),
    MockUser("finance", "Felix Finance", ("LL-Finance",), "Finance, all departments"),
    MockUser("viewer.it", "Vera Viewer", ("LL-Viewers-IT",), "Viewer, IT"),
    MockUser("viewer.ops", "Omar Ops", ("LL-Viewers-OPS",), "Viewer, Operations"),
)

MOCK_USERS_BY_NAME = {u.username: u for u in MOCK_USERS}
