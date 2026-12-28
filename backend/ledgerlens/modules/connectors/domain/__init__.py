"""Connector protocol, change items, source errors and the pure rules of a sync.

A connector lists changes since a cursor and fetches the files it reported:

    batch = connector.list_changes(since=cursor)   # ChangeBatch(items, cursor, has_more)
    file = connector.fetch(item)                    # FetchedFile(filename, content)

Sources are read-only: the protocol has no method that writes to the source system.

Source errors are typed so the sync can react the same way for every connector:

- `TokenExpired`: refresh the access token once and repeat the call.
- `Throttled`: stop, keep the cursor, retry after the source's Retry-After.
- `DeltaTokenExpired`: the saved cursor is too old; list everything again (full resync). Items
  already imported are recognised by external id and version and skipped.
- `SourceUnavailable`: the source is down; the job retries with backoff, and the connector is
  marked degraded, then error after repeated failures.
- `ConnectorMisconfigured`: retrying cannot help (bad fixture, missing folder).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import PurePosixPath
from typing import Any, Literal, Protocol

CONNECTOR_KINDS = ("drop_folder", "sharepoint", "mailbox", "manageengine", "ppm")
ConnectorKind = Literal["drop_folder", "sharepoint", "mailbox", "manageengine", "ppm"]
CONNECTOR_STATUSES = ("idle", "syncing", "ok", "throttled", "degraded", "error")
ItemKind = Literal["file", "record"]

#: File types the document intake accepts (it checks the real type from the bytes as well).
ALLOWED_EXTENSIONS = frozenset({".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".docx", ".xlsx"})
#: Consecutive failed runs before a degraded connector is shown as error.
ERROR_AFTER_FAILURES = 3
MAX_RETRY_AFTER_SECONDS = 6 * 3600


@dataclass(frozen=True)
class ChangeItem:
    external_id: str
    version: str
    name: str
    item_kind: ItemKind = "file"
    deleted: bool = False
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChangeBatch:
    items: tuple[ChangeItem, ...]
    #: The cursor to store once every item of this batch is handled.
    cursor: str | None
    has_more: bool


@dataclass(frozen=True)
class FetchedFile:
    filename: str
    content: bytes


class Connector(Protocol):
    kind: str

    def list_changes(self, since: str | None) -> ChangeBatch: ...

    def fetch(self, item: ChangeItem) -> FetchedFile: ...

    def refresh_token(self) -> None: ...


class ConnectorError(Exception):
    code = "connector.error"
    retryable = True


class TokenExpired(ConnectorError):
    code = "connector.token_expired"


class Throttled(ConnectorError):
    code = "connector.throttled"

    def __init__(
        self, retry_after_seconds: float | None, message: str = "throttled by the source"
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class DeltaTokenExpired(ConnectorError):
    code = "connector.delta_expired"


class SourceUnavailable(ConnectorError):
    code = "connector.source_unavailable"


class ConnectorMisconfigured(ConnectorError):
    code = "connector.misconfigured"
    retryable = False


@dataclass
class SyncStats:
    pages: int = 0
    seen: int = 0
    imported: int = 0
    duplicates: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed: int = 0
    deleted: int = 0
    records: int = 0
    token_refreshes: int = 0
    full_resyncs: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "pages": self.pages,
            "seen": self.seen,
            "imported": self.imported,
            "duplicates": self.duplicates,
            "unchanged": self.unchanged,
            "skipped": self.skipped,
            "failed": self.failed,
            "deleted": self.deleted,
            "records": self.records,
            "tokenRefreshes": self.token_refreshes,
            "fullResyncs": self.full_resyncs,
        }


def parse_retry_after(value: str | float | int | None, now: datetime, default: float) -> float:
    """Seconds to wait from a Retry-After value (seconds or an HTTP date), capped at 6 hours."""
    if value is None or value == "":
        return float(default)
    if isinstance(value, int | float):
        seconds = float(value)
    else:
        text = str(value).strip()
        try:
            seconds = float(text)
        except ValueError:
            try:
                when = parsedate_to_datetime(text)
            except (TypeError, ValueError):
                return float(default)
            seconds = (when - now).total_seconds()
    return min(max(seconds, 0.0), MAX_RETRY_AFTER_SECONDS)


def status_after_failure(consecutive_failures: int) -> str:
    """degraded for the first failures in a row, error once they keep happening."""
    return "error" if consecutive_failures >= ERROR_AFTER_FAILURES else "degraded"


def file_allowed(name: str) -> bool:
    return PurePosixPath(name.lower()).suffix in ALLOWED_EXTENSIONS


def safe_fixture_name(name: str) -> bool:
    """Fixture and folder names are plain names: no separators, no parent references."""
    return bool(name) and "/" not in name and "\\" not in name and not name.startswith(".")


__all__ = [
    "ALLOWED_EXTENSIONS",
    "CONNECTOR_KINDS",
    "CONNECTOR_STATUSES",
    "ChangeBatch",
    "ChangeItem",
    "Connector",
    "ConnectorError",
    "ConnectorKind",
    "ConnectorMisconfigured",
    "DeltaTokenExpired",
    "FetchedFile",
    "SourceUnavailable",
    "SyncStats",
    "Throttled",
    "TokenExpired",
    "file_allowed",
    "parse_retry_after",
    "safe_fixture_name",
    "status_after_failure",
]
