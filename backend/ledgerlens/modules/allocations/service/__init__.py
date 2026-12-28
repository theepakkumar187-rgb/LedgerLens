"""Allocations service: matching invoices to budget lines, the append-only allocation ledger and
the commands people use on exceptions (confirm, reject, reassign, split, reverse, bulk confirm).

Matching (pipeline steps after the invoice is stored):
    rank_allocation  learned rules first; otherwise SQL candidates (department, fiscal year,
                     currency, project code or vendor) ranked by `match_allocation.v1` with up
                     to three allocations a person confirmed for the same vendor. If the model
                     is unavailable a deterministic ranking is used and a person decides.
    allocate         stores the allocation with computed confidence; at or above the threshold
                     and within budget it posts to the ledger, otherwise it is an exception.

Balances come only from the ledger (`allocation_balances` view). Every posting takes an advisory
lock on the budget line, so concurrent postings cannot both pass the budget check. Confirming an
allocation that is already confirmed posts nothing (idempotent).
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar, Protocol

from sqlalchemy import Connection, RowMapping

from ledgerlens.ai.model_client import ModelClient
from ledgerlens.ai.prompts import DocumentBlock, load_prompt
from ledgerlens.ai.types import ModelError, ProviderNotConfigured, SpendCapReached
from ledgerlens.core.audit import write_audit
from ledgerlens.core.authz import register_permission
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.errors import (
    AppError,
    Conflict,
    NotFound,
    RateLimited,
    ValidationProblem,
)
from ledgerlens.core.logging import get_logger
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import UnitOfWork, check_if_match, make_etag
from ledgerlens.modules.allocations import repository as repo
from ledgerlens.modules.allocations.domain import (
    Balance,
    Candidate,
    InvoiceFacts,
    Method,
    decide,
    heuristic_scores,
    model_scores,
    order_candidates,
    score_choice,
    validate_split,
)
from ledgerlens.modules.allocations.domain.burn import (
    BurnLine,
    fiscal_months,
    month_of,
    monthly_rows,
)
from ledgerlens.modules.allocations.repository import AllocationFilters
from ledgerlens.modules.budget import service as budget_service
from ledgerlens.modules.invoices import service as invoices_service

log = get_logger("allocations")

register_permission(
    "allocations:confirm",
    "Confirm, reject, reassign, split and reverse invoice allocations",
    ["Admin", "Finance"],
)

RANK_PROMPT = ("match_allocation", "v1")
MAX_EXAMPLES = 3
StepFn = Callable[[dict[str, Any]], dict[str, Any]]


class OverBudgetReasonRequired(AppError):
    status = 422
    code = "allocation.over_budget_reason_required"
    title = "This allocation takes the budget line over budget; give a reason"


class ReasonRequired(AppError):
    status = 422
    code = "allocation.reason_required"
    title = "Give a reason"


# --------------------------------------------------------------------------- views


@dataclass(frozen=True)
class LineBalance:
    line: budget_service.BudgetLine
    spent: Decimal
    postings: int

    @property
    def remaining(self) -> Decimal:
        return self.line.amount - self.spent


@dataclass(frozen=True)
class LedgerEntry:
    id: uuid.UUID
    allocation_id: uuid.UUID
    invoice_id: uuid.UUID
    budget_line_id: uuid.UUID
    line_key: str
    entry_no: int
    entry_type: str
    amount: Decimal
    currency: str
    reverses_entry_id: uuid.UUID | None
    method: str
    reason: str | None
    posted_by: uuid.UUID | None
    posted_by_name: str | None
    posted_at: datetime

    @classmethod
    def from_row(cls, row: RowMapping) -> LedgerEntry:
        return cls(
            id=row["id"],
            allocation_id=row["allocation_id"],
            invoice_id=row["invoice_id"],
            budget_line_id=row["budget_line_id"],
            line_key=row["line_key"],
            entry_no=row["entry_no"],
            entry_type=row["entry_type"],
            amount=row["amount"],
            currency=row["currency"].strip(),
            reverses_entry_id=row["reverses_entry_id"],
            method=row["method"],
            reason=row["reason"],
            posted_by=row["posted_by"],
            posted_by_name=row["posted_by_name"],
            posted_at=row["posted_at"],
        )


@dataclass(frozen=True)
class CandidateView:
    ref: str
    line_id: uuid.UUID
    line_key: str
    cost_centre: str
    project_code: str
    vendor_name: str | None
    description: str
    budget: Decimal
    spent: Decimal
    currency: str
    score: float | None
    project_match: bool
    vendor_match: bool
    reason: str | None
    active: bool

    @property
    def remaining(self) -> Decimal:
        return self.budget - self.spent


@dataclass(frozen=True)
class Allocation:
    id: uuid.UUID
    invoice_id: uuid.UUID
    department_id: uuid.UUID
    department_name: str
    status: str
    amount: Decimal
    currency: str
    fiscal_year: str | None
    vendor_id: uuid.UUID | None
    invoice_summary: dict[str, Any]
    proposed_line_id: uuid.UUID | None
    candidates: list[CandidateView]
    confidence: Decimal
    confidence_factors: dict[str, Any]
    method: str
    exception_reasons: list[str]
    model_id: str | None
    prompt_version: str | None
    decision: str | None
    decided_by: uuid.UUID | None
    decided_by_name: str | None
    decided_at: datetime | None
    reason: str | None
    postings: list[LedgerEntry]
    created_at: datetime
    updated_at: datetime
    row_version: int

    @property
    def etag(self) -> str:
        return make_etag(self.id, self.row_version)


# --------------------------------------------------------------------------- helpers


def _balance(conn: Connection, line: budget_service.BudgetLine) -> Balance:
    return Balance(line.amount, repo.spent(conn, line.line_key))


def _candidate_views(conn: Connection, row: RowMapping) -> list[CandidateView]:
    stored: list[dict[str, Any]] = list(row["candidates"] or [])
    balances = repo.balances_for(conn, [c["lineKey"] for c in stored])
    views = []
    for c in stored:
        active = budget_service.active_line_for_key(conn, c["lineKey"])
        bal = balances.get(c["lineKey"])
        views.append(
            CandidateView(
                ref=c["ref"],
                line_id=active.id if active else uuid.UUID(c["lineId"]),
                line_key=c["lineKey"],
                cost_centre=c["costCentre"],
                project_code=c["projectCode"],
                vendor_name=c.get("vendorName"),
                description=c["description"],
                budget=active.amount if active else Decimal(c["budget"]),
                spent=Decimal(bal["spent"]) if bal else Decimal(0),
                currency=c["currency"],
                score=c.get("score"),
                project_match=bool(c.get("projectMatch")),
                vendor_match=bool(c.get("vendorMatch")),
                reason=c.get("reason"),
                active=active is not None,
            )
        )
    views.sort(key=lambda v: (-(v.score or 0.0), v.ref))
    return views


def _to_allocation(conn: Connection, row: RowMapping) -> Allocation:
    return Allocation(
        id=row["id"],
        invoice_id=row["invoice_id"],
        department_id=row["department_id"],
        department_name=row["department_name"],
        status=row["status"],
        amount=row["amount"],
        currency=row["currency"].strip(),
        fiscal_year=row["fiscal_year"],
        vendor_id=row["vendor_id"],
        invoice_summary=dict(row["invoice_summary"] or {}),
        proposed_line_id=row["proposed_line_id"],
        candidates=_candidate_views(conn, row),
        confidence=row["confidence"],
        confidence_factors=dict(row["confidence_factors"] or {}),
        method=row["method"],
        exception_reasons=list(row["exception_reasons"] or []),
        model_id=row["model_id"],
        prompt_version=row["prompt_version"],
        decision=row["decision"],
        decided_by=row["decided_by"],
        decided_by_name=row["decided_by_name"],
        decided_at=row["decided_at"],
        reason=row["reason"],
        postings=[LedgerEntry.from_row(e) for e in repo.open_postings(conn, row["id"])],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        row_version=row["row_version"],
    )


class InvoiceLike(Protocol):
    """What the ranking prompt reads from an invoice (a stored invoice or extracted data)."""

    @property
    def invoice_number(self) -> str | None: ...
    @property
    def document_kind(self) -> str: ...
    @property
    def vendor_name(self) -> str | None: ...
    @property
    def invoice_date(self) -> date | None: ...
    @property
    def project_code(self) -> str | None: ...
    @property
    def contract_reference(self) -> str | None: ...
    @property
    def currency(self) -> str | None: ...
    @property
    def net_amount(self) -> Decimal | None: ...


class LineLike(Protocol):
    @property
    def description(self) -> str: ...
    @property
    def quantity(self) -> Decimal | None: ...
    @property
    def unit_price(self) -> Decimal | None: ...
    @property
    def amount(self) -> Decimal | None: ...


def _invoice_summary(invoice: invoices_service.Invoice, lines: list[Any]) -> dict[str, Any]:
    return {
        "invoiceNumber": invoice.invoice_number,
        "vendorName": invoice.vendor_master_name or invoice.vendor_name,
        "printedVendorName": invoice.vendor_name,
        "invoiceDate": invoice.invoice_date.isoformat() if invoice.invoice_date else None,
        "projectCode": invoice.project_code,
        "documentKind": invoice.document_kind,
        "documentId": str(invoice.document_id),
        "vendorMatch": invoice.vendor_match,
        "lines": [ln.description for ln in lines][:20],
    }


def invoice_block(invoice: InvoiceLike, lines: Sequence[LineLike]) -> str:
    """The invoice as the ranking prompt sees it: extracted facts only, so the same document
    always gives the same prompt input."""

    def amount(value: Decimal | None) -> str:
        return f"{value:.4f}" if value is not None else "not printed"

    out = [
        f"Invoice number: {invoice.invoice_number or 'not printed'}",
        f"Document kind: {invoice.document_kind}",
        f"Vendor (as printed): {invoice.vendor_name or 'not printed'}",
        f"Invoice date: {invoice.invoice_date.isoformat() if invoice.invoice_date else 'none'}",
        f"Project code: {invoice.project_code or 'not printed'}",
        f"Contract reference: {invoice.contract_reference or 'not printed'}",
        f"Currency: {invoice.currency or 'unknown'}",
        f"Net amount: {amount(invoice.net_amount)}",
        "Lines:",
    ]
    for ln in lines:
        out.append(
            f"- {ln.description} (quantity {amount(ln.quantity)}, unit price"
            f" {amount(ln.unit_price)}, amount {amount(ln.amount)})"
        )
    return "\n".join(out)


def ranking_inputs(
    invoice_text: str, candidates: list[Candidate], examples: list[dict[str, Any]]
) -> tuple[dict[str, str], list[DocumentBlock]]:
    """Variables and document blocks of `match_allocation.v1` (shared with eval and record)."""
    variables = {
        "candidates": json.dumps(
            [c.prompt_json() for c in candidates], indent=1, ensure_ascii=False
        )
    }
    documents = [
        DocumentBlock("invoice", invoice_text),
        DocumentBlock(
            "examples",
            json.dumps(examples, indent=1, ensure_ascii=False, sort_keys=True)
            if examples
            else "No confirmed allocations for this vendor yet.",
        ),
    ]
    return variables, documents


def _candidates_for(conn: Connection, invoice: invoices_service.Invoice) -> list[Candidate]:
    if not invoice.fiscal_year or not invoice.currency:
        return []
    lines = budget_service.candidate_lines(
        conn,
        department_id=invoice.department_id,
        fiscal_year=invoice.fiscal_year,
        currency=invoice.currency,
        project_code=invoice.project_code,
        vendor_id=invoice.vendor_id,
    )
    return order_candidates(
        [
            Candidate(
                ref="",
                line_id=line.id,
                line_key=line.line_key,
                cost_centre=line.cost_centre,
                project_code=line.project_code,
                vendor_id=line.vendor_id,
                vendor_name=line.vendor_name,
                description=line.description,
                budget=line.amount,
                currency=line.currency,
            )
            for line in lines
        ]
    )


def _facts(invoice: invoices_service.Invoice) -> InvoiceFacts:
    status = (
        invoice.vendor_match if invoice.vendor_match in ("confirmed", "proposed") else "unknown"
    )
    return InvoiceFacts(
        project_code=invoice.project_code,
        vendor_id=invoice.vendor_id,
        vendor_status=status,  # type: ignore[arg-type]
        amount=invoice.signed_net,
        currency=invoice.currency,
        fiscal_year=invoice.fiscal_year,
        needs_review=invoice.status == "needs_review",
    )


# --------------------------------------------------------------------------- pipeline steps


class AllocationSteps:
    """Allocation steps after `persist_invoice`."""

    VERSIONS: ClassVar[dict[str, int]] = {"rank_allocation": 1, "allocate": 1}

    def __init__(
        self,
        db: Database,
        settings: Settings,
        model_client: ModelClient,
        *,
        clock: Clock = system_clock,
    ) -> None:
        self.db = db
        self.settings = settings
        self.model_client = model_client
        self.clock = clock

    def steps(self) -> list[tuple[str, int, StepFn]]:
        return [
            ("rank_allocation", self.VERSIONS["rank_allocation"], self.rank),
            ("allocate", self.VERSIONS["allocate"], self.allocate),
        ]

    def rank(self, state: dict[str, Any]) -> dict[str, Any]:
        persisted = state["persist_invoice"]
        if not persisted.get("allocate"):
            return {"skip": True}
        invoice_id = uuid.UUID(persisted["invoiceId"])
        reasons: list[str] = []
        with self.db.transaction(DbContext.system()) as conn:
            invoice = invoices_service.get_invoice(conn, invoice_id)
            lines = invoices_service.invoice_lines(conn, invoice_id)
            if invoice.status == "needs_review":
                reasons.append("invoice_needs_review")
            if invoice.vendor_match == "proposed":
                reasons.append("vendor_unconfirmed")
            elif invoice.vendor_match == "unknown":
                reasons.append("vendor_unknown")
            if not invoice.project_code:
                reasons.append("missing_project_code")
            if invoice.signed_net is None or invoice.currency is None:
                return {"method": "none", "candidates": [], "reasons": [*reasons, "no_amount"]}
            if invoice.fiscal_year is None:
                return {
                    "method": "none",
                    "candidates": [],
                    "reasons": [*reasons, "no_fiscal_year"],
                }
            if not budget_service.has_active_budget(
                conn, invoice.department_id, invoice.fiscal_year, invoice.currency
            ):
                return {"method": "none", "candidates": [], "reasons": [*reasons, "no_budget"]}
            candidates = _candidates_for(conn, invoice)
            rule = None
            if invoice.vendor_id is not None:
                rule = repo.find_rule(
                    conn, invoice.department_id, invoice.vendor_id, invoice.project_code or ""
                )
            examples = []
            if invoice.vendor_id is not None:
                for ex in repo.confirmed_examples(
                    conn, invoice.department_id, invoice.vendor_id, MAX_EXAMPLES
                ):
                    line = budget_service.active_line_for_key(conn, ex["line_key"])
                    summary = ex["invoice_summary"] or {}
                    examples.append(
                        {
                            "lines": summary.get("lines", []),
                            "printedProjectCode": summary.get("projectCode"),
                            "allocatedCostCentre": line.cost_centre if line else None,
                            "allocatedProjectCode": line.project_code if line else None,
                        }
                    )
            text = invoice_block(invoice, lines)
        if not candidates:
            return {"method": "none", "candidates": [], "reasons": [*reasons, "no_candidates"]}
        facts = _facts(invoice)
        refs = [c.ref for c in candidates]
        base = {
            "candidates": [
                {
                    "ref": c.ref,
                    "lineId": str(c.line_id),
                    "lineKey": c.line_key,
                    "costCentre": c.cost_centre,
                    "projectCode": c.project_code,
                    "vendorName": c.vendor_name,
                    "description": c.description,
                    "budget": f"{c.budget:.4f}",
                    "currency": c.currency,
                    "projectMatch": bool(facts.project_code)
                    and (facts.project_code or "").upper() == c.project_code.upper(),
                    "vendorMatch": facts.vendor_id is not None and c.vendor_id == facts.vendor_id,
                }
                for c in candidates
            ],
            "reasons": reasons,
        }
        if rule is not None:
            target = next(
                (
                    c
                    for c in candidates
                    if c.cost_centre.upper() == rule["target_cost_centre"].upper()
                    and c.project_code.upper() == rule["target_project_code"].upper()
                ),
                None,
            )
            if target is not None:
                return base | {
                    "method": "rule",
                    "chosen": target.ref,
                    "scores": {target.ref: 1.0},
                    "ruleId": str(rule["id"]),
                    "ruleConfirmations": rule["confirmations"],
                }
        variables, documents = ranking_inputs(text, candidates, examples)
        job_id = state["input"].get("jobId")
        try:
            result = self.model_client.complete(
                load_prompt(*RANK_PROMPT),
                variables,
                documents,
                job_id=uuid.UUID(job_id) if job_id else None,
            )
        except (ModelError, ProviderNotConfigured, SpendCapReached) as exc:
            log.warning("allocation_ranking_unavailable", error=type(exc).__name__)
            scores = heuristic_scores(facts, candidates)
            best = max(refs, key=lambda r: (scores[r], -refs.index(r)))
            return base | {
                "method": "heuristic",
                "chosen": best if scores[best] > 0 else None,
                "scores": scores,
                "reasons": [*reasons, "ranking_unavailable"],
            }
        scores, best_ref = model_scores(result.data, refs)
        model_reasons = {
            str(item.get("candidate")): str(item.get("reason") or "")[:300]
            for item in result.data.get("ranking") or []
        }
        return base | {
            "method": "model",
            "chosen": best_ref,
            "scores": scores,
            "modelReasons": model_reasons,
            "modelId": result.model_id,
            "promptVersion": f"{result.prompt_name}.{result.prompt_version}",
            "inputHash": result.input_hash,
            "examples": len(examples),
            "reasons": reasons if best_ref else [*reasons, "no_match"],
        }

    def allocate(self, state: dict[str, Any]) -> dict[str, Any]:
        ranked = state["rank_allocation"]
        if ranked.get("skip"):
            return {"skip": True}
        invoice_id = uuid.UUID(state["persist_invoice"]["invoiceId"])
        now = self.clock.now()
        with self.db.transaction(DbContext.system()) as conn:
            existing = repo.allocation_for_invoice(conn, invoice_id)
            if existing is not None:
                row = repo.get_allocation(conn, existing)
                status = row["status"] if row else "open"
                return {"allocationId": str(existing), "status": status, "created": False}
            invoice = invoices_service.get_invoice(conn, invoice_id)
            lines = invoices_service.invoice_lines(conn, invoice_id)
            facts = _facts(invoice)
            method: Method = ranked.get("method", "none")
            stored = list(ranked.get("candidates", []))
            scores: dict[str, float] = ranked.get("scores", {})
            for c in stored:
                c["score"] = scores.get(c["ref"])
                c["reason"] = (ranked.get("modelReasons") or {}).get(c["ref"])
            candidates = [
                Candidate(
                    ref=c["ref"],
                    line_id=uuid.UUID(c["lineId"]),
                    line_key=c["lineKey"],
                    cost_centre=c["costCentre"],
                    project_code=c["projectCode"],
                    vendor_id=facts.vendor_id if c.get("vendorMatch") else None,
                    vendor_name=c.get("vendorName"),
                    description=c["description"],
                    budget=Decimal(c["budget"]),
                    currency=c["currency"],
                )
                for c in stored
            ]
            chosen = next((c for c in candidates if c.ref == ranked.get("chosen")), None)
            confidence, factors = Decimal(0), {"method": method}
            balance = None
            line = None
            if chosen is not None:
                score = score_choice(
                    facts,
                    candidates,
                    chosen,
                    method=method,
                    scores=scores,
                    rule_confirmations=int(ranked.get("ruleConfirmations") or 0),
                )
                confidence, factors = score.confidence, score.factors
                line = budget_service.active_line_for_key(conn, chosen.line_key)
            reasons = list(ranked.get("reasons", []))
            if chosen is not None and line is None:
                reasons.append("no_candidates")
            if line is not None:
                repo.lock_line(conn, line.line_key)
                balance = _balance(conn, line)
            decision = decide(
                confidence=confidence,
                threshold=self.settings.allocation_auto_confirm_threshold,
                reasons=reasons,
                balance=balance,
                amount=facts.amount,
            )
            if invoice.currency is None:
                raise ValueError("an allocatable invoice has a currency")
            allocation_id = repo.insert_allocation(
                conn,
                {
                    "invoice_id": invoice_id,
                    "department_id": invoice.department_id,
                    "amount": facts.amount if facts.amount is not None else Decimal(0),
                    "currency": invoice.currency,
                    "fiscal_year": invoice.fiscal_year,
                    "vendor_id": invoice.vendor_id,
                    "invoice_summary": _invoice_summary(invoice, lines),
                    "proposed_line_id": line.id if line else None,
                    "candidates": stored,
                    "confidence": confidence,
                    "factors": factors,
                    "method": method,
                    "reasons": decision.reasons,
                    "model_id": ranked.get("modelId"),
                    "prompt_version": ranked.get("promptVersion"),
                    "input_hash": ranked.get("inputHash"),
                },
                now,
            )
            if ranked.get("ruleId"):
                repo.rule_used(conn, uuid.UUID(ranked["ruleId"]), now)
            status = "open"
            if decision.auto_confirm and line is not None and facts.amount is not None:
                _post(
                    conn,
                    allocation_id=allocation_id,
                    invoice_id=invoice_id,
                    line=line,
                    amount=facts.amount,
                    entry_type="posting",
                    reverses=None,
                    method="auto",
                    reason=None,
                    actor=None,
                    request_id=None,
                    now=now,
                )
                repo.update_allocation(
                    conn,
                    allocation_id,
                    {"status": "confirmed", "decision": "auto", "decided_at": now},
                    None,
                    now,
                )
                status = "confirmed"
            write_audit(
                conn,
                actor_user_id=None,
                action="allocation.auto_confirmed"
                if status == "confirmed"
                else "allocation.opened",
                entity_type="allocation",
                entity_id=allocation_id,
                department_id=invoice.department_id,
                after={
                    "invoiceId": str(invoice_id),
                    "method": method,
                    "confidence": str(confidence),
                    "lineKey": line.line_key if line else None,
                    "reasons": decision.reasons,
                },
                occurred_at=now,
            )
        return {
            "allocationId": str(allocation_id),
            "status": status,
            "confidence": str(confidence),
            "reasons": decision.reasons,
            "created": True,
        }


# --------------------------------------------------------------------------- ledger posting


def _post(
    conn: Connection,
    *,
    allocation_id: uuid.UUID,
    invoice_id: uuid.UUID,
    line: budget_service.BudgetLine,
    amount: Decimal,
    entry_type: str,
    reverses: uuid.UUID | None,
    method: str,
    reason: str | None,
    actor: uuid.UUID | None,
    request_id: str | None,
    now: datetime,
) -> uuid.UUID:
    return repo.insert_entry(
        conn,
        {
            "allocation_id": allocation_id,
            "invoice_id": invoice_id,
            "budget_line_id": line.id,
            "line_key": line.line_key,
            "department_id": line.department_id,
            "fiscal_year": line.fiscal_year,
            "entry_no": repo.next_entry_no(conn, allocation_id),
            "entry_type": entry_type,
            "amount": amount,
            "currency": line.currency,
            "reverses_entry_id": reverses,
            "method": method,
            "reason": reason,
            "posted_by": actor,
            "request_id": request_id,
        },
        now,
    )


def _lock_lines(conn: Connection, line_keys: Iterable[str]) -> None:
    """Take the ledger locks of several lines in one global order (sorted keys), so two
    commands that touch the same lines in opposite directions cannot deadlock. The locks are
    transaction-scoped and re-entrant, so later `lock_line` calls on these keys are no-ops."""
    for key in sorted(set(line_keys)):
        repo.lock_line(conn, key)


def _reverse_all(
    uow: UnitOfWork,
    row: RowMapping,
    reason: str,
    now: datetime,
    *,
    new_lines: Iterable[budget_service.BudgetLine] = (),
) -> list[dict[str, Any]]:
    """Reverse every open posting. `new_lines` are the lines about to be posted to; their locks
    are taken together with the reversed lines, in sorted order."""
    reversed_: list[dict[str, Any]] = []
    postings = repo.open_postings(uow.conn, row["id"])
    _lock_lines(uow.conn, [p["line_key"] for p in postings] + [ln.line_key for ln in new_lines])
    for posting in postings:
        line = budget_service.get_line(uow.conn, posting["budget_line_id"])
        _post(
            uow.conn,
            allocation_id=row["id"],
            invoice_id=row["invoice_id"],
            line=line,
            amount=-Decimal(posting["amount"]),
            entry_type="reversal",
            reverses=posting["id"],
            method="user",
            reason=reason,
            actor=uow.actor_id,
            request_id=uow.request_id,
            now=now,
        )
        reversed_.append({"lineKey": posting["line_key"], "amount": str(posting["amount"])})
    return reversed_


def _resolve_line(
    conn: Connection, row: RowMapping, line_id: uuid.UUID | None, pointer: str
) -> budget_service.BudgetLine:
    """The active budget line for `line_id` (a superseded line maps to the same line in the
    active version), checked against the allocation's department, fiscal year and currency."""
    if line_id is None:
        raise ValidationProblem([{"pointer": pointer, "detail": "Choose a budget line."}])
    line = budget_service.find_line(conn, line_id)
    if line is None:
        raise ValidationProblem([{"pointer": pointer, "detail": "Unknown budget line."}])
    if not line.active:
        active = budget_service.active_line_for_key(conn, line.line_key)
        if active is None:
            raise Conflict(
                "The budget line is no longer in the active budget.",
                code="allocation.line_superseded",
            )
        line = active
    problems = []
    if line.department_id != row["department_id"]:
        problems.append("The line belongs to another department.")
    if row["fiscal_year"] and line.fiscal_year != row["fiscal_year"]:
        problems.append(f"The line is in {line.fiscal_year}, the invoice in {row['fiscal_year']}.")
    if line.currency != row["currency"].strip():
        problems.append(f"The line is in {line.currency}, the invoice in {row['currency']}.")
    if problems:
        raise ValidationProblem(
            [{"pointer": pointer, "detail": p} for p in problems], detail=problems[0]
        )
    return line


def _reason(value: str | None) -> str | None:
    clean = (value or "").strip()
    return clean[:1000] or None


def _check_budget(
    conn: Connection, parts: list[tuple[budget_service.BudgetLine, Decimal]], reason: str | None
) -> list[str]:
    """Lock each line and return the keys that would go over budget (reason required)."""
    over = []
    _lock_lines(conn, [line.line_key for line, _ in parts])
    for line, amount in sorted(parts, key=lambda p: p[0].line_key):
        if _balance(conn, line).over_after(amount):
            over.append(line.line_key)
    if over and not reason:
        raise OverBudgetReasonRequired(
            "This takes the budget line over budget. Give a reason to continue.",
            extra={"lineKeys": over},
        )
    return over


def _learn(
    uow: UnitOfWork, row: RowMapping, line: budget_service.BudgetLine, now: datetime
) -> None:
    if row["vendor_id"] is None:
        return
    repo.upsert_rule(
        uow.conn,
        department_id=row["department_id"],
        vendor_id=row["vendor_id"],
        project_code=(row["invoice_summary"] or {}).get("projectCode") or "",
        cost_centre=line.cost_centre,
        target_project_code=line.project_code,
        actor=uow.actor_id,
        now=now,
    )


def _load(uow: UnitOfWork, allocation_id: uuid.UUID, if_match: str | None) -> RowMapping:
    row = repo.get_allocation(uow.conn, allocation_id, lock=True)
    if row is None:
        raise NotFound("allocation not found", code="allocation.not_found")
    check_if_match(if_match, make_etag(row["id"], row["row_version"]))
    return row


def _post_parts(
    uow: UnitOfWork,
    row: RowMapping,
    parts: list[tuple[budget_service.BudgetLine, Decimal]],
    reason: str | None,
    now: datetime,
) -> list[dict[str, Any]]:
    posted = []
    for line, amount in parts:
        _post(
            uow.conn,
            allocation_id=row["id"],
            invoice_id=row["invoice_id"],
            line=line,
            amount=amount,
            entry_type="posting",
            reverses=None,
            method="user",
            reason=reason,
            actor=uow.actor_id,
            request_id=uow.request_id,
            now=now,
        )
        posted.append({"lineKey": line.line_key, "amount": f"{amount:.4f}"})
    return posted


def _decided(
    uow: UnitOfWork,
    allocation_id: uuid.UUID,
    status: str,
    reason: str | None,
    now: datetime,
    **extra: Any,
) -> None:
    repo.update_allocation(
        uow.conn,
        allocation_id,
        {
            "status": status,
            "decision": "user",
            "decided_by": uow.actor_id,
            "decided_at": now,
            "reason": reason,
            **extra,
        },
        uow.actor_id,
        now,
    )


# --------------------------------------------------------------------------- commands


def confirm(
    uow: UnitOfWork,
    allocation_id: uuid.UUID,
    *,
    if_match: str | None,
    budget_line_id: uuid.UUID | None = None,
    reason: str | None = None,
    clock: Clock = system_clock,
) -> Allocation:
    """Post the allocation to the proposed (or chosen) line. Confirming an allocation that is
    already confirmed on that line posts nothing."""
    row = _load(uow, allocation_id, if_match)
    reason = _reason(reason)
    if row["status"] == "confirmed":
        current = {p["budget_line_id"] for p in repo.open_postings(uow.conn, allocation_id)}
        keys = {p["line_key"] for p in repo.open_postings(uow.conn, allocation_id)}
        if (
            budget_line_id is None
            or budget_line_id in current
            or (
                (line := budget_service.find_line(uow.conn, budget_line_id)) is not None
                and line.line_key in keys
            )
        ):
            return get_allocation(uow.conn, allocation_id)
        raise Conflict(
            "The allocation is already confirmed on another line; reassign it instead.",
            code="allocation.already_confirmed",
        )
    if row["status"] == "rejected":
        raise Conflict("The allocation was rejected.", code="allocation.rejected")
    line = _resolve_line(uow.conn, row, budget_line_id or row["proposed_line_id"], "/budgetLineId")
    amount = Decimal(row["amount"])
    now = clock.now()
    over = _check_budget(uow.conn, [(line, amount)], reason)
    posted = _post_parts(uow, row, [(line, amount)], reason, now)
    _decided(uow, allocation_id, "confirmed", reason, now, proposed_line_id=line.id)
    _learn(uow, row, line, now)
    uow.audit(
        "allocation.confirmed",
        "allocation",
        allocation_id,
        department_id=row["department_id"],
        before={"status": row["status"], "reasons": row["exception_reasons"]},
        after={"status": "confirmed", "postings": posted, "overBudget": over, "reason": reason},
    )
    return get_allocation(uow.conn, allocation_id)


def reject(
    uow: UnitOfWork,
    allocation_id: uuid.UUID,
    *,
    if_match: str | None,
    reason: str | None,
    clock: Clock = system_clock,
) -> Allocation:
    """Mark an open allocation as not to be allocated (for example, charged elsewhere)."""
    row = _load(uow, allocation_id, if_match)
    clean = _reason(reason)
    if not clean:
        raise ReasonRequired("Give a reason for rejecting.")
    if row["status"] == "confirmed":
        raise Conflict("Reverse the allocation before rejecting it.", code="allocation.confirmed")
    if row["status"] == "rejected":
        return get_allocation(uow.conn, allocation_id)
    now = clock.now()
    _decided(uow, allocation_id, "rejected", clean, now)
    uow.audit(
        "allocation.rejected",
        "allocation",
        allocation_id,
        department_id=row["department_id"],
        before={"status": row["status"]},
        after={"status": "rejected", "reason": clean},
    )
    return get_allocation(uow.conn, allocation_id)


def reassign(
    uow: UnitOfWork,
    allocation_id: uuid.UUID,
    *,
    if_match: str | None,
    budget_line_id: uuid.UUID,
    reason: str | None,
    clock: Clock = system_clock,
) -> Allocation:
    """Move the allocation to another line: existing postings are reversed, then posted anew."""
    row = _load(uow, allocation_id, if_match)
    clean = _reason(reason)
    if not clean:
        raise ReasonRequired("Give a reason for the reassignment.")
    if row["status"] == "rejected":
        raise Conflict("The allocation was rejected.", code="allocation.rejected")
    line = _resolve_line(uow.conn, row, budget_line_id, "/budgetLineId")
    amount = Decimal(row["amount"])
    now = clock.now()
    reversed_ = _reverse_all(uow, row, clean, now, new_lines=[line])
    over = _check_budget(uow.conn, [(line, amount)], clean)
    posted = _post_parts(uow, row, [(line, amount)], clean, now)
    _decided(uow, allocation_id, "confirmed", clean, now, proposed_line_id=line.id)
    _learn(uow, row, line, now)
    uow.audit(
        "allocation.reassigned",
        "allocation",
        allocation_id,
        department_id=row["department_id"],
        before={"status": row["status"], "reversed": reversed_},
        after={"status": "confirmed", "postings": posted, "overBudget": over, "reason": clean},
    )
    return get_allocation(uow.conn, allocation_id)


@dataclass(frozen=True)
class SplitPart:
    budget_line_id: uuid.UUID
    amount: Decimal


def split(
    uow: UnitOfWork,
    allocation_id: uuid.UUID,
    *,
    if_match: str | None,
    parts: list[SplitPart],
    reason: str | None,
    clock: Clock = system_clock,
) -> Allocation:
    """Allocate across several lines; the parts must add up to the allocation amount."""
    row = _load(uow, allocation_id, if_match)
    clean = _reason(reason)
    if row["status"] == "rejected":
        raise Conflict("The allocation was rejected.", code="allocation.rejected")
    amount = Decimal(row["amount"])
    errors = validate_split([p.amount for p in parts], amount)
    lines = [
        _resolve_line(uow.conn, row, p.budget_line_id, f"/parts/{i}/budgetLineId")
        for i, p in enumerate(parts)
    ]
    if len({ln.line_key for ln in lines}) != len(lines):
        errors.append("Use each budget line once.")
    if errors:
        raise ValidationProblem(
            [{"pointer": "/parts", "detail": e} for e in errors], detail=errors[0]
        )
    now = clock.now()
    reversed_ = _reverse_all(uow, row, clean or "split", now, new_lines=lines)
    pairs = list(zip(lines, [p.amount for p in parts], strict=True))
    over = _check_budget(uow.conn, pairs, clean)
    posted = _post_parts(uow, row, pairs, clean, now)
    _decided(uow, allocation_id, "confirmed", clean, now, proposed_line_id=lines[0].id)
    uow.audit(
        "allocation.split",
        "allocation",
        allocation_id,
        department_id=row["department_id"],
        before={"status": row["status"], "reversed": reversed_},
        after={"status": "confirmed", "postings": posted, "overBudget": over, "reason": clean},
    )
    return get_allocation(uow.conn, allocation_id)


def reverse(
    uow: UnitOfWork,
    allocation_id: uuid.UUID,
    *,
    if_match: str | None,
    reason: str | None,
    clock: Clock = system_clock,
) -> Allocation:
    """Post reversal rows for every posting; the allocation goes back to the exceptions queue."""
    row = _load(uow, allocation_id, if_match)
    clean = _reason(reason)
    if not clean:
        raise ReasonRequired("Give a reason for the reversal.")
    if row["status"] != "confirmed":
        raise Conflict("Only confirmed allocations can be reversed.", code="allocation.not_posted")
    now = clock.now()
    reversed_ = _reverse_all(uow, row, clean, now)
    reasons = list(dict.fromkeys([*(row["exception_reasons"] or []), "reversed"]))
    repo.update_allocation(
        uow.conn,
        allocation_id,
        {
            "status": "open",
            "decision": None,
            "decided_by": uow.actor_id,
            "decided_at": now,
            "reason": clean,
            "exception_reasons": reasons,
        },
        uow.actor_id,
        now,
    )
    uow.audit(
        "allocation.reversed",
        "allocation",
        allocation_id,
        department_id=row["department_id"],
        before={"status": "confirmed"},
        after={"status": "open", "reversed": reversed_, "reason": clean},
    )
    return get_allocation(uow.conn, allocation_id)


# --------------------------------------------------------------------------- bulk


_bulk_lock = threading.Lock()
_bulk_running = 0


@contextmanager
def bulk_slot(limit: int) -> Iterator[None]:
    """Cap concurrent bulk requests per process (429 above the cap)."""
    global _bulk_running
    with _bulk_lock:
        if _bulk_running >= limit:
            raise RateLimited(5, "Another bulk request is running. Try again shortly.")
        _bulk_running += 1
    try:
        yield
    finally:
        with _bulk_lock:
            _bulk_running -= 1


@dataclass(frozen=True)
class BulkItem:
    allocation_id: uuid.UUID
    etag: str
    budget_line_id: uuid.UUID | None = None
    reason: str | None = None


@dataclass
class BulkResult:
    index: int
    status: int
    allocation: Allocation | None = None
    problem: dict[str, Any] | None = None


@dataclass
class BulkOutcome:
    results: list[BulkResult] = field(default_factory=list)


def _bulk_line_keys(conn: Connection, items: list[BulkItem]) -> list[str]:
    """Line keys a bulk confirm may post to (unknown items are skipped; confirm reports them)."""
    keys = []
    for item in items:
        row = repo.get_allocation(conn, item.allocation_id)
        line_id = item.budget_line_id or (row["proposed_line_id"] if row else None)
        line = budget_service.find_line(conn, line_id) if line_id else None
        if line is not None:
            keys.append(line.line_key)
    return keys


def bulk_confirm(
    uow: UnitOfWork,
    items: list[BulkItem],
    *,
    max_items: int,
    max_concurrent: int,
    clock: Clock = system_clock,
) -> BulkOutcome:
    """Confirm many allocations; each item runs in its own savepoint and reports its result."""
    if len(items) > max_items:
        raise ValidationProblem(
            [{"pointer": "/items", "detail": f"At most {max_items} items."}],
            detail="Too many items.",
        )
    outcome = BulkOutcome()
    with bulk_slot(max_concurrent):
        # Every lock is held until the batch commits, so take the target lines' ledger locks up
        # front in sorted order, and lock allocation rows in id order. Results keep the request
        # order.
        _lock_lines(uow.conn, _bulk_line_keys(uow.conn, items))
        for index, item in sorted(enumerate(items), key=lambda p: p[1].allocation_id):
            try:
                with uow.conn.begin_nested():
                    allocation = confirm(
                        uow,
                        item.allocation_id,
                        if_match=item.etag,
                        budget_line_id=item.budget_line_id,
                        reason=item.reason,
                        clock=clock,
                    )
                outcome.results.append(BulkResult(index, 200, allocation=allocation))
            except AppError as exc:
                outcome.results.append(
                    BulkResult(index, exc.status, problem=exc.to_problem(request_id=uow.request_id))
                )
        outcome.results.sort(key=lambda r: r.index)
        uow.audit(
            "allocation.bulk_confirmed",
            "allocation",
            None,
            after={
                "items": len(items),
                "confirmed": sum(1 for r in outcome.results if r.status == 200),
                "failed": sum(1 for r in outcome.results if r.status != 200),
            },
        )
    return outcome


# --------------------------------------------------------------------------- queries


def get_allocation(conn: Connection, allocation_id: uuid.UUID) -> Allocation:
    row = repo.get_allocation(conn, allocation_id)
    if row is None:
        raise NotFound("allocation not found", code="allocation.not_found")
    return _to_allocation(conn, row)


def list_allocations(
    conn: Connection,
    filters: AllocationFilters,
    *,
    after: tuple[str, uuid.UUID] | None = None,
    limit: int = 50,
) -> tuple[list[Allocation], tuple[str, uuid.UUID] | None]:
    rows = repo.list_allocations(conn, filters, after=after, limit=limit + 1)
    page = rows[:limit]
    nxt = (str(page[-1]["sort_key"]), page[-1]["id"]) if len(rows) > limit and page else None
    return [_to_allocation(conn, r) for r in page], nxt


def allocations_for_invoices(
    conn: Connection, invoice_ids: list[uuid.UUID]
) -> dict[uuid.UUID, Allocation]:
    return {r["invoice_id"]: _to_allocation(conn, r) for r in repo.for_invoices(conn, invoice_ids)}


def status_counts(conn: Connection) -> dict[str, int]:
    return repo.counts(conn)


def exception_reason_counts(conn: Connection) -> dict[str, int]:
    return repo.reason_counts(conn)


def ledger_entries(conn: Connection, allocation_id: uuid.UUID) -> list[LedgerEntry]:
    get_allocation(conn, allocation_id)
    return [LedgerEntry.from_row(r) for r in repo.entries_for(conn, allocation_id)]


def line_entries(
    conn: Connection,
    line_key: str,
    *,
    after: tuple[str, uuid.UUID] | None = None,
    limit: int = 50,
) -> tuple[list[LedgerEntry], tuple[str, uuid.UUID] | None]:
    rows = repo.entries_for_line(conn, line_key, after=after, limit=limit + 1)
    page = rows[:limit]
    nxt = (
        (page[-1]["posted_at"].isoformat(), page[-1]["id"]) if len(rows) > limit and page else None
    )
    return [LedgerEntry.from_row(r) for r in page], nxt


def balances(conn: Connection, lines: list[budget_service.BudgetLine]) -> list[LineBalance]:
    found = repo.balances_for(conn, [ln.line_key for ln in lines])
    return [
        LineBalance(
            line,
            Decimal(found[line.line_key]["spent"]) if line.line_key in found else Decimal(0),
            int(found[line.line_key]["postings"]) if line.line_key in found else 0,
        )
        for line in lines
    ]


def candidate_lines_for(
    conn: Connection, allocation_id: uuid.UUID, *, q: str | None, limit: int = 50
) -> list[LineBalance]:
    """Active lines an allocation may be moved to (same department, fiscal year, currency)."""
    allocation = get_allocation(conn, allocation_id)
    if not allocation.fiscal_year:
        return []
    lines, _ = budget_service.list_lines(
        conn,
        active_only=True,
        fiscal_year=allocation.fiscal_year,
        department_id=allocation.department_id,
        currency=allocation.currency,
        q=q,
        limit=limit,
    )
    return balances(conn, lines)


@dataclass(frozen=True)
class DepartmentBurn:
    department_id: uuid.UUID
    department_code: str
    department_name: str
    currency: str
    budget: Decimal
    spent: Decimal
    lines: int

    @property
    def remaining(self) -> Decimal:
        return self.budget - self.spent


def burn_by_department(conn: Connection, fiscal_year: str) -> list[DepartmentBurn]:
    """Budget (active version) and spend (ledger) per department and currency."""
    spent = {
        (r["department_id"], r["currency"].strip()): Decimal(r["spent"])
        for r in repo.spent_by_department(conn, fiscal_year)
    }
    return [
        DepartmentBurn(
            department_id=t["department_id"],
            department_code=t["department_code"],
            department_name=t["department_name"],
            currency=t["currency"].strip(),
            budget=Decimal(t["amount"]),
            spent=spent.get((t["department_id"], t["currency"].strip()), Decimal(0)),
            lines=int(t["lines"]),
        )
        for t in budget_service.totals_by_department(conn, fiscal_year)
    ]


def current_fiscal_year(today: date, start_month: int) -> str:
    if start_month == 1:
        return f"FY{today.year}"
    return f"FY{today.year + 1}" if today.month >= start_month else f"FY{today.year}"


# --------------------------------------------------------------------------- monthly burn export

register_permission(
    "budget:export", "Export the monthly budget burn as CSV (CFO report)", ["Admin", "Finance"]
)


def monthly_burn_rows(
    conn: Connection,
    fiscal_year: str,
    *,
    start_month: int,
    department_id: uuid.UUID | None = None,
    page_size: int = 500,
) -> Iterator[list[str]]:
    """CSV rows (without the header) of the monthly burn: one row per active budget line and
    month of the fiscal year. Spend comes from the ledger and is dated by the invoice date.
    Row-level security limits both budget lines and ledger to the caller's departments."""
    months = fiscal_months(fiscal_year, start_month)
    entries = repo.ledger_by_line_and_invoice(conn, fiscal_year, department_id)
    invoices = invoices_service.invoices_by_id(conn, list({e["invoice_id"] for e in entries}))
    spend: dict[str, dict[date, Decimal]] = {}
    for entry in entries:
        invoice = invoices.get(entry["invoice_id"])
        when = invoice.invoice_date if invoice and invoice.invoice_date else None
        month = month_of(when or entry["first_posted_at"].date())
        month = min(max(month, months[0]), months[-1])
        by_month = spend.setdefault(entry["line_key"], {})
        by_month[month] = by_month.get(month, Decimal(0)) + Decimal(entry["spent"])
    after: tuple[str, uuid.UUID] | None = None
    while True:
        lines, after = budget_service.list_lines(
            conn,
            active_only=True,
            fiscal_year=fiscal_year,
            department_id=department_id,
            after=after,
            limit=page_size,
        )
        for line in lines:
            yield from monthly_rows(
                BurnLine(
                    line_key=line.line_key,
                    fiscal_year=line.fiscal_year,
                    department_code=line.department_code,
                    department_name=line.department_name,
                    cost_centre=line.cost_centre,
                    project_code=line.project_code,
                    vendor=line.vendor_name,
                    description=line.description,
                    currency=line.currency,
                    budget=line.amount,
                ),
                spend.pop(line.line_key, {}),
                months,
            )
        if after is None:
            break
    # Spend on lines that are no longer in the active budget version (kept, never dropped).
    for key in sorted(spend):
        parts = key.split("|")
        cost_centre, project = (parts[2], parts[3]) if len(parts) >= 5 else ("", "")
        currency = parts[4] if len(parts) >= 5 else ""
        yield from monthly_rows(
            BurnLine(
                line_key=key,
                fiscal_year=fiscal_year,
                department_code="",
                department_name="",
                cost_centre=cost_centre,
                project_code=project,
                vendor=None,
                description="Spend on a line not in the active budget",
                currency=currency,
                budget=None,
            ),
            spend[key],
            months,
        )


__all__ = [
    "Allocation",
    "AllocationFilters",
    "AllocationSteps",
    "BulkItem",
    "BulkOutcome",
    "CandidateView",
    "DepartmentBurn",
    "LedgerEntry",
    "LineBalance",
    "OverBudgetReasonRequired",
    "SplitPart",
    "allocations_for_invoices",
    "balances",
    "bulk_confirm",
    "burn_by_department",
    "candidate_lines_for",
    "confirm",
    "current_fiscal_year",
    "exception_reason_counts",
    "get_allocation",
    "invoice_block",
    "ledger_entries",
    "line_entries",
    "list_allocations",
    "monthly_burn_rows",
    "ranking_inputs",
    "reassign",
    "reject",
    "reverse",
    "split",
    "status_counts",
]
