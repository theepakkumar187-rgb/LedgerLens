"""Verification of model-extracted contract values (standards section 8).

Every proposed value must come with a quote that exists on the document. A value whose quote
cannot be found, or that does not parse, becomes null and goes to review. Confidence is computed
from evidence, never taken from the model:

    quote found on the page   0.45 (exact match) or 0.40 (only after removing hyphenation)
    value parses for its type 0.20
    business rules pass       0.15
    second reading agrees     0.20  (the value is read again from the quote with fixed rules)

Values below the review threshold, key terms whose second reading disagrees and values that
break a business rule go to the review queue with the reasons.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from dateutil.relativedelta import relativedelta

from ledgerlens.modules.contracts.domain.fields import (
    CLAUSE_TYPES,
    FIELD_SPECS,
    FieldSpec,
    FieldValueError,
    parse_model_value,
    second_reading_agrees,
)

REVIEW_THRESHOLD = Decimal("0.75")
WEIGHT_QUOTE_EXACT = Decimal("0.45")
WEIGHT_QUOTE_DEHYPHENATED = Decimal("0.40")
WEIGHT_PARSES = Decimal("0.20")
WEIGHT_RULES = Decimal("0.15")
WEIGHT_AGREES = Decimal("0.20")
TERM_TOLERANCE_DAYS = 3


@dataclass(frozen=True)
class Located:
    """Where a quote was found: page number and bounding box JSON (PDF points, top-left)."""

    page: int
    bbox: dict[str, Any]
    method: str  # exact | dehyphenated


Locator = Callable[[str, int | None], Located | None]


@dataclass(frozen=True)
class VerifiedField:
    name: str
    value_type: str
    value: Any
    page: int | None
    quote: str | None
    bbox: dict[str, Any] | None
    confidence: Decimal
    factors: dict[str, Any]
    status: str  # verified | needs_review | not_found
    reasons: tuple[str, ...]
    proposed_value: Any
    proposed_page: int | None
    proposed_quote: str | None

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "valueType": self.value_type,
            "value": self.value,
            "page": self.page,
            "quote": self.quote,
            "bbox": self.bbox,
            "confidence": str(self.confidence),
            "factors": self.factors,
            "status": self.status,
            "reasons": list(self.reasons),
            "proposedValue": self.proposed_value,
            "proposedPage": self.proposed_page,
            "proposedQuote": self.proposed_quote,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> VerifiedField:
        return cls(
            name=data["name"],
            value_type=data["valueType"],
            value=data["value"],
            page=data["page"],
            quote=data["quote"],
            bbox=data["bbox"],
            confidence=Decimal(data["confidence"]),
            factors=data["factors"],
            status=data["status"],
            reasons=tuple(data["reasons"]),
            proposed_value=data["proposedValue"],
            proposed_page=data["proposedPage"],
            proposed_quote=data["proposedQuote"],
        )


@dataclass(frozen=True)
class VerifiedClause:
    clause_type: str
    title: str
    summary: str
    page: int | None
    quote: str | None
    bbox: dict[str, Any] | None
    verified: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "clauseType": self.clause_type,
            "title": self.title,
            "summary": self.summary,
            "page": self.page,
            "quote": self.quote,
            "bbox": self.bbox,
            "verified": self.verified,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> VerifiedClause:
        return cls(
            clause_type=data["clauseType"],
            title=data["title"],
            summary=data["summary"],
            page=data["page"],
            quote=data["quote"],
            bbox=data["bbox"],
            verified=data["verified"],
        )


@dataclass(frozen=True)
class Verification:
    fields: tuple[VerifiedField, ...]
    clauses: tuple[VerifiedClause, ...]

    def field(self, name: str) -> VerifiedField:
        return next(f for f in self.fields if f.name == name)

    @property
    def review_count(self) -> int:
        return sum(1 for f in self.fields if f.status == "needs_review")

    @property
    def document_kind(self) -> str | None:
        value = self.field("document_kind").value
        return str(value) if value is not None else None


@dataclass
class _Draft:
    spec: FieldSpec
    proposed_value: Any = None
    proposed_page: int | None = None
    proposed_quote: str | None = None
    value: Any = None
    located: Located | None = None
    parses: bool = False
    agrees: bool = False
    reasons: list[str] = field(default_factory=list)


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _draft(spec: FieldSpec, raw: dict[str, Any] | None, locate: Locator) -> _Draft:
    draft = _Draft(spec)
    if raw is None:
        return draft
    draft.proposed_value = _clean_text(raw.get("value"))
    draft.proposed_quote = _clean_text(raw.get("quote"))
    page = raw.get("page")
    draft.proposed_page = page if isinstance(page, int) and not isinstance(page, bool) else None
    if draft.proposed_value is None:
        return draft
    if draft.proposed_quote is None:
        draft.reasons.append("quote_missing")
        return draft
    located = locate(draft.proposed_quote, draft.proposed_page)
    if located is None:
        draft.reasons.append("quote_not_found")
        return draft
    try:
        value = parse_model_value(spec, draft.proposed_value, _clean_text(raw.get("currency")))
    except FieldValueError:
        draft.located = located
        draft.reasons.append("value_unparseable")
        return draft
    draft.located = located
    draft.value = value
    draft.parses = True
    draft.agrees = second_reading_agrees(spec, value, draft.proposed_quote)
    return draft


def _rule_failures(drafts: dict[str, _Draft]) -> dict[str, list[str]]:
    failures: dict[str, list[str]] = {}

    def fail(rule: str, *names: str) -> None:
        for name in names:
            failures.setdefault(name, []).append(f"rule:{rule}")

    start = drafts["effective_date"].value
    end = drafts["end_date"].value
    term = drafts["initial_term_months"].value
    if start and end:
        start_d, end_d = date.fromisoformat(start), date.fromisoformat(end)
        if end_d <= start_d:
            fail("end_after_start", "end_date")
        elif term:
            expected = start_d + relativedelta(months=int(term)) - timedelta(days=1)
            if abs((expected - end_d).days) > TERM_TOLERANCE_DAYS:
                fail("term_matches_dates", "end_date", "initial_term_months")
    if drafts["renewal_term_months"].value and drafts["auto_renew"].value is False:
        fail("renewal_term_needs_auto_renew", "renewal_term_months")
    annual = drafts["annual_value"].value
    if annual is not None and Decimal(annual["amount"]) <= 0:
        fail("positive_amount", "annual_value")
    return failures


def _score(draft: _Draft, rules_pass: bool) -> tuple[Decimal, dict[str, Any]]:
    located = draft.located
    quote_weight = Decimal(0)
    if located is not None:
        quote_weight = (
            WEIGHT_QUOTE_EXACT if located.method == "exact" else WEIGHT_QUOTE_DEHYPHENATED
        )
    score = quote_weight
    if draft.parses:
        score += WEIGHT_PARSES
        if rules_pass:
            score += WEIGHT_RULES
        if draft.agrees:
            score += WEIGHT_AGREES
    factors = {
        "quoteFound": located is not None,
        "quoteMatch": located.method if located else None,
        "valueParses": draft.parses,
        "rulesPass": rules_pass if draft.parses else None,
        "secondReadingAgrees": draft.agrees if draft.parses else None,
    }
    return score.quantize(Decimal("0.0001")), factors


def verify_extraction(
    data: dict[str, Any], locate: Locator, *, document_kind_hint: str | None = None
) -> Verification:
    """Verify one `extract_contract` output against the document (through `locate`)."""
    raw_by_name: dict[str, dict[str, Any]] = {}
    for item in data.get("fields", []) or []:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            raw_by_name.setdefault(item["name"], item)
    drafts = {spec.name: _draft(spec, raw_by_name.get(spec.name), locate) for spec in FIELD_SPECS}
    kind = drafts["document_kind"].value or document_kind_hint
    failures = _rule_failures(drafts)

    fields: list[VerifiedField] = []
    for spec in FIELD_SPECS:
        draft = drafts[spec.name]
        reasons = list(draft.reasons)
        if draft.value is None:
            if not reasons and spec.required and kind in (None, "agreement"):
                reasons.append("missing_required")
            status = "needs_review" if reasons else "not_found"
            _, factors = _score(draft, rules_pass=False)
            fields.append(
                VerifiedField(
                    name=spec.name,
                    value_type=spec.value_type,
                    value=None,
                    page=None,
                    quote=None,
                    bbox=None,
                    confidence=Decimal("0.0000"),
                    factors=factors,
                    status=status,
                    reasons=tuple(reasons),
                    proposed_value=draft.proposed_value,
                    proposed_page=draft.proposed_page,
                    proposed_quote=draft.proposed_quote,
                )
            )
            continue
        rule_reasons = failures.get(spec.name, [])
        score, factors = _score(draft, rules_pass=not rule_reasons)
        reasons.extend(rule_reasons)
        if spec.key and not draft.agrees:
            reasons.append("second_reading_disagrees")
        if score < REVIEW_THRESHOLD and "low_confidence" not in reasons:
            reasons.append("low_confidence")
        if draft.located is None:  # unreachable: a parsed value always has a located quote
            raise RuntimeError("verified value without a located quote")
        fields.append(
            VerifiedField(
                name=spec.name,
                value_type=spec.value_type,
                value=draft.value,
                page=draft.located.page,
                quote=draft.proposed_quote,
                bbox=draft.located.bbox,
                confidence=score,
                factors=factors,
                status="needs_review" if reasons else "verified",
                reasons=tuple(reasons),
                proposed_value=draft.proposed_value,
                proposed_page=draft.proposed_page,
                proposed_quote=draft.proposed_quote,
            )
        )

    clauses: list[VerifiedClause] = []
    for item in data.get("clauses", []) or []:
        if not isinstance(item, dict):
            continue
        clause_type = item.get("clause_type")
        if clause_type not in CLAUSE_TYPES:
            clause_type = "other"
        quote = _clean_text(item.get("quote"))
        page = item.get("page") if isinstance(item.get("page"), int) else None
        located = locate(quote, page) if quote else None
        clauses.append(
            VerifiedClause(
                clause_type=str(clause_type),
                title=(_clean_text(item.get("title")) or str(clause_type))[:200],
                summary=(_clean_text(item.get("summary")) or "")[:1000],
                page=located.page if located else None,
                quote=quote if located else None,
                bbox=located.bbox if located else None,
                verified=located is not None,
            )
        )
    return Verification(tuple(fields), tuple(clauses))
