"""Vendors service: the vendor master, aliases, fuzzy match proposals and merges.

Other modules resolve printed vendor names with `resolve_vendor`. An exact match on a normalised
name or alias resolves at once; otherwise the closest vendor (RapidFuzz) is proposed and a person
accepts or rejects the proposal. Nothing is merged or aliased without a person, except exact
normalised matches.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from openpyxl import load_workbook
from sqlalchemy import Connection, RowMapping

from ledgerlens.core.authz import register_permission
from ledgerlens.core.errors import Conflict, NotFound, ValidationProblem
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import UnitOfWork, check_if_match, make_etag
from ledgerlens.modules.vendors import repository as repo
from ledgerlens.modules.vendors.domain import (
    PROPOSE_THRESHOLD,
    NameCandidate,
    best_match,
    normalize_name,
    parse_vendor_rows,
)

register_permission(
    "vendors:manage",
    "Import, create and merge vendors; accept or reject match proposals",
    ["Admin", "Finance"],
)

MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_IMPORT_ROWS = 20_000


@dataclass(frozen=True)
class Vendor:
    id: uuid.UUID
    name: str
    status: str
    merged_into_id: uuid.UUID | None
    country: str | None
    tax_id: str | None
    source: str
    alias_count: int
    pending_proposals: int
    created_at: datetime
    updated_at: datetime
    row_version: int

    @property
    def etag(self) -> str:
        return make_etag(self.id, self.row_version)

    @classmethod
    def from_row(cls, row: RowMapping) -> Vendor:
        return cls(
            id=row["id"],
            name=row["name"],
            status=row["status"],
            merged_into_id=row["merged_into_id"],
            country=row["country"],
            tax_id=row["tax_id"],
            source=row["source"],
            alias_count=int(row["alias_count"]),
            pending_proposals=int(row["pending_proposals"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            row_version=row["row_version"],
        )


@dataclass(frozen=True)
class Alias:
    id: uuid.UUID
    alias: str
    source: str
    created_at: datetime


@dataclass(frozen=True)
class Proposal:
    id: uuid.UUID
    alias: str
    vendor_id: uuid.UUID | None
    vendor_name: str | None
    score: float
    status: str
    source_type: str
    source_id: uuid.UUID | None
    occurrences: int
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    resolved_vendor_id: uuid.UUID | None
    created_at: datetime
    row_version: int

    @property
    def etag(self) -> str:
        return make_etag(self.id, self.row_version)

    @classmethod
    def from_row(cls, row: RowMapping) -> Proposal:
        return cls(
            id=row["id"],
            alias=row["alias"],
            vendor_id=row["vendor_id"],
            vendor_name=row["vendor_name"],
            score=float(row["score"]),
            status=row["status"],
            source_type=row["source_type"],
            source_id=row["source_id"],
            occurrences=row["occurrences"],
            decided_by=row["decided_by"],
            decided_at=row["decided_at"],
            resolved_vendor_id=row["resolved_vendor_id"],
            created_at=row["created_at"],
            row_version=row["row_version"],
        )


@dataclass(frozen=True)
class Resolution:
    """How a printed vendor name maps to the vendor master."""

    vendor_id: uuid.UUID | None
    status: Literal["confirmed", "proposed", "unknown"]
    score: float
    proposal_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ImportSummary:
    created: int
    existing: int
    aliases_added: int
    errors: list[dict[str, Any]]


# --------------------------------------------------------------------------- queries


def get_vendor(conn: Connection, vendor_id: uuid.UUID) -> Vendor:
    row = repo.get_vendor(conn, vendor_id)
    if row is None:
        raise NotFound("vendor not found", code="vendor.not_found")
    return Vendor.from_row(row)


def list_vendors(
    conn: Connection,
    *,
    q: str | None = None,
    status: str | None = None,
    after: tuple[str, uuid.UUID] | None = None,
    limit: int = 50,
) -> tuple[list[Vendor], tuple[str, uuid.UUID] | None]:
    rows = repo.list_vendors(conn, q=q, status=status, after=after, limit=limit + 1)
    page = rows[:limit]
    nxt = (str(page[-1]["sort_key"]), page[-1]["id"]) if len(rows) > limit and page else None
    return [Vendor.from_row(r) for r in page], nxt


def aliases(conn: Connection, vendor_id: uuid.UUID) -> list[Alias]:
    get_vendor(conn, vendor_id)
    return [
        Alias(r["id"], r["alias"], r["source"], r["created_at"])
        for r in repo.aliases_for(conn, vendor_id)
    ]


def vendor_names(conn: Connection, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    return repo.names_for(conn, ids)


def canonical_vendor_id(conn: Connection, vendor_id: uuid.UUID | None) -> uuid.UUID | None:
    """Follow merges to the surviving vendor."""
    current = vendor_id
    for _ in range(10):
        if current is None:
            return None
        target = repo.merged_into(conn, current)
        if target is None:
            return current
        current = target
    return current


def list_proposals(
    conn: Connection,
    *,
    status: str | None = "pending",
    after: tuple[str, uuid.UUID] | None = None,
    limit: int = 50,
) -> tuple[list[Proposal], tuple[str, uuid.UUID] | None]:
    rows = repo.list_proposals(conn, status=status, after=after, limit=limit + 1)
    page = rows[:limit]
    nxt = (
        (page[-1]["created_at"].isoformat(), page[-1]["id"]) if len(rows) > limit and page else None
    )
    return [Proposal.from_row(r) for r in page], nxt


def pending_proposal_count(conn: Connection) -> int:
    return repo.pending_count(conn)


# --------------------------------------------------------------------------- resolution


def resolve_vendor(
    conn: Connection,
    name: str | None,
    *,
    source_type: str,
    source_id: uuid.UUID | None = None,
    clock: Clock = system_clock,
) -> Resolution:
    """Map a printed vendor name to a vendor. Unconfirmed matches become pending proposals."""
    normalized = normalize_name(name)
    if not name or not normalized:
        return Resolution(None, "unknown", 0.0)
    exact = repo.find_exact(conn, normalized)
    if exact is not None:
        return Resolution(canonical_vendor_id(conn, exact), "confirmed", 100.0)
    candidates = [
        NameCandidate(r["vendor_id"], r["normalized"]) for r in repo.name_candidates(conn)
    ]
    match = best_match(normalized, candidates)
    now = clock.now()
    if match is not None and match.score >= PROPOSE_THRESHOLD:
        proposal = repo.upsert_proposal(
            conn,
            alias=name.strip(),
            normalized=normalized,
            vendor_id=match.vendor_id,
            score=match.score,
            source_type=source_type,
            source_id=source_id,
            now=now,
        )
        return Resolution(match.vendor_id, "proposed", match.score, proposal)
    proposal = repo.upsert_proposal(
        conn,
        alias=name.strip(),
        normalized=normalized,
        vendor_id=None,
        score=match.score if match else 0.0,
        source_type=source_type,
        source_id=source_id,
        now=now,
    )
    return Resolution(None, "unknown", match.score if match else 0.0, proposal)


# --------------------------------------------------------------------------- commands


def create_vendor(
    uow: UnitOfWork,
    *,
    name: str,
    country: str | None = None,
    tax_id: str | None = None,
    aliases_: list[str] | None = None,
    source: str = "manual",
    clock: Clock = system_clock,
) -> Vendor:
    clean = name.strip()
    normalized = normalize_name(clean)
    if not normalized:
        raise ValidationProblem([{"pointer": "/name", "detail": "Enter a vendor name."}])
    if repo.find_exact(uow.conn, normalized) is not None:
        raise Conflict(f"A vendor named like {clean} already exists.", code="vendor.duplicate")
    now = clock.now()
    vendor_id = repo.insert_vendor(
        uow.conn,
        name=clean,
        normalized=normalized,
        source=source,
        country=country,
        tax_id=tax_id,
        actor=uow.actor_id,
        now=now,
    )
    if vendor_id is None:
        raise Conflict(f"A vendor named like {clean} already exists.", code="vendor.duplicate")
    for alias in aliases_ or []:
        _add_alias(uow, vendor_id, alias, "manual", now)
    uow.audit("vendor.created", "vendor", vendor_id, after={"name": clean, "source": source})
    return get_vendor(uow.conn, vendor_id)


def _add_alias(
    uow: UnitOfWork, vendor_id: uuid.UUID, alias: str, source: str, now: datetime
) -> bool:
    normalized = normalize_name(alias)
    if not normalized:
        return False
    vendor = repo.get_vendor(uow.conn, vendor_id)
    if vendor is not None and vendor["normalized_name"] == normalized:
        return False  # the name itself already matches
    return repo.insert_alias(
        uow.conn,
        vendor_id=vendor_id,
        alias=alias.strip(),
        normalized=normalized,
        source=source,
        actor=uow.actor_id,
        now=now,
    )


def read_table(filename: str | None, data: bytes) -> list[list[Any]]:
    """Rows of the first sheet of an XLSX file, or of a CSV file."""
    if len(data) > MAX_IMPORT_BYTES:
        raise ValidationProblem(
            [{"pointer": "/file", "detail": "The file is larger than 5 MB."}],
            detail="The file is too large.",
        )
    if data[:4] == b"PK\x03\x04":
        try:
            workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # openpyxl raises many types for damaged files
            raise ValidationProblem(
                [{"pointer": "/file", "detail": "The workbook cannot be read."}]
            ) from exc
        sheet = workbook.worksheets[0]
        rows = [list(r) for r in sheet.iter_rows(values_only=True)]
        workbook.close()
        return rows[:MAX_IMPORT_ROWS]
    try:
        decoded = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        decoded = data.decode("latin-1")
    sample = decoded[:4096]
    try:
        dialect: Any = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [list(r) for r in csv.reader(io.StringIO(decoded), dialect)][:MAX_IMPORT_ROWS]


def import_vendors(
    uow: UnitOfWork, *, filename: str | None, data: bytes, clock: Clock = system_clock
) -> ImportSummary:
    """Load a vendor master (CSV or XLSX: name, aliases separated by ;, country, tax id)."""
    parsed = parse_vendor_rows(read_table(filename, data))
    created = existing = aliases_added = 0
    now = clock.now()
    for row in parsed.rows:
        normalized = normalize_name(row.name)
        vendor_id = repo.find_exact(uow.conn, normalized)
        if vendor_id is None:
            vendor_id = repo.insert_vendor(
                uow.conn,
                name=row.name,
                normalized=normalized,
                source="import",
                country=row.country,
                tax_id=row.tax_id,
                actor=uow.actor_id,
                now=now,
            )
            if vendor_id is None:
                existing += 1
                continue
            created += 1
        else:
            existing += 1
        for alias in row.aliases:
            aliases_added += _add_alias(uow, vendor_id, alias, "import", now)
    uow.audit(
        "vendor.imported",
        "vendor_import",
        None,
        after={
            "filename": filename,
            "created": created,
            "existing": existing,
            "aliasesAdded": aliases_added,
            "errors": len(parsed.errors),
        },
    )
    return ImportSummary(created, existing, aliases_added, parsed.errors)


def _load_proposal(uow: UnitOfWork, proposal_id: uuid.UUID, if_match: str | None) -> RowMapping:
    row = repo.get_proposal(uow.conn, proposal_id, lock=True)
    if row is None:
        raise NotFound("proposal not found", code="vendor.proposal_not_found")
    check_if_match(if_match, make_etag(row["id"], row["row_version"]))
    if row["status"] != "pending":
        raise Conflict("The proposal was already decided.", code="vendor.proposal_decided")
    return row


def accept_proposal(
    uow: UnitOfWork,
    proposal_id: uuid.UUID,
    *,
    if_match: str | None,
    vendor_id: uuid.UUID | None = None,
    clock: Clock = system_clock,
) -> Proposal:
    """Accept: the printed name becomes an alias of the proposed (or chosen) vendor, or a new
    vendor when the proposal has none."""
    row = _load_proposal(uow, proposal_id, if_match)
    now = clock.now()
    target = vendor_id or row["vendor_id"]
    if target is not None:
        target = canonical_vendor_id(uow.conn, target)
        vendor = repo.get_vendor(uow.conn, target) if target else None
        if vendor is None or target is None:
            raise ValidationProblem([{"pointer": "/vendorId", "detail": "Choose a vendor."}])
        _add_alias(uow, target, row["alias"], "confirmed", now)
        repo.touch_vendor(uow.conn, target, now)
    else:
        normalized = normalize_name(row["alias"])
        target = repo.find_exact(uow.conn, normalized) or repo.insert_vendor(
            uow.conn,
            name=row["alias"],
            normalized=normalized,
            source=row["source_type"] if row["source_type"] != "import" else "manual",
            country=None,
            tax_id=None,
            actor=uow.actor_id,
            now=now,
        )
    repo.decide_proposal(
        uow.conn,
        proposal_id,
        status="accepted",
        resolved_vendor_id=target,
        actor=uow.actor_id,
        now=now,
    )
    uow.audit(
        "vendor.proposal_accepted",
        "vendor",
        target,
        before={"alias": row["alias"], "proposedVendorId": row["vendor_id"]},
        after={"alias": row["alias"], "vendorId": target},
    )
    updated = repo.get_proposal(uow.conn, proposal_id)
    if updated is None:
        raise NotFound("proposal not found", code="vendor.proposal_not_found")
    return Proposal.from_row(updated)


def reject_proposal(
    uow: UnitOfWork, proposal_id: uuid.UUID, *, if_match: str | None, clock: Clock = system_clock
) -> Proposal:
    row = _load_proposal(uow, proposal_id, if_match)
    repo.decide_proposal(
        uow.conn,
        proposal_id,
        status="rejected",
        resolved_vendor_id=None,
        actor=uow.actor_id,
        now=clock.now(),
    )
    uow.audit(
        "vendor.proposal_rejected",
        "vendor_match_proposal",
        proposal_id,
        before={"alias": row["alias"], "proposedVendorId": row["vendor_id"]},
    )
    updated = repo.get_proposal(uow.conn, proposal_id)
    if updated is None:
        raise NotFound("proposal not found", code="vendor.proposal_not_found")
    return Proposal.from_row(updated)


def merge_vendors(
    uow: UnitOfWork,
    target_id: uuid.UUID,
    *,
    source_id: uuid.UUID,
    if_match: str | None,
    clock: Clock = system_clock,
) -> Vendor:
    """Merge `source_id` into `target_id`: aliases move, the source name becomes an alias and
    the source is kept as `merged` (never deleted)."""
    if target_id == source_id:
        raise ValidationProblem(
            [{"pointer": "/sourceVendorId", "detail": "Choose a different vendor."}]
        )
    target = repo.get_vendor(uow.conn, target_id, lock=True)
    source = repo.get_vendor(uow.conn, source_id, lock=True)
    if target is None or source is None:
        raise NotFound("vendor not found", code="vendor.not_found")
    check_if_match(if_match, make_etag(target["id"], target["row_version"]))
    if target["status"] != "active" or source["status"] != "active":
        raise Conflict("Only active vendors can be merged.", code="vendor.not_active")
    now = clock.now()
    moved = repo.move_aliases(uow.conn, source_id, target_id, uow.actor_id, now)
    repo.mark_merged(uow.conn, source_id, target_id, uow.actor_id, now)
    _add_alias(uow, target_id, source["name"], "merge", now)
    repo.touch_vendor(uow.conn, target_id, now)
    uow.audit(
        "vendor.merged",
        "vendor",
        target_id,
        before={"sourceVendorId": source_id, "sourceName": source["name"]},
        after={"targetVendorId": target_id, "targetName": target["name"], "aliasesMoved": moved},
    )
    return get_vendor(uow.conn, target_id)


__all__ = [
    "Alias",
    "ImportSummary",
    "Proposal",
    "Resolution",
    "Vendor",
    "accept_proposal",
    "aliases",
    "canonical_vendor_id",
    "create_vendor",
    "get_vendor",
    "import_vendors",
    "list_proposals",
    "list_vendors",
    "merge_vendors",
    "normalize_name",
    "pending_proposal_count",
    "read_table",
    "reject_proposal",
    "resolve_vendor",
    "vendor_names",
]
