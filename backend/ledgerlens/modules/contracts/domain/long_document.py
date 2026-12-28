"""Long documents (path C): split a contract into parts, route fields to parts, merge the
per-part answers with precedence rules and flag conflicts, and split bundles of agreements.

Rules:
- Parts are built from whole sections. A section (a numbered clause, a schedule or exhibit, an
  amendment) is never cut, so a clause or a table inside it always stays in one part. A
  section larger than the part size becomes a part of its own.
- An amendment section starts a new part, so its statements can take precedence.
- Definitions sections (wherever they are, also in an exhibit) are attached to every part.
- Fields are routed to the parts whose text mentions them; identity fields always go to the
  first part; a field nothing mentions goes to the first part.
- Merging: identity fields come from the earliest base part that states them; commercial terms
  stated in an amendment part prevail over the base text (the latest amendment wins). Different
  values for the same field are kept as a conflict with every quote, for a reviewer.
"""

from __future__ import annotations

import contextlib
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

PartKind = Literal["base", "amendment"]
SectionKind = Literal["body", "definitions", "amendment", "schedule", "signature"]

_NUMBERED = re.compile(r"^(\d{1,3}(?:\.\d{1,2})*)\.?\s+([A-Z][A-Za-z ,&'/()-]{2,80})$")
_SCHEDULE = re.compile(r"^(schedule|annex|appendix|exhibit)\s+([0-9A-Z]{1,3})\b(.*)$", re.I)
_AMENDMENT_TITLE = re.compile(r"^(amendment|variation|addendum)\b.*", re.I)
_SIGNATURE = re.compile(r"^(signature page|in witness whereof)", re.I)
_DEFINITIONS = re.compile(r"\b(definitions|interpretation|defined terms)\b", re.I)
_FOOTER = re.compile(r"\bPage \d+( of \d+)?\s*$")
_AGREEMENT_REFERENCE = re.compile(
    r"^(?:Agreement|Contract|Lease|Licence|License) Reference:\s*(\S+)\s*$"
)

#: Fields that identify the agreement: taken from the earliest base part, never from amendments.
IDENTITY_FIELDS = (
    "title",
    "contract_number",
    "parent_reference",
    "document_kind",
    "contract_type",
    "vendor_name",
    "customer_name",
    "effective_date",
)
#: Keywords that route a field to the parts that mention it (casefolded substring match).
FIELD_KEYWORDS: dict[str, tuple[str, ...]] = {
    "end_date": ("term", "ends on", "expire", "expiry"),
    "initial_term_months": ("initial term", "term of", "months"),
    "auto_renew": ("renew", "renewal"),
    "renewal_term_months": ("renew", "renewal", "successive"),
    "notice_period_days": ("notice", "non-renewal"),
    "annual_value": ("annual fee", "annual charge", "annual rent", "fees", "charges", "price"),
    "payment_terms_days": ("payable within", "invoices are payable", "payment"),
    "governing_law": ("governed by", "governing law", "jurisdiction"),
}
MAX_PARTS_PER_FIELD = 3
#: Tokens are estimated as characters / 4 (English prose).
CHARS_PER_TOKEN = 4
OUTPUT_TOKENS_PER_PART = 1_500
PROMPT_OVERHEAD_TOKENS = 1_200


@dataclass(frozen=True)
class Section:
    title: str | None
    kind: SectionKind
    lines: tuple[tuple[int, str], ...]

    @property
    def first_page(self) -> int:
        return self.lines[0][0]

    @property
    def last_page(self) -> int:
        return self.lines[-1][0]

    @property
    def chars(self) -> int:
        return sum(len(text) + 1 for _, text in self.lines)


@dataclass(frozen=True)
class Part:
    index: int
    kind: PartKind
    sections: tuple[Section, ...]

    @property
    def first_page(self) -> int:
        return self.sections[0].first_page

    @property
    def last_page(self) -> int:
        return self.sections[-1].last_page

    @property
    def chars(self) -> int:
        return sum(s.chars for s in self.sections)

    def pages(self) -> list[tuple[int, str]]:
        """The part's text per page (only the lines that belong to this part)."""
        out: dict[int, list[str]] = {}
        for section in self.sections:
            for page, text in section.lines:
                out.setdefault(page, []).append(text)
        return [(page, "\n".join(lines)) for page, lines in sorted(out.items())]

    def text(self) -> str:
        return "\n".join(text for s in self.sections for _, text in s.lines)

    def titles(self) -> list[str]:
        return [s.title for s in self.sections if s.title]


@dataclass(frozen=True)
class LongDocumentPlan:
    parts: tuple[Part, ...]
    definitions: tuple[Section, ...]
    routes: dict[int, tuple[str, ...]]

    def definition_pages(self) -> list[tuple[int, str]]:
        out: dict[int, list[str]] = {}
        for section in self.definitions:
            for page, text in section.lines:
                out.setdefault(page, []).append(text)
        return [(page, "\n".join(lines)) for page, lines in sorted(out.items())]

    def to_json(self) -> list[dict[str, Any]]:
        return [
            {
                "index": p.index,
                "kind": p.kind,
                "firstPage": p.first_page,
                "lastPage": p.last_page,
                "chars": p.chars,
                "sections": len(p.sections),
                "fields": list(self.routes.get(p.index, ())),
            }
            for p in self.parts
        ]


# --------------------------------------------------------------------------- sections


def _heading(line: str) -> tuple[str, SectionKind] | None:
    if len(line) > 90:
        return None
    schedule = _SCHEDULE.match(line)
    if schedule:
        kind: SectionKind = "definitions" if _DEFINITIONS.search(line) else "schedule"
        return line, kind
    numbered = _NUMBERED.match(line)
    if numbered:
        title = numbered.group(2).strip()
        if _DEFINITIONS.search(title):
            return line, "definitions"
        return line, "body"
    if line.isupper() and len(line) > 8 and _AMENDMENT_TITLE.match(line):
        return line, "amendment"
    if _SIGNATURE.match(line):
        return line, "signature"
    return None


def split_sections(pages: Sequence[tuple[int, str]]) -> list[Section]:
    """Sections in reading order. Page footers ("... Page 3") are dropped; text before the
    first heading forms an untitled first section (the cover)."""
    sections: list[Section] = []
    title: str | None = None
    kind: SectionKind = "body"
    lines: list[tuple[int, str]] = []
    in_amendment = False
    for page_number, text in pages:
        raw = [line.strip() for line in text.splitlines()]
        raw = [line for line in raw if line]
        if raw and _FOOTER.search(raw[-1]):
            raw = raw[:-1]
        for line in raw:
            heading = _heading(line)
            if heading is not None:
                if lines:
                    sections.append(Section(title, kind, tuple(lines)))
                title, kind = heading
                if kind == "amendment":
                    in_amendment = True
                elif kind == "body" and in_amendment:
                    # Numbered clauses inside an amendment belong to the amendment.
                    kind = "amendment"
                lines = [(page_number, line)]
            else:
                lines.append((page_number, line))
    if lines:
        sections.append(Section(title, kind, tuple(lines)))
    return sections


def build_parts(sections: Sequence[Section], part_chars: int) -> list[Part]:
    parts: list[Part] = []
    current: list[Section] = []
    current_kind: PartKind = "base"

    def flush() -> None:
        nonlocal current
        if current:
            parts.append(Part(len(parts), current_kind, tuple(current)))
            current = []

    for section in sections:
        kind: PartKind = "amendment" if section.kind == "amendment" else "base"
        size = sum(s.chars for s in current)
        if current and (kind != current_kind or size + section.chars > part_chars):
            flush()
        if not current:
            current_kind = kind
        current.append(section)
    flush()
    return parts


# --------------------------------------------------------------------------- routing


def route_fields(parts: Sequence[Part], field_names: Sequence[str]) -> dict[int, tuple[str, ...]]:
    routes: dict[int, set[str]] = {p.index: set() for p in parts}
    if not parts:
        return {}
    first_base = next((p for p in parts if p.kind == "base"), parts[0])
    texts = {p.index: p.text().casefold() for p in parts}
    for name in field_names:
        if name in IDENTITY_FIELDS:
            routes[first_base.index].add(name)
            continue
        keywords = FIELD_KEYWORDS.get(name, (name.replace("_", " "),))
        scored = sorted(
            (
                (sum(texts[p.index].count(k) for k in keywords), p.index)
                for p in parts
                if any(k in texts[p.index] for k in keywords)
            ),
            key=lambda item: (-item[0], item[1]),
        )
        chosen = [index for _, index in scored[:MAX_PARTS_PER_FIELD]]
        # Amendments that mention a field always get to state it.
        chosen += [
            p.index
            for p in parts
            if p.kind == "amendment"
            and p.index not in chosen
            and any(k in texts[p.index] for k in keywords)
        ]
        for index in chosen or [first_base.index]:
            routes[index].add(name)
    order = {name: i for i, name in enumerate(field_names)}
    return {i: tuple(sorted(names, key=order.__getitem__)) for i, names in routes.items()}


def plan_long_document(
    pages: Sequence[tuple[int, str]], field_names: Sequence[str], part_chars: int
) -> LongDocumentPlan:
    sections = split_sections(pages)
    definitions = tuple(s for s in sections if s.kind == "definitions")
    parts = build_parts(sections, part_chars)
    return LongDocumentPlan(tuple(parts), definitions, route_fields(parts, field_names))


def estimate_cost(
    plan: LongDocumentPlan,
    *,
    page_count: int,
    model_id: str,
    input_price_per_mtok: Decimal,
    output_price_per_mtok: Decimal,
    approval_page_limit: int,
) -> dict[str, Any]:
    definition_chars = sum(s.chars for s in plan.definitions)
    chars = sum(p.chars for p in plan.parts)
    input_tokens = sum(
        math.ceil((p.chars + definition_chars) / CHARS_PER_TOKEN) + PROMPT_OVERHEAD_TOKENS
        for p in plan.parts
    )
    output_tokens = OUTPUT_TOKENS_PER_PART * len(plan.parts)
    cost = (input_price_per_mtok * input_tokens + output_price_per_mtok * output_tokens) / Decimal(
        1_000_000
    )
    return {
        "pages": page_count,
        "characters": chars,
        "parts": len(plan.parts),
        "modelId": model_id,
        "inputTokens": input_tokens,
        "outputTokens": output_tokens,
        "costUsd": f"{cost.quantize(Decimal('0.0001'))}",
        "approvalPageLimit": approval_page_limit,
    }


# --------------------------------------------------------------------------- merging


@dataclass(frozen=True)
class Candidate:
    part: int
    part_kind: PartKind
    value: str
    currency: str | None
    page: int | None
    quote: str | None

    def to_json(self) -> dict[str, Any]:
        return {
            "part": self.part,
            "partKind": self.part_kind,
            "value": self.value,
            "currency": self.currency,
            "page": self.page,
            "quote": self.quote,
        }


@dataclass
class MergeResult:
    fields: list[dict[str, Any]]
    clauses: list[dict[str, Any]]
    conflicts: list[dict[str, Any]] = field(default_factory=list)


def _normal(value: str, currency: str | None) -> str:
    text = re.sub(r"\s+", " ", value.strip().casefold())
    with contextlib.suppress(InvalidOperation):
        text = f"{Decimal(text.replace(',', '')):.2f}"
    return f"{text} {currency or ''}".strip()


def merge_parts(
    answers: Sequence[tuple[Part, dict[str, Any]]], field_names: Sequence[str]
) -> MergeResult:
    """Merge per-part answers ({"fields": [...], "clauses": [...]}) into one extraction."""
    candidates: dict[str, list[Candidate]] = {name: [] for name in field_names}
    clauses: list[dict[str, Any]] = []
    seen_quotes: set[str] = set()
    for part, data in answers:
        for item in data.get("fields", []):
            name = item.get("name")
            if name not in candidates or item.get("value") in (None, ""):
                continue
            if part.kind == "amendment" and name in IDENTITY_FIELDS:
                continue
            candidates[name].append(
                Candidate(
                    part.index,
                    part.kind,
                    str(item["value"]),
                    item.get("currency"),
                    item.get("page"),
                    item.get("quote"),
                )
            )
        for clause in data.get("clauses", []):
            key = (clause.get("quote") or clause.get("title") or "").strip().casefold()
            if key and key not in seen_quotes:
                seen_quotes.add(key)
                clauses.append(clause)
    fields: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for name in field_names:
        found = candidates[name]
        if not found:
            fields.append(
                {"name": name, "value": None, "currency": None, "page": None, "quote": None}
            )
            continue
        amendments = [c for c in found if c.part_kind == "amendment"]
        if amendments and name not in IDENTITY_FIELDS:
            chosen = max(amendments, key=lambda c: c.part)
            resolution = "amendment_prevails"
        else:
            chosen = min(found, key=lambda c: c.part)
            resolution = "first_statement"
        fields.append(
            {
                "name": name,
                "value": chosen.value,
                "currency": chosen.currency,
                "page": chosen.page,
                "quote": chosen.quote,
            }
        )
        distinct = {_normal(c.value, c.currency) for c in found}
        if len(distinct) > 1:
            conflicts.append(
                {
                    "field": name,
                    "resolution": resolution,
                    "chosen": chosen.to_json(),
                    "candidates": [c.to_json() for c in found],
                }
            )
    return MergeResult(fields, clauses, conflicts)


# --------------------------------------------------------------------------- bundles


def detect_agreements(pages: Sequence[tuple[int, str]]) -> list[tuple[int, int, str]]:
    """Page ranges (first, last, reference) of separate agreements in one file. An agreement
    starts on a page whose first lines carry an agreement reference that differs from the
    previous one; amendments and renewals (which carry their own kind of reference) stay with
    the file they are in. One range means the file holds a single agreement."""
    starts: list[tuple[int, str]] = []
    for page_number, text in pages:
        head = [line.strip() for line in text.splitlines() if line.strip()][:5]
        for line in head:
            match = _AGREEMENT_REFERENCE.match(line)
            if match and (not starts or starts[-1][1] != match.group(1)):
                starts.append((page_number, match.group(1)))
                break
    if not pages:
        return []
    last_page = pages[-1][0]
    if len(starts) < 2:
        return [(pages[0][0], last_page, starts[0][1] if starts else "")]
    ranges = []
    for index, (first, reference) in enumerate(starts):
        last = starts[index + 1][0] - 1 if index + 1 < len(starts) else last_page
        if index == 0:
            first = pages[0][0]
        ranges.append((first, last, reference))
    return ranges
