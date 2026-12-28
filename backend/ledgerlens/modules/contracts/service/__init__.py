"""Contracts service: pipeline steps that turn a classified document into a contract version,
queries for the API, field edits with optimistic concurrency, and the review queue.

Every extracted value carries page, exact quote and bounding box; values whose quote cannot be
verified are stored as null with the model's proposal kept for the reviewer.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import Connection, RowMapping

from ledgerlens.ai.extraction import ExtractedDocument, PageText, find_quote
from ledgerlens.ai.extraction.blocks import (
    DOCUMENT_ID,
    PageLike,
    PromptInputs,
    extract_contract_inputs,
    summary_inputs,
)
from ledgerlens.ai.model_client import ModelClient
from ledgerlens.ai.prompts import DocumentBlock, load_prompt
from ledgerlens.ai.types import ProviderNotConfigured, RecordingNotFound
from ledgerlens.ai.usage import price_for
from ledgerlens.core import jobs
from ledgerlens.core.audit import write_audit
from ledgerlens.core.authz import register_permission
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.errors import NotFound, ValidationProblem
from ledgerlens.core.ids import new_id
from ledgerlens.core.storage import ObjectStore
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import UnitOfWork, check_if_match, make_etag
from ledgerlens.modules.contracts import repository as repo
from ledgerlens.modules.contracts.domain.fields import (
    EXTRACTION_SCHEMA_VERSION,
    FIELD_NAMES,
    FIELD_SPECS,
    FIELDS_BY_NAME,
    FieldSpec,
    FieldValueError,
    second_reading_agrees,
    validate_json_value,
)
from ledgerlens.modules.contracts.domain.long_document import (
    LongDocumentPlan,
    Part,
    detect_agreements,
    estimate_cost,
    merge_parts,
    plan_long_document,
)
from ledgerlens.modules.contracts.domain.precedence import (
    EffectiveValue,
    VersionValues,
    effective_values,
    family_key,
    version_order_key,
)
from ledgerlens.modules.contracts.domain.renewal import notice_deadline, term_status
from ledgerlens.modules.contracts.domain.summary import (
    SECTION_KEYS,
    SUMMARY_SECTIONS,
    faithfulness,
    offline_sections,
    summary_status,
)
from ledgerlens.modules.contracts.domain.verification import (
    Located,
    Verification,
    VerifiedClause,
    VerifiedField,
    verify_extraction,
)
from ledgerlens.modules.contracts.repository import ContractFilters
from ledgerlens.modules.documents import service as documents_service

register_permission(
    "contracts:edit",
    "Correct and confirm extracted contract values in your departments",
    ["Admin", "Owner", "Finance"],
)

EXTRACT_PROMPT = ("extract_contract", "v1")


# --------------------------------------------------------------------------- quote location


def locator_for(document: ExtractedDocument) -> Callable[[str, int | None], Located | None]:
    """Find a quote on the document; the bounding box JSON includes per-line boxes and the page
    size so the viewer can scale the highlight."""

    def locate(quote: str, page_hint: int | None) -> Located | None:
        match = find_quote(document, quote, page_hint=page_hint)
        if match is None:
            return None
        page = document.page(match.page_number)
        bbox = {
            **match.bbox.to_json(),
            "lines": [b.to_json() for b in match.line_boxes],
            "pageWidth": round(page.width, 2),
            "pageHeight": round(page.height, 2),
        }
        return Located(match.page_number, bbox, match.method)

    return locate


# --------------------------------------------------------------------------- long documents

LONG_PART_PROMPT = ("extract_contract_part", "v1")


def long_document_plan(pages: Sequence[PageLike], settings: Settings) -> LongDocumentPlan:
    """The part plan of a long contract (shared by the pipeline, `make eval` and recorders)."""
    return plan_long_document(
        [(p.page_number, p.text) for p in pages], FIELD_NAMES, settings.long_document_part_chars
    )


def long_part_inputs(
    plan: LongDocumentPlan, part: Part, *, contract_type_hint: str | None
) -> PromptInputs:
    """Inputs of `extract_contract_part.v1`: the part's pages plus the definitions found
    elsewhere in the document, as untrusted blocks."""
    own = set(part.sections)
    definitions: dict[int, list[str]] = {}
    for section in plan.definitions:
        if section in own:
            continue
        for page, text in section.lines:
            definitions.setdefault(page, []).append(text)
    blocks = [
        DocumentBlock("definitions", "\n".join(lines), page=page)
        for page, lines in sorted(definitions.items())
    ]
    blocks += [DocumentBlock(DOCUMENT_ID, text, page=page) for page, text in part.pages()]
    kind = "an amendment" if part.kind == "amendment" else "agreement text"
    label = (
        f"part {part.index + 1} of {len(plan.parts)} ({kind}, pages {part.first_page} to"
        f" {part.last_page})"
    )
    return PromptInputs(
        {
            "part_label": label,
            "contract_type_hint": contract_type_hint or "unknown",
            "field_names": ", ".join(plan.routes.get(part.index, ())),
        },
        blocks,
    )


def apply_conflicts(
    fields: list[VerifiedField], conflicts: list[dict[str, Any]], document: ExtractedDocument
) -> list[VerifiedField]:
    """Fields with different values in different parts go to review; every candidate quote is
    kept (with its highlight box when the quote is on the document)."""
    by_name = {c["field"]: c for c in conflicts}
    locate = locator_for(document)
    out = []
    for item in fields:
        conflict = by_name.get(item.name)
        if conflict is None:
            out.append(item)
            continue
        candidates = []
        for candidate in conflict["candidates"]:
            located = (
                locate(candidate["quote"], candidate.get("page"))
                if candidate.get("quote")
                else None
            )
            candidates.append(
                {
                    **candidate,
                    "page": located.page if located else candidate.get("page"),
                    "bbox": located.bbox if located else None,
                    "verified": located is not None,
                }
            )
        out.append(
            replace(
                item,
                status="needs_review",
                reasons=(*item.reasons, "conflicting_values"),
                factors={
                    **item.factors,
                    "conflicts": candidates,
                    "conflictResolution": conflict["resolution"],
                },
            )
        )
    return out


# --------------------------------------------------------------------------- views


@dataclass(frozen=True)
class ContractSummary:
    id: uuid.UUID
    document_id: uuid.UUID
    department_id: uuid.UUID
    department_code: str
    department_name: str
    filename: str
    page_count: int | None
    family_id: uuid.UUID
    version_no: int
    version_count: int
    is_head: bool
    status: str
    title: str | None
    contract_number: str | None
    contract_type: str | None
    document_kind: str | None
    vendor_name: str | None
    customer_name: str | None
    effective_date: date | None
    end_date: date | None
    renewal_date: date | None
    notice_deadline: date | None
    term_status: str
    auto_renew: bool | None
    renewal_term_months: int | None
    notice_period_days: int | None
    annual_value: dict[str, str] | None
    payment_terms_days: int | None
    governing_law: str | None
    min_confidence: Decimal | None
    review_count: int
    model_id: str | None
    prompt_version: str | None
    extraction_schema_version: str
    created_at: datetime
    updated_at: datetime
    row_version: int

    @property
    def etag(self) -> str:
        return make_etag(self.id, self.row_version)

    @classmethod
    def from_row(cls, row: RowMapping, today: date) -> ContractSummary:
        amount = row["annual_value_amount"]
        renewal = row["renewal_date"]
        return cls(
            id=row["id"],
            document_id=row["document_id"],
            department_id=row["department_id"],
            department_code=row["department_code"],
            department_name=row["department_name"],
            filename=row["filename"],
            page_count=row["page_count"],
            family_id=row["family_id"],
            version_no=row["version_no"],
            version_count=int(row["version_count"]),
            is_head=row["is_head"],
            status=row["status"],
            title=row["title"],
            contract_number=row["contract_number"],
            contract_type=row["contract_type"],
            document_kind=row["document_kind"],
            vendor_name=row["vendor_name"],
            customer_name=row["customer_name"],
            effective_date=row["effective_date"],
            end_date=row["end_date"],
            renewal_date=renewal,
            notice_deadline=notice_deadline(renewal, row["notice_period_days"]),
            term_status=term_status(renewal, today),
            auto_renew=row["auto_renew"],
            renewal_term_months=row["renewal_term_months"],
            notice_period_days=row["notice_period_days"],
            annual_value=(
                {"amount": f"{amount:.4f}", "currency": row["annual_value_currency"]}
                if amount is not None
                else None
            ),
            payment_terms_days=row["payment_terms_days"],
            governing_law=row["governing_law"],
            min_confidence=row["min_confidence"],
            review_count=row["review_count"],
            model_id=row["model_id"],
            prompt_version=row["prompt_version"],
            extraction_schema_version=row["extraction_schema_version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            row_version=row["row_version"],
        )


@dataclass(frozen=True)
class ContractField:
    id: uuid.UUID
    contract_id: uuid.UUID
    name: str
    label: str
    value_type: str
    key: bool
    value: Any
    page: int | None
    quote: str | None
    bbox: dict[str, Any] | None
    confidence: Decimal
    confidence_factors: dict[str, Any]
    model_id: str | None
    prompt_version: str | None
    input_hash: str | None
    source: str
    status: str
    review_reasons: list[str]
    proposed_value: Any
    proposed_page: int | None
    proposed_quote: str | None
    updated_at: datetime
    row_version: int
    inherited: EffectiveValue | None = None

    @property
    def etag(self) -> str:
        return make_etag(self.id, self.row_version)

    @classmethod
    def from_row(cls, row: RowMapping, inherited: EffectiveValue | None = None) -> ContractField:
        spec = FIELDS_BY_NAME.get(row["name"])
        return cls(
            id=row["id"],
            contract_id=row["contract_id"],
            name=row["name"],
            label=spec.label if spec else row["name"],
            value_type=row["value_type"],
            key=spec.key if spec else False,
            value=row["value"],
            page=row["page"],
            quote=row["quote"],
            bbox=row["bbox"],
            confidence=row["confidence"],
            confidence_factors=row["confidence_factors"] or {},
            model_id=row["model_id"],
            prompt_version=row["prompt_version"],
            input_hash=row["input_hash"],
            source=row["source"],
            status=row["status"],
            review_reasons=list(row["review_reasons"] or []),
            proposed_value=row["proposed_value"],
            proposed_page=row["proposed_page"],
            proposed_quote=row["proposed_quote"],
            updated_at=row["updated_at"],
            row_version=row["row_version"],
            inherited=inherited,
        )


@dataclass(frozen=True)
class ReviewItem:
    field: ContractField
    contract_title: str | None
    vendor_name: str | None
    version_no: int
    document_id: uuid.UUID
    department_id: uuid.UUID
    department_name: str
    filename: str
    created_at: datetime


@dataclass(frozen=True)
class HistoryEntry:
    id: uuid.UUID
    occurred_at: datetime
    action: str
    actor_user_id: uuid.UUID | None
    actor_name: str | None
    before: Any
    after: Any
    request_id: str | None


# --------------------------------------------------------------------------- queries


def get_contract(conn: Connection, contract_id: uuid.UUID, today: date) -> ContractSummary:
    row = repo.get_contract(conn, contract_id, today)
    if row is None:
        raise NotFound("contract not found", code="contract.not_found")
    return ContractSummary.from_row(row, today)


def contract_for_document(conn: Connection, document_id: uuid.UUID) -> uuid.UUID | None:
    return repo.contract_id_for_document(conn, document_id)


def list_contracts(
    conn: Connection,
    filters: ContractFilters,
    *,
    sort: str,
    descending: bool,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
    today: date,
) -> tuple[list[ContractSummary], tuple[str, uuid.UUID] | None]:
    rows = repo.list_contracts(
        conn, filters, sort=sort, descending=descending, after=after, limit=limit + 1, today=today
    )
    page = rows[:limit]
    next_position = None
    if len(rows) > limit and page:
        last = page[-1]
        next_position = (str(last["sort_key"]), last["id"])
    return [ContractSummary.from_row(r, today) for r in page], next_position


def versions(conn: Connection, contract_id: uuid.UUID, today: date) -> list[ContractSummary]:
    contract = get_contract(conn, contract_id, today)
    return [
        ContractSummary.from_row(r, today)
        for r in repo.family_contracts(conn, contract.family_id, today)
    ]


def fields(conn: Connection, contract_id: uuid.UUID, today: date) -> list[ContractField]:
    """Fields of one version, with the value inherited from other versions where this version
    states nothing (for example an amendment that only changes the price)."""
    contract = get_contract(conn, contract_id, today)
    family = list(repo.family_contracts(conn, contract.family_id, today))
    upto = [r for r in family if r["version_no"] <= contract.version_no]
    rows = repo.fields_for(conn, [r["id"] for r in upto])
    by_contract: dict[uuid.UUID, dict[str, Any]] = {r["id"]: {} for r in upto}
    for row in rows:
        by_contract[row["contract_id"]][row["name"]] = row["value"]
    effective = effective_values(
        [VersionValues(r["id"], r["version_no"], by_contract[r["id"]]) for r in upto]
    )
    own = [r for r in rows if r["contract_id"] == contract_id]
    order = {name: i for i, name in enumerate(FIELD_NAMES)}
    result = []
    for row in sorted(own, key=lambda r: order.get(r["name"], 999)):
        candidate = effective.get(row["name"])
        inherited = (
            candidate if candidate is not None and candidate.contract_id != contract_id else None
        )
        result.append(ContractField.from_row(row, inherited))
    return result


def clauses(conn: Connection, contract_id: uuid.UUID, today: date) -> list[dict[str, Any]]:
    get_contract(conn, contract_id, today)
    return [dict(r) for r in repo.clauses_for(conn, contract_id)]


def history(
    conn: Connection, contract_id: uuid.UUID, today: date, limit: int = 200
) -> list[HistoryEntry]:
    get_contract(conn, contract_id, today)
    return [
        HistoryEntry(
            id=r["id"],
            occurred_at=r["occurred_at"],
            action=r["action"],
            actor_user_id=r["actor_user_id"],
            actor_name=r["actor_name"],
            before=r["before"],
            after=r["after"],
            request_id=r["request_id"],
        )
        for r in repo.history_for(conn, contract_id, limit)
    ]


def review_queue(
    conn: Connection,
    *,
    department_id: uuid.UUID | None,
    field_name: str | None,
    q: str | None,
    after: tuple[str, uuid.UUID] | None,
    limit: int,
) -> tuple[list[ReviewItem], tuple[str, uuid.UUID] | None]:
    rows = repo.review_queue(
        conn, department_id=department_id, field_name=field_name, q=q, after=after, limit=limit + 1
    )
    page = rows[:limit]
    items = [
        ReviewItem(
            field=ContractField.from_row(r),
            contract_title=r["contract_title"],
            vendor_name=r["vendor_name"],
            version_no=r["version_no"],
            document_id=r["document_id"],
            department_id=r["department_id"],
            department_name=r["department_name"],
            filename=r["filename"],
            created_at=r["created_at"],
        )
        for r in page
    ]
    next_position = None
    if len(rows) > limit and page:
        next_position = (str(page[-1]["confidence"]), page[-1]["id"])
    return items, next_position


def review_total(conn: Connection) -> int:
    return repo.review_count(conn)


# --------------------------------------------------------------------------- family summaries


def _summary_values(effective: dict[str, EffectiveValue]) -> dict[str, Any]:
    def value(name: str) -> Any:
        item = effective.get(name)
        return item.value if item else None

    money = value("annual_value")
    return {
        "title": value("title"),
        "contract_number": value("contract_number"),
        "contract_type": value("contract_type"),
        "document_kind": value("document_kind"),
        "vendor_name": value("vendor_name"),
        "customer_name": value("customer_name"),
        "effective_date": _date(value("effective_date")),
        "end_date": _date(value("end_date")),
        "auto_renew": value("auto_renew"),
        "renewal_term_months": value("renewal_term_months"),
        "notice_period_days": value("notice_period_days"),
        "annual_value_amount": Decimal(money["amount"]) if money else None,
        "annual_value_currency": money["currency"] if money else None,
        "payment_terms_days": value("payment_terms_days"),
        "governing_law": value("governing_law"),
    }


def _date(value: Any) -> date | None:
    return date.fromisoformat(value) if isinstance(value, str) else None


def refresh_family(conn: Connection, family_id: uuid.UUID, now: datetime) -> None:
    """Order versions by their own effective date, then store each version's effective values,
    head flag, review count and lowest confidence."""
    members = repo.family_members(conn, family_id)
    if not members:
        return
    ordered = sorted(
        enumerate(members),
        key=lambda item: version_order_key(item[1]["own_effective_date"], item[0]),
    )
    ids = [m["id"] for _, m in ordered]
    # Two passes keep (family_id, version_no) unique while renumbering.
    for index, contract_id in enumerate(ids, start=1):
        repo.update_contract(conn, contract_id, {"version_no": -index}, now)
    rows = repo.fields_for(conn, ids)
    values: dict[uuid.UUID, dict[str, Any]] = {cid: {} for cid in ids}
    reviews: dict[uuid.UUID, int] = dict.fromkeys(ids, 0)
    confidences: dict[uuid.UUID, list[Decimal]] = {cid: [] for cid in ids}
    for row in rows:
        values[row["contract_id"]][row["name"]] = row["value"]
        if row["status"] == "needs_review":
            reviews[row["contract_id"]] += 1
        if row["value"] is not None:
            confidences[row["contract_id"]].append(Decimal(row["confidence"]))
    history: list[VersionValues] = []
    for index, contract_id in enumerate(ids, start=1):
        history.append(VersionValues(contract_id, index, values[contract_id]))
        is_head = index == len(ids)
        status = "superseded" if not is_head else ("in_review" if reviews[contract_id] else "ready")
        repo.update_contract(
            conn,
            contract_id,
            {
                **_summary_values(effective_values(history)),
                "version_no": index,
                "parent_id": ids[index - 2] if index > 1 else None,
                "is_head": is_head,
                "status": status,
                "review_count": reviews[contract_id],
                "min_confidence": min(confidences[contract_id], default=None),
            },
            now,
        )


# --------------------------------------------------------------------------- edits


def _field_spec(name: str) -> FieldSpec:
    spec = FIELDS_BY_NAME.get(name)
    if spec is None:
        raise NotFound("field not found", code="contract.field_not_found")
    return spec


def _load_field(
    uow: UnitOfWork, contract_id: uuid.UUID, name: str, if_match: str | None, today: date
) -> tuple[ContractSummary, FieldSpec, RowMapping]:
    contract = get_contract(uow.conn, contract_id, today)
    spec = _field_spec(name)
    row = repo.get_field_for_update(uow.conn, contract_id, name)
    if row is None:
        raise NotFound("field not found", code="contract.field_not_found")
    check_if_match(if_match, make_etag(row["id"], row["row_version"]))
    return contract, spec, row


def update_field(
    uow: UnitOfWork,
    contract_id: uuid.UUID,
    name: str,
    *,
    if_match: str | None,
    value: Any,
    page: int | None,
    quote: str | None,
    reason: str | None,
    clock: Clock = system_clock,
) -> ContractField:
    """Set a value by hand. A quote, when given, must exist on the document. Without one, the
    existing source quote is kept only if it still supports the new value."""
    today = clock.now().date()
    contract, spec, row = _load_field(uow, contract_id, name, if_match, today)
    try:
        new_value = validate_json_value(spec, value)
    except FieldValueError as exc:
        raise ValidationProblem(
            [{"pointer": "/value", "detail": str(exc)}], detail=str(exc)
        ) from exc

    new_page, new_quote, new_bbox = None, None, None
    if quote and quote.strip():
        document = documents_service.load_extracted(uow.conn, contract.document_id)
        located = locator_for(document)(quote.strip(), page)
        if located is None:
            raise ValidationProblem(
                [{"pointer": "/quote", "detail": "This text was not found in the document."}],
                detail="The quote was not found in the document.",
            )
        new_page, new_quote, new_bbox = located.page, quote.strip(), located.bbox
    elif (
        row["quote"]
        and new_value is not None
        and second_reading_agrees(spec, new_value, row["quote"])
    ):
        new_page, new_quote, new_bbox = row["page"], row["quote"], row["bbox"]

    now = clock.now()
    actor = uow.principal.user_id
    repo.update_field(
        uow.conn,
        row["id"],
        value=new_value,
        page=new_page,
        quote=new_quote,
        bbox=new_bbox,
        confidence=Decimal("1.0000"),
        factors={"manual": True, "quoteFound": new_quote is not None},
        source="manual",
        status="edited",
        reasons=[],
        actor=actor,
        now=now,
    )
    repo.insert_field_edit(
        uow.conn,
        {
            "field_id": row["id"],
            "contract_id": contract_id,
            "department_id": contract.department_id,
            "field_name": name,
            "action": "edit",
            "before_value": row["value"],
            "after_value": new_value,
            "before_status": row["status"],
            "after_status": "edited",
            "reason": (reason or "").strip()[:1000] or None,
            "edited_by": actor,
            "request_id": uow.request_id,
        },
        now,
    )
    uow.audit(
        "contract.field_updated",
        "contract",
        contract_id,
        department_id=contract.department_id,
        before={
            "field": name,
            "value": row["value"],
            "status": row["status"],
            "source": row["source"],
        },
        after={
            "field": name,
            "value": new_value,
            "status": "edited",
            "source": "manual",
            "reason": (reason or "").strip()[:1000] or None,
        },
    )
    refresh_family(uow.conn, contract.family_id, now)
    return _reload_field(uow.conn, contract_id, name, today)


def confirm_field(
    uow: UnitOfWork,
    contract_id: uuid.UUID,
    name: str,
    *,
    if_match: str | None,
    clock: Clock = system_clock,
) -> ContractField:
    """A reviewer confirms that the shown value and source are correct."""
    today = clock.now().date()
    contract, _spec, row = _load_field(uow, contract_id, name, if_match, today)
    if row["value"] is None:
        raise ValidationProblem(
            [{"pointer": "/value", "detail": "Enter a value before confirming."}],
            detail="There is no value to confirm.",
        )
    now = clock.now()
    actor = uow.principal.user_id
    factors = {**(row["confidence_factors"] or {}), "confirmedBy": str(actor)}
    repo.update_field(
        uow.conn,
        row["id"],
        value=row["value"],
        page=row["page"],
        quote=row["quote"],
        bbox=row["bbox"],
        confidence=row["confidence"],
        factors=factors,
        source=row["source"],
        status="confirmed",
        reasons=[],
        actor=actor,
        now=now,
    )
    repo.insert_field_edit(
        uow.conn,
        {
            "field_id": row["id"],
            "contract_id": contract_id,
            "department_id": contract.department_id,
            "field_name": name,
            "action": "confirm",
            "before_value": row["value"],
            "after_value": row["value"],
            "before_status": row["status"],
            "after_status": "confirmed",
            "reason": None,
            "edited_by": actor,
            "request_id": uow.request_id,
        },
        now,
    )
    uow.audit(
        "contract.field_confirmed",
        "contract",
        contract_id,
        department_id=contract.department_id,
        before={"field": name, "status": row["status"], "reasons": row["review_reasons"]},
        after={"field": name, "status": "confirmed", "value": row["value"]},
    )
    refresh_family(uow.conn, contract.family_id, now)
    return _reload_field(uow.conn, contract_id, name, today)


def _reload_field(
    conn: Connection, contract_id: uuid.UUID, name: str, today: date
) -> ContractField:
    return next(f for f in fields(conn, contract_id, today) if f.name == name)


# --------------------------------------------------------------------------- pipeline steps

StepFn = Callable[[dict[str, Any]], dict[str, Any]]


class ContractSteps:
    """Contract pipeline steps after classification: split, extract, verify, link, persist.

    `split` hands each agreement of a bundle to its own child document. `extract` reads short
    contracts in one call and long ones (path C) part by part, with an Admin cost approval for
    very long files.
    """

    VERSIONS: ClassVar[dict[str, int]] = {
        "split": 1,
        # v2: long documents are read part by part instead of being cut at the size limit.
        "extract": 2,
        # v2: conflicting values found across parts go to review with every quote.
        "verify": 2,
        "link": 1,
        "persist": 1,
    }

    def __init__(
        self,
        db: Database,
        settings: Settings,
        model_client: ModelClient,
        *,
        store: ObjectStore | None = None,
        progress: Callable[[str], None] | None = None,
        clock: Clock = system_clock,
    ) -> None:
        self.db = db
        self.settings = settings
        self.model_client = model_client
        self.store = store
        self.progress = progress or (lambda _message: None)
        self.clock = clock

    def steps(self) -> list[tuple[str, int, StepFn]]:
        return [
            ("split", self.VERSIONS["split"], self.split),
            ("extract", self.VERSIONS["extract"], self.extract),
            ("verify", self.VERSIONS["verify"], self.verify),
            ("link", self.VERSIONS["link"], self.link),
            ("persist", self.VERSIONS["persist"], self.persist),
        ]

    @staticmethod
    def _document_id(state: dict[str, Any]) -> uuid.UUID:
        return uuid.UUID(state["input"]["documentId"])

    def split(self, state: dict[str, Any]) -> dict[str, Any]:
        document_id = self._document_id(state)
        with self.db.transaction(DbContext.system()) as conn:
            document = documents_service.get_document(conn, document_id)
            pages = [
                (p.page_number, p.text) for p in documents_service.load_pages(conn, document_id)
            ]
        if document.parent_document_id is not None:
            return {"agreements": 1, "child": True}
        ranges = detect_agreements(pages)
        if len(ranges) < 2:
            return {"agreements": 1}
        if self.store is None:
            raise RuntimeError("splitting a bundle needs the object store")
        children = documents_service.split_document(
            self.db,
            self.store,
            self.settings,
            document_id,
            [documents_service.PageRange(first, last) for first, last, _ in ranges],
            clock=self.clock,
        )
        with self.db.transaction(DbContext.system()) as conn:
            flags = sorted({*document.flags, "bundle_split"})
            documents_service.mark_document(
                conn,
                document_id,
                status="processed",
                reason="split_into_agreements",
                clock=self.clock,
                flags=flags,
            )
        return {
            "stop": True,
            "status": "processed",
            "reason": "split_into_agreements",
            "agreements": len(ranges),
            "children": [str(c) for c in children],
            "ranges": [[first, last] for first, last, _ in ranges],
        }

    def extract(self, state: dict[str, Any]) -> dict[str, Any]:
        document_id = self._document_id(state)
        with self.db.transaction(DbContext.system()) as conn:
            pages = documents_service.load_pages(conn, document_id)
            document = documents_service.get_document(conn, document_id)
        classify = state.get("classify", {})
        hint = classify.get("contractType")
        job_id = state["input"].get("jobId")
        if sum(len(p.text.strip()) for p in pages) > self.settings.long_document_chars:
            return self._extract_long(document, pages, hint, job_id)
        inputs = extract_contract_inputs(
            pages,
            contract_type_hint=hint,
            max_chars=self.settings.extraction_max_chars,
        )
        result = self.model_client.complete(
            load_prompt(*EXTRACT_PROMPT),
            inputs.variables,
            inputs.documents,
            job_id=uuid.UUID(job_id) if job_id else None,
        )
        return {
            "data": result.data,
            "modelId": result.model_id,
            "promptName": result.prompt_name,
            "promptVersion": result.prompt_version,
            "inputHash": result.input_hash,
            "truncated": inputs.truncated,
        }

    def _extract_long(
        self,
        document: documents_service.Document,
        pages: list[PageText],
        hint: str | None,
        job_id: str | None,
    ) -> dict[str, Any]:
        plan = long_document_plan(pages, self.settings)
        prompt = load_prompt(*LONG_PART_PROMPT)
        page_count = document.page_count or len(pages)
        if (
            page_count > self.settings.long_document_approval_pages
            and document.cost_approved_at is None
        ):
            model_id = self.model_client.model_for(prompt)
            price = price_for(model_id)
            estimate = estimate_cost(
                plan,
                page_count=page_count,
                model_id=model_id,
                input_price_per_mtok=price.input,
                output_price_per_mtok=price.output,
                approval_page_limit=self.settings.long_document_approval_pages,
            )
            documents_service.request_cost_approval(self.db, document.id, estimate, self.clock)
            raise documents_service.AwaitingApproval(estimate)
        answers: list[tuple[Part, dict[str, Any]]] = []
        hashes: list[str] = []
        model_id = ""
        routed = [p for p in plan.parts if plan.routes.get(p.index)]
        for number, part in enumerate(routed, start=1):
            self.progress(
                f"Reading part {number} of {len(routed)} (pages {part.first_page}-{part.last_page})"
            )
            inputs = long_part_inputs(plan, part, contract_type_hint=hint)
            result = self.model_client.complete(
                prompt,
                inputs.variables,
                inputs.documents,
                job_id=uuid.UUID(job_id) if job_id else None,
            )
            requested = set(plan.routes[part.index])
            data = {
                "fields": [f for f in result.data["fields"] if f["name"] in requested],
                "clauses": result.data["clauses"],
            }
            answers.append((part, data))
            hashes.append(result.input_hash)
            model_id = result.model_id
        merged = merge_parts(answers, FIELD_NAMES)
        return {
            "data": {"fields": merged.fields, "clauses": merged.clauses},
            "conflicts": merged.conflicts,
            "parts": plan.to_json(),
            "longDocument": True,
            "modelId": model_id or self.model_client.model_for(prompt),
            "promptName": prompt.name,
            "promptVersion": prompt.version,
            "inputHash": hashlib.sha256("".join(hashes).encode()).hexdigest(),
            "truncated": False,
        }

    def verify(self, state: dict[str, Any]) -> dict[str, Any]:
        document_id = self._document_id(state)
        with self.db.transaction(DbContext.system()) as conn:
            extracted = documents_service.load_extracted(conn, document_id)
        verification = verify_extraction(
            state["extract"]["data"],
            locator_for(extracted),
            document_kind_hint=state.get("classify", {}).get("documentKind"),
        )
        verified = apply_conflicts(
            list(verification.fields), state["extract"].get("conflicts") or [], extracted
        )
        return {
            "fields": [f.to_json() for f in verified],
            "clauses": [c.to_json() for c in verification.clauses],
            "reviewCount": sum(1 for f in verified if f.status == "needs_review"),
            "verifiedClauses": sum(1 for c in verification.clauses if c.verified),
            "conflicts": len(state["extract"].get("conflicts") or []),
        }

    def link(self, state: dict[str, Any]) -> dict[str, Any]:
        document_id = self._document_id(state)
        verified = {f["name"]: f for f in state["verify"]["fields"]}
        key = family_key(
            verified["contract_number"]["value"],
            verified["parent_reference"]["value"],
            str(document_id),
        )
        with self.db.transaction(DbContext.system()) as conn:
            document = documents_service.get_document(conn, document_id)
            family_id = repo.find_family_id(conn, document.department_id, key)
        return {"familyKey": key, "existingFamilyId": str(family_id) if family_id else None}

    def persist(self, state: dict[str, Any]) -> dict[str, Any]:
        document_id = self._document_id(state)
        extract = state["extract"]
        key = state["link"]["familyKey"]
        verified_fields = [VerifiedField.from_json(f) for f in state["verify"]["fields"]]
        verified_clauses = [VerifiedClause.from_json(c) for c in state["verify"]["clauses"]]
        now = self.clock.now()
        with self.db.transaction(DbContext.system()) as conn:
            existing = repo.contract_id_for_document(conn, document_id)
            if existing is not None:  # persisted by an earlier attempt
                return {"contractId": str(existing), "created": False}
            document = documents_service.get_document(conn, document_id)
            repo.lock_family(conn, document.department_id, key)
            family_id = repo.find_family_id(conn, document.department_id, key) or new_id()
            contract_id = repo.insert_contract(
                conn,
                {
                    "document_id": document_id,
                    "department_id": document.department_id,
                    "family_id": family_id,
                    "family_key": key,
                    "version_no": repo.max_version(conn, family_id) + 1,
                    "schema_version": EXTRACTION_SCHEMA_VERSION,
                    "model_id": extract["modelId"],
                    "prompt_version": f"{extract['promptName']}.{extract['promptVersion']}",
                    "input_hash": extract["inputHash"],
                },
                now,
            )
            for field_value in verified_fields:
                repo.insert_field(
                    conn,
                    contract_id=contract_id,
                    department_id=document.department_id,
                    values={
                        "name": field_value.name,
                        "value_type": field_value.value_type,
                        "value": field_value.value,
                        "page": field_value.page,
                        "quote": field_value.quote,
                        "bbox": field_value.bbox,
                        "confidence": field_value.confidence,
                        "factors": field_value.factors,
                        "model_id": extract["modelId"],
                        "prompt_version": f"{extract['promptName']}.{extract['promptVersion']}",
                        "input_hash": extract["inputHash"],
                        "status": field_value.status,
                        "reasons": field_value.reasons,
                        "proposed_value": field_value.proposed_value,
                        "proposed_page": field_value.proposed_page,
                        "proposed_quote": field_value.proposed_quote,
                    },
                    now=now,
                )
            for clause in verified_clauses:
                repo.insert_clause(
                    conn,
                    contract_id=contract_id,
                    department_id=document.department_id,
                    values={
                        "clause_type": clause.clause_type,
                        "title": clause.title,
                        "summary": clause.summary,
                        "page": clause.page,
                        "quote": clause.quote,
                        "bbox": clause.bbox,
                        "verified": clause.verified,
                        "model_id": extract["modelId"],
                        "prompt_version": f"{extract['promptName']}.{extract['promptVersion']}",
                    },
                    now=now,
                )
            refresh_family(conn, family_id, now)
            documents_service.mark_document(
                conn, document_id, status="processed", reason="contract_extracted", clock=self.clock
            )
            review = sum(1 for f in verified_fields if f.status == "needs_review")
            write_audit(
                conn,
                actor_user_id=None,
                action="contract.extracted",
                entity_type="contract",
                entity_id=contract_id,
                department_id=document.department_id,
                after={
                    "documentId": str(document_id),
                    "familyKey": key,
                    "modelId": extract["modelId"],
                    "promptVersion": f"{extract['promptName']}.{extract['promptVersion']}",
                    "fieldsWithValues": sum(1 for f in verified_fields if f.value is not None),
                    "fieldsForReview": review,
                },
            )
        return {"contractId": str(contract_id), "familyId": str(family_id), "created": True}


def verification_from_state(state: dict[str, Any]) -> Verification:
    return Verification(
        tuple(VerifiedField.from_json(f) for f in state["verify"]["fields"]),
        tuple(VerifiedClause.from_json(c) for c in state["verify"]["clauses"]),
    )


# --------------------------------------------------------------------------- summaries

register_permission(
    "contracts:summarize",
    "Generate page-cited summaries of contracts in your departments",
    ["Admin", "Owner", "Finance", "Viewer"],
)
SUMMARY_PROMPT = ("summarize_contract", "v1")
SUMMARIZE_JOB_TYPE = "contracts.summarize"
_SECTION_LABELS = dict(SUMMARY_SECTIONS)


@dataclass(frozen=True)
class SummaryView:
    id: uuid.UUID
    contract_id: uuid.UUID
    status: str
    source: str
    sections: list[dict[str, Any]]
    faithfulness: Decimal | None
    verified_lines: int
    total_lines: int
    truncated: bool
    model_id: str | None
    prompt_version: str | None
    error_code: str | None
    generated_at: datetime

    @classmethod
    def from_row(cls, row: RowMapping) -> SummaryView:
        return cls(
            id=row["id"],
            contract_id=row["contract_id"],
            status=row["status"],
            source=row["source"],
            sections=list(row["sections"] or []),
            faithfulness=row["faithfulness"],
            verified_lines=row["verified_lines"],
            total_lines=row["total_lines"],
            truncated=row["truncated"],
            model_id=row["model_id"],
            prompt_version=row["prompt_version"],
            error_code=row["error_code"],
            generated_at=row["generated_at"],
        )


def latest_summary(conn: Connection, contract_id: uuid.UUID, today: date) -> SummaryView:
    get_contract(conn, contract_id, today)
    row = repo.latest_summary(conn, contract_id)
    if row is None:
        raise NotFound("no summary yet", code="summary.not_found")
    return SummaryView.from_row(row)


def request_summary(
    uow: UnitOfWork, contract_id: uuid.UUID, clock: Clock = system_clock
) -> uuid.UUID:
    """Queue a summary of this contract version (202 + job)."""
    contract = get_contract(uow.conn, contract_id, clock.now().date())
    now = clock.now()
    job_id = jobs.enqueue(
        uow.conn,
        SUMMARIZE_JOB_TYPE,
        payload={"contractId": str(contract_id)},
        idempotency_key=f"{SUMMARIZE_JOB_TYPE}:{contract_id}:{now.isoformat()}",
        requested_by=uow.actor_id,
        department_id=contract.department_id,
        max_attempts=3,
        clock=clock,
    )
    uow.audit(
        "contract.summary_requested",
        "contract",
        contract_id,
        department_id=contract.department_id,
        after={"jobId": str(job_id)},
    )
    return job_id


def check_summary(
    sections: list[dict[str, Any]], document: ExtractedDocument
) -> tuple[list[dict[str, Any]], list[bool]]:
    """The faithfulness check: every line's quote must be found on the document. Lines keep
    their text; the page is corrected to where the quote is, with its highlight box."""
    locate = locator_for(document)
    merged: dict[str, list[dict[str, Any]]] = {key: [] for key in SECTION_KEYS}
    verified: list[bool] = []
    for section in sections:
        key = str(section.get("key"))
        if key not in merged:
            continue
        for line in section.get("lines", []):
            text_value = str(line.get("text") or "").strip()
            if not text_value:
                continue
            quote = line.get("quote")
            located = locate(quote, line.get("page")) if quote else None
            verified.append(located is not None)
            merged[key].append(
                {
                    "text": text_value,
                    "page": located.page if located else line.get("page"),
                    "quote": quote,
                    "verified": located is not None,
                    "bbox": located.bbox if located else None,
                }
            )
    return (
        [{"key": key, "label": _SECTION_LABELS[key], "lines": merged[key]} for key in SECTION_KEYS],
        verified,
    )


def generate_summary(
    db: Database,
    settings: Settings,
    model_client: ModelClient,
    contract_id: uuid.UUID,
    *,
    actor: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
    clock: Clock = system_clock,
) -> uuid.UUID:
    """Summarise one contract version with `summarize_contract.v1`. Without a model (recorded
    mode and no recording, or no provider configured) the summary is built from the contract's
    verified values and clauses instead and marked as an offline summary."""
    today = clock.now().date()
    with db.transaction(DbContext.system()) as conn:
        contract = get_contract(conn, contract_id, today)
        document = documents_service.get_document(conn, contract.document_id)
        pages = documents_service.load_pages(conn, contract.document_id)
        own_fields = [dict(r) for r in repo.fields_for(conn, [contract_id])]
        own_clauses = [dict(r) for r in repo.clauses_for(conn, contract_id)]
    inputs = summary_inputs(pages, title=document.filename, max_chars=settings.extraction_max_chars)
    values: dict[str, Any] = {
        "source": "model",
        "model_id": None,
        "prompt_version": None,
        "input_hash": None,
        "error_code": None,
    }
    try:
        result = model_client.complete(
            load_prompt(*SUMMARY_PROMPT),
            inputs.variables,
            inputs.documents,
            user_id=actor,
            job_id=job_id,
        )
        sections = list(result.data["sections"])
        values |= {
            "model_id": result.model_id,
            "prompt_version": f"{result.prompt_name}.{result.prompt_version}",
            "input_hash": result.input_hash,
        }
    except (RecordingNotFound, ProviderNotConfigured) as exc:
        sections = offline_sections(own_fields, own_clauses)
        values |= {"source": "offline", "error_code": exc.code}
    checked, verified = check_summary(sections, ExtractedDocument(tuple(pages)))
    score = faithfulness(verified)
    now = clock.now()
    with db.transaction(DbContext.system()) as conn:
        summary_id = repo.insert_summary(
            conn,
            {
                **values,
                "contract_id": contract_id,
                "document_id": contract.document_id,
                "department_id": contract.department_id,
                "status": summary_status(score),
                "sections": checked,
                "faithfulness": score,
                "verified_lines": sum(verified),
                "total_lines": len(verified),
                "truncated": inputs.truncated,
                "generated_by": actor,
            },
            now,
        )
        write_audit(
            conn,
            actor_user_id=actor,
            action="contract.summary_generated",
            entity_type="contract",
            entity_id=contract_id,
            department_id=contract.department_id,
            after={
                "summaryId": str(summary_id),
                "source": values["source"],
                "faithfulness": str(score) if score is not None else None,
                "lines": len(verified),
                "modelId": values["model_id"],
                "promptVersion": values["prompt_version"],
            },
        )
    return summary_id


# --------------------------------------------------------------------------- other modules


@dataclass(frozen=True)
class ContractTermsView:
    """Term data of the latest version of a contract family (alerts, dashboard)."""

    id: uuid.UUID
    department_id: uuid.UUID
    department_code: str
    department_name: str
    title: str | None
    vendor_name: str | None
    contract_type: str | None
    status: str
    effective_date: date | None
    end_date: date | None
    auto_renew: bool | None
    renewal_term_months: int | None
    notice_period_days: int | None
    initial_term_months: int | None
    annual_value_amount: Decimal | None
    annual_value_currency: str | None
    renewal_date: date | None


def head_terms(conn: Connection, today: date) -> list[ContractTermsView]:
    return [
        ContractTermsView(
            id=r["id"],
            department_id=r["department_id"],
            department_code=r["department_code"],
            department_name=r["department_name"],
            title=r["title"],
            vendor_name=r["vendor_name"],
            contract_type=r["contract_type"],
            status=r["status"],
            effective_date=r["effective_date"],
            end_date=r["end_date"],
            auto_renew=r["auto_renew"],
            renewal_term_months=r["renewal_term_months"],
            notice_period_days=r["notice_period_days"],
            initial_term_months=r["initial_term_months"],
            annual_value_amount=r["annual_value_amount"],
            annual_value_currency=(
                r["annual_value_currency"].strip() if r["annual_value_currency"] else None
            ),
            renewal_date=r["renewal_date"],
        )
        for r in repo.head_terms(conn, today)
    ]


def contract_for_number(
    conn: Connection, department_id: uuid.UUID, number: str | None
) -> uuid.UUID | None:
    """The latest version of the contract family with this reference in the department."""
    if not number or not number.strip():
        return None
    return repo.head_for_number(conn, department_id, number)


def contract_titles(conn: Connection, ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    return {k: dict(v) for k, v in repo.titles_for(conn, ids).items()}


__all__ = [
    "FIELD_SPECS",
    "LONG_PART_PROMPT",
    "SUMMARIZE_JOB_TYPE",
    "SUMMARY_PROMPT",
    "ContractField",
    "ContractFilters",
    "ContractSteps",
    "ContractSummary",
    "ContractTermsView",
    "HistoryEntry",
    "ReviewItem",
    "SummaryView",
    "apply_conflicts",
    "archive_for_document",
    "check_summary",
    "clauses",
    "confirm_field",
    "contract_for_document",
    "contract_for_number",
    "contract_titles",
    "fields",
    "generate_summary",
    "get_contract",
    "head_terms",
    "history",
    "latest_summary",
    "list_contracts",
    "locator_for",
    "long_document_plan",
    "long_part_inputs",
    "refresh_family",
    "request_summary",
    "review_queue",
    "review_total",
    "update_field",
    "verification_from_state",
    "versions",
]


def archive_for_document(
    conn: Connection, document_id: uuid.UUID, now: datetime, actor: uuid.UUID | None = None
) -> list[uuid.UUID]:
    """Archive the contract version read from a document and re-order its family, so the
    previous version becomes the head again. Returns the affected family ids."""
    families = repo.archive_by_document(conn, document_id, actor, now)
    for family_id in set(families):
        refresh_family(conn, family_id, now)
    return families
