"""Connector sources: the local drop folder and fixture-driven mocks of SharePoint/OneDrive
(Graph delta), a mailbox (attachments), ManageEngine ServiceDesk Plus (contracts, read-only) and
the PPM system (projects and codes, read-only).

The mocks replay JSON fixtures from CONNECTOR_FIXTURES_PATH (default `samples/connectors/`) and
read the files they refer to from CONNECTOR_FIXTURE_FILES_PATH (the generated samples). They
behave like the real APIs where it matters for the sync:

- paging (`pageSize`) with a cursor after every page;
- access tokens that expire after `tokenLifetimeCalls` calls (the sync refreshes and repeats);
- scripted failures (`simulate`: `[{"call": 2, "error": "throttled", "retryAfter": 30}]`) for
  `token_expired`, `throttled`, `delta_expired` and `unavailable`;
- delta tokens older than `oldestValidChange` answer 410 (full resync).

Every call is recorded in `calls` (method and path) so tests can check the sources are only read.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ledgerlens.core.config import Settings, resolve_path
from ledgerlens.modules.connectors.domain import (
    ChangeBatch,
    ChangeItem,
    Connector,
    ConnectorMisconfigured,
    DeltaTokenExpired,
    FetchedFile,
    SourceUnavailable,
    Throttled,
    TokenExpired,
    parse_retry_after,
    safe_fixture_name,
)

MAX_FILE_BYTES = 200 * 1024 * 1024


def _inside(root: Path, relative: str) -> Path:
    """Resolve `relative` under `root`; refuse anything that escapes it."""
    if not relative or relative.startswith(("/", "\\")):
        raise ConnectorMisconfigured(f"invalid file reference {relative!r}")
    base = root.resolve()
    path = (base / relative).resolve()
    if base != path and base not in path.parents:
        raise ConnectorMisconfigured(f"file reference outside the source: {relative!r}")
    return path


def _read_file(path: Path) -> bytes:
    if not path.is_file():
        raise ConnectorMisconfigured(f"file not found: {path.name} (run `make samples`)")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ConnectorMisconfigured(f"file too large: {path.name}")
    return path.read_bytes()


# --------------------------------------------------------------------------- drop folder


class DropFolderSource:
    """PDFs and images dropped into a local folder (top level only; hidden files and symlinks
    are ignored). Every sync lists the whole folder; files already imported are recognised by
    name and version (size and modification time), so the cursor is informational."""

    kind = "drop_folder"

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[str] = []

    def refresh_token(self) -> None:
        return None

    def list_changes(self, since: str | None) -> ChangeBatch:
        self.calls.append(f"LIST {self.root.name}")
        self.root.mkdir(parents=True, exist_ok=True)
        items: list[ChangeItem] = []
        for path in sorted(self.root.iterdir(), key=lambda p: p.name):
            if path.name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
            items.append(
                ChangeItem(
                    external_id=path.name,
                    version=f"{stat.st_size}-{stat.st_mtime_ns}",
                    name=path.name,
                    data={"path": path.name, "size": stat.st_size},
                )
            )
        return ChangeBatch(tuple(items), cursor=f"listed:{len(items)}", has_more=False)

    def fetch(self, item: ChangeItem) -> FetchedFile:
        self.calls.append(f"READ {item.external_id}")
        path = _inside(self.root, str(item.data.get("path", "")))
        if path.parent != self.root.resolve():
            raise ConnectorMisconfigured("drop-folder items must be at the top level")
        return FetchedFile(path.name, _read_file(path))


# --------------------------------------------------------------------------- fixture mocks


_ERRORS: dict[str, Callable[[Mapping[str, Any]], Exception]] = {
    "token_expired": lambda f: TokenExpired("401 InvalidAuthenticationToken"),
    "throttled": lambda f: Throttled(
        None
        if f.get("retryAfter") is None
        else parse_retry_after(f["retryAfter"], datetime.now(UTC), default=0),
        "429 Too Many Requests",
    ),
    "delta_expired": lambda f: DeltaTokenExpired("410 resyncRequired"),
    "unavailable": lambda f: SourceUnavailable("503 Service Unavailable"),
}


class FixtureSource:
    kind = "fixture"

    def __init__(
        self,
        fixture: Mapping[str, Any],
        *,
        files_root: Path,
        failures: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        self.fixture = fixture
        self.files_root = files_root
        self.page_size = max(1, int(fixture.get("pageSize", 50)))
        self.token_lifetime = int(fixture.get("tokenLifetimeCalls", 0))
        scripted = [*fixture.get("simulate", []), *failures]
        self._failures: dict[int, Mapping[str, Any]] = {int(f["call"]): f for f in scripted}
        for spec in self._failures.values():
            if spec.get("error") not in _ERRORS:
                raise ConnectorMisconfigured(f"unknown simulated error {spec.get('error')!r}")
        self.calls: list[str] = []
        self.token_refreshes = 0
        self._calls_on_token = 0

    def list_changes(self, since: str | None) -> ChangeBatch:
        raise NotImplementedError

    def refresh_token(self) -> None:
        # The OAuth token endpoint, not the source's data API.
        self.token_refreshes += 1
        self._calls_on_token = 0

    def _call(self, path: str) -> None:
        self.calls.append(f"GET {path}")
        failure = self._failures.pop(len(self.calls), None)
        if failure is not None:
            raise _ERRORS[str(failure["error"])](failure)
        if self.token_lifetime:
            self._calls_on_token += 1
            if self._calls_on_token > self.token_lifetime:
                raise TokenExpired("401 InvalidAuthenticationToken: lifetime validation failed")

    def fetch(self, item: ChangeItem) -> FetchedFile:
        self._call(f"/items/{item.external_id}/content")
        reference = str(item.data.get("file", ""))
        return FetchedFile(item.name, _read_file(_inside(self.files_root, reference)))

    # Keyset paging over records sorted by (key, id); cursor "<prefix>:<key>|<id>".
    def _page_after(
        self,
        rows: list[Mapping[str, Any]],
        since: str | None,
        prefix: str,
        key: str,
        id_key: str,
    ) -> tuple[list[Mapping[str, Any]], str | None, bool]:
        ordered = sorted(rows, key=lambda r: (str(r[key]), str(r[id_key])))
        if since is not None:
            head, _, rest = since.partition(":")
            last_key, sep, last_id = rest.partition("|")
            if head != prefix or not sep:
                raise DeltaTokenExpired(f"unrecognised cursor {since!r}")
            ordered = [r for r in ordered if (str(r[key]), str(r[id_key])) > (last_key, last_id)]
        page = ordered[: self.page_size]
        has_more = len(ordered) > len(page)
        cursor = since
        if page:
            last = page[-1]
            cursor = f"{prefix}:{last[key]}|{last[id_key]}"
        return page, cursor, has_more


class SharePointDeltaSource(FixtureSource):
    """A document library through the Graph delta API: `changes` are numbered; the delta token
    is `delta:<last change>`. A first sync (no token) lists the latest version of every item."""

    kind = "sharepoint"

    def list_changes(self, since: str | None) -> ChangeBatch:
        drive = self.fixture.get("drive", "drive")
        self._call(f"/drives/{drive}/root/delta" + (f"?token={since}" if since else ""))
        changes = sorted(self.fixture.get("changes", []), key=lambda c: int(c["change"]))
        last_seen = 0
        if since is None:
            latest: dict[str, Mapping[str, Any]] = {}
            for change in changes:
                latest[str(change["id"])] = change
            pool = sorted(
                (c for c in latest.values() if not c.get("deleted")), key=lambda c: int(c["change"])
            )
        else:
            head, _, number = since.partition(":")
            if head != "delta" or not number.isdigit():
                raise DeltaTokenExpired(f"unrecognised delta token {since!r}")
            last_seen = int(number)
            if last_seen < int(self.fixture.get("oldestValidChange", 0)):
                raise DeltaTokenExpired("410 resyncRequired: the delta token has expired")
            pool = [c for c in changes if int(c["change"]) > last_seen]
        page = pool[: self.page_size]
        has_more = len(pool) > len(page)
        last = int(page[-1]["change"]) if page else last_seen
        items = tuple(
            ChangeItem(
                external_id=str(c["id"]),
                version=f"deleted-{c['change']}" if c.get("deleted") else str(c["eTag"]),
                name=str(c.get("name", c["id"])),
                deleted=bool(c.get("deleted")),
                data={"file": c.get("file", ""), "path": c.get("path", "")},
            )
            for c in page
        )
        if not page and since is None:
            last = max((int(c["change"]) for c in changes), default=0)
        return ChangeBatch(items, cursor=f"delta:{last}", has_more=has_more)


class MailboxSource(FixtureSource):
    """Attachments of messages in a shared mailbox folder, in received order."""

    kind = "mailbox"

    def list_changes(self, since: str | None) -> ChangeBatch:
        mailbox = self.fixture.get("mailbox", "mailbox")
        self._call(f"/users/{mailbox}/mailFolders/inbox/messages")
        page, cursor, has_more = self._page_after(
            list(self.fixture.get("messages", [])), since, "received", "receivedAt", "id"
        )
        items: list[ChangeItem] = []
        for message in page:
            for attachment in message.get("attachments", []):
                items.append(
                    ChangeItem(
                        external_id=f"{message['id']}/{attachment['id']}",
                        version=str(attachment.get("version", "1")),
                        name=str(attachment["name"]),
                        data={
                            "file": attachment.get("file", ""),
                            "inline": bool(attachment.get("inline")),
                            "subject": message.get("subject", ""),
                            "from": message.get("from", ""),
                        },
                    )
                )
        return ChangeBatch(tuple(items), cursor=cursor, has_more=has_more)


class ManageEngineSource(FixtureSource):
    """ServiceDesk Plus contracts (read-only): the attached contract documents."""

    kind = "manageengine"

    def list_changes(self, since: str | None) -> ChangeBatch:
        self._call("/api/v3/contracts")
        page, cursor, has_more = self._page_after(
            list(self.fixture.get("contracts", [])), since, "updated", "updatedAt", "id"
        )
        items = tuple(
            ChangeItem(
                external_id=f"{contract['id']}/{attachment['id']}",
                version=str(attachment.get("version", "1")),
                name=str(attachment["name"]),
                data={"file": attachment.get("file", ""), "contract": contract.get("name", "")},
            )
            for contract in page
            for attachment in contract.get("attachments", [])
        )
        return ChangeBatch(items, cursor=cursor, has_more=has_more)


class PpmSource(FixtureSource):
    """Projects and project codes from the PPM system (read-only records, no files)."""

    kind = "ppm"

    def list_changes(self, since: str | None) -> ChangeBatch:
        self._call("/api/projects")
        page, cursor, has_more = self._page_after(
            list(self.fixture.get("projects", [])), since, "updated", "updatedAt", "code"
        )
        items = tuple(
            ChangeItem(
                external_id=str(p["code"]),
                version=str(p.get("version", p["updatedAt"])),
                name=str(p.get("name", p["code"])),
                item_kind="record",
                data={
                    "code": p["code"],
                    "name": p.get("name", p["code"]),
                    "department": p.get("department"),
                    "status": p.get("status", "active"),
                    "manager": p.get("manager"),
                },
            )
            for p in page
        )
        return ChangeBatch(items, cursor=cursor, has_more=has_more)

    def fetch(self, item: ChangeItem) -> FetchedFile:
        raise ConnectorMisconfigured("PPM items are records, not files")


FIXTURE_SOURCES: dict[str, type[FixtureSource]] = {
    "sharepoint": SharePointDeltaSource,
    "mailbox": MailboxSource,
    "manageengine": ManageEngineSource,
    "ppm": PpmSource,
}


def load_fixture(settings: Settings, name: str) -> dict[str, Any]:
    if not safe_fixture_name(name):
        raise ConnectorMisconfigured(f"invalid fixture name {name!r}")
    path = resolve_path(settings.connector_fixtures_path) / name
    if not path.is_file():
        raise ConnectorMisconfigured(f"connector fixture not found: {name}")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def build_source(kind: str, config: Mapping[str, Any], settings: Settings) -> Connector:
    """The source for a connector row (`kind` and its `config`)."""
    if kind == "drop_folder":
        folder = str(config.get("folder", ""))
        if not safe_fixture_name(folder):
            raise ConnectorMisconfigured(f"invalid drop folder name {folder!r}")
        return DropFolderSource(resolve_path(settings.connector_drop_folder_path) / folder)
    source_type = FIXTURE_SOURCES.get(kind)
    if source_type is None:
        raise ConnectorMisconfigured(f"unknown connector kind {kind!r}")
    fixture = load_fixture(settings, str(config.get("fixture", f"{kind}.json")))
    return source_type(
        fixture,
        files_root=resolve_path(settings.connector_fixture_files_path),
        failures=list(config.get("simulate", [])),
    )


SourceFactory = Callable[[str, Mapping[str, Any], Settings], Connector]
