"""Allocation matching and ledger rules. Pure functions.

Confidence is computed from checkable facts, never taken from the model:

    ranking   0.30  model score of the chosen line (a learned rule counts as 0.60: it stands
                    for both the ranking and the project code, because a person confirmed it)
    project   0.30  the printed project code equals the line's project code
    vendor    0.20  the line names the invoice's vendor (0.10 while the vendor match is only
                    proposed)
    unique    0.10  no other candidate matches on both project code and vendor
    margin    0.10  the chosen line leads the next one by at least 0.30, or is the only one

An allocation posts without a person only at or above the auto-confirm threshold, within the
remaining budget and without blocking reasons; everything else goes to the exceptions queue.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Literal

Method = Literal["rule", "model", "heuristic", "none"]
VendorStatus = Literal["confirmed", "proposed", "unknown"]

W_RANKING = Decimal("0.30")
W_RULE = Decimal("0.60")
W_PROJECT = Decimal("0.30")
W_VENDOR = Decimal("0.20")
W_VENDOR_PROPOSED = Decimal("0.10")
W_UNIQUE = Decimal("0.10")
W_MARGIN = Decimal("0.10")
MARGIN = 0.30
SCALE = Decimal("0.0001")
MAX_CANDIDATES = 10

#: Reasons that always send an allocation to a person.
BLOCKING_REASONS = frozenset(
    {
        "over_budget",
        "no_candidates",
        "no_budget",
        "no_fiscal_year",
        "no_amount",
        "invoice_needs_review",
        "vendor_unconfirmed",
        "vendor_unknown",
        "ranking_unavailable",
        "no_match",
    }
)


@dataclass(frozen=True)
class InvoiceFacts:
    project_code: str | None
    vendor_id: Any | None
    vendor_status: VendorStatus
    amount: Decimal | None
    currency: str | None
    fiscal_year: str | None
    needs_review: bool = False


@dataclass(frozen=True)
class Candidate:
    ref: str
    line_id: Any
    line_key: str
    cost_centre: str
    project_code: str
    vendor_id: Any | None
    vendor_name: str | None
    description: str
    budget: Decimal
    currency: str

    def prompt_json(self) -> dict[str, str | None]:
        return {
            "ref": self.ref,
            "costCentre": self.cost_centre,
            "projectCode": self.project_code,
            "vendor": self.vendor_name,
            "description": self.description,
            "budget": f"{self.budget:.4f}",
            "currency": self.currency,
        }


def project_match(invoice: InvoiceFacts, candidate: Candidate) -> bool:
    return bool(invoice.project_code) and (
        (invoice.project_code or "").strip().upper() == candidate.project_code.strip().upper()
    )


def vendor_match(invoice: InvoiceFacts, candidate: Candidate) -> bool:
    return invoice.vendor_id is not None and candidate.vendor_id == invoice.vendor_id


def order_candidates(candidates: Sequence[Candidate]) -> list[Candidate]:
    """Stable order and refs L1..Ln, so the same budget gives the same prompt input."""
    ordered = sorted(candidates, key=lambda c: (c.cost_centre, c.project_code, c.description))
    return [
        Candidate(
            ref=f"L{i}",
            line_id=c.line_id,
            line_key=c.line_key,
            cost_centre=c.cost_centre,
            project_code=c.project_code,
            vendor_id=c.vendor_id,
            vendor_name=c.vendor_name,
            description=c.description,
            budget=c.budget,
            currency=c.currency,
        )
        for i, c in enumerate(ordered[:MAX_CANDIDATES], start=1)
    ]


def model_scores(data: dict[str, Any], refs: Sequence[str]) -> tuple[dict[str, float], str | None]:
    """Scores per known ref (clamped to 0..1) and the model's best ref (if known)."""
    scores: dict[str, float] = {}
    for item in data.get("ranking") or []:
        ref = str(item.get("candidate"))
        if ref in refs and ref not in scores:
            try:
                score = float(item.get("score", 0))
            except (TypeError, ValueError):
                score = 0.0
            scores[ref] = min(1.0, max(0.0, score))
    best = data.get("best_candidate")
    best_ref = str(best) if best in refs else None
    if best_ref is None and scores:
        best_ref = max(scores, key=lambda r: (scores[r], -refs.index(r)))
    return scores, best_ref


def heuristic_scores(invoice: InvoiceFacts, candidates: Sequence[Candidate]) -> dict[str, float]:
    """Fallback ranking when the model is unavailable: project code, then vendor."""
    return {
        c.ref: 0.6 * project_match(invoice, c) + 0.4 * vendor_match(invoice, c) for c in candidates
    }


@dataclass(frozen=True)
class Score:
    confidence: Decimal
    factors: dict[str, Any]


def score_choice(
    invoice: InvoiceFacts,
    candidates: Sequence[Candidate],
    chosen: Candidate,
    *,
    method: Method,
    scores: dict[str, float],
    rule_confirmations: int = 0,
) -> Score:
    factors: dict[str, Any] = {"method": method}
    total = Decimal(0)
    if method == "rule":
        total += W_RULE
        factors["rule"] = True
        factors["ruleConfirmations"] = rule_confirmations
    else:
        ranking = Decimal(str(scores.get(chosen.ref, 0.0))) if method == "model" else Decimal(0)
        total += (W_RANKING * ranking).quantize(SCALE, rounding=ROUND_HALF_EVEN)
        factors["modelScore"] = float(scores.get(chosen.ref, 0.0)) if method == "model" else None
        if project_match(invoice, chosen):
            total += W_PROJECT
        factors["projectCode"] = project_match(invoice, chosen)
    if vendor_match(invoice, chosen):
        total += W_VENDOR if invoice.vendor_status == "confirmed" else W_VENDOR_PROPOSED
    factors["vendor"] = invoice.vendor_status if vendor_match(invoice, chosen) else None
    strong = [c for c in candidates if project_match(invoice, c) and vendor_match(invoice, c)]
    unique = method == "rule" or (len(strong) == 1 and strong[0].ref == chosen.ref)
    if unique:
        total += W_UNIQUE
    factors["unique"] = unique
    others = sorted((s for r, s in scores.items() if r != chosen.ref), reverse=True)
    lead = scores.get(chosen.ref, 0.0) - (others[0] if others else 0.0)
    margin = method == "rule" or len(candidates) == 1 or lead >= MARGIN
    if margin:
        total += W_MARGIN
    factors["margin"] = margin
    return Score(min(total, Decimal(1)).quantize(SCALE), factors)


@dataclass(frozen=True)
class Balance:
    budget: Decimal
    spent: Decimal

    @property
    def remaining(self) -> Decimal:
        return self.budget - self.spent

    def over_after(self, amount: Decimal) -> bool:
        """Posting `amount` would take the line over budget (credits never do)."""
        return amount > 0 and self.spent + amount > self.budget


@dataclass
class Decision:
    auto_confirm: bool
    reasons: list[str] = field(default_factory=list)


def decide(
    *,
    confidence: Decimal,
    threshold: Decimal,
    reasons: Sequence[str],
    balance: Balance | None,
    amount: Decimal | None,
) -> Decision:
    found = list(dict.fromkeys(reasons))
    if balance is not None and amount is not None and balance.over_after(amount):
        found.append("over_budget")
    if confidence < threshold:
        found.append("low_confidence")
    found = list(dict.fromkeys(found))
    blocking = [r for r in found if r in BLOCKING_REASONS or r == "low_confidence"]
    return Decision(auto_confirm=not blocking, reasons=found)


def validate_split(amounts: Sequence[Decimal], total: Decimal) -> list[str]:
    errors: list[str] = []
    if len(amounts) < 2:
        errors.append("A split needs at least two lines.")
    if any(a == 0 for a in amounts):
        errors.append("Every part needs an amount.")
    if total > 0 and any(a < 0 for a in amounts):
        errors.append("Parts must be positive.")
    if total < 0 and any(a > 0 for a in amounts):
        errors.append("Parts of a credit must be negative.")
    if sum(amounts, Decimal(0)) != total:
        errors.append(f"Parts must add up to {total:.2f}.")
    return errors
