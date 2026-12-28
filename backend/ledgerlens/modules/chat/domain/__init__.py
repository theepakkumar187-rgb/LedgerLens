"""Chat domain: the plan of an answer (route, tool, standalone question), the fixed read-only
query tools and their parameters, citation checks, the partial JSON reader used for streaming,
and the offline planner and extractive answerer used when no model is available.

Tools are a fixed list with typed parameters only; there is no free-form query. Their
parameters come from the plan (never from document text) and are validated here.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

Route = Literal["retrieval", "tool", "clarify"]
AnswerType = Literal[
    "answered", "not_found", "clarify", "tool", "not_allowed", "unverified", "error"
]
ToolName = Literal["spend_by_vendor", "renewals_in_window", "totals_by_department"]
TOOL_NAMES: tuple[ToolName, ...] = ("spend_by_vendor", "renewals_in_window", "totals_by_department")
TOOL_LABELS: dict[str, str] = {
    "spend_by_vendor": "Spend by vendor",
    "renewals_in_window": "Renewals in a window",
    "totals_by_department": "Budget totals by department",
}
DEFAULT_WINDOW_DAYS = 90
MAX_WINDOW_DAYS = 730
_FISCAL_YEAR = re.compile(r"^FY\d{4}$")
_DEPARTMENT = re.compile(r"^[A-Z0-9_-]{1,16}$")
_REF = re.compile(r"\[(S\d{1,2})\]")
_WORD = re.compile(r"[a-z0-9]+")

NOT_FOUND_TEXT = (
    "I could not find this in the documents you can access. Try other words, or check that the"
    " document has been uploaded to one of your departments."
)
CLARIFY_TEXT = "Which contract, vendor or invoice do you mean?"


# --------------------------------------------------------------------------- plan and tools


@dataclass(frozen=True)
class ToolCall:
    name: ToolName
    vendor: str | None = None
    days: int | None = None
    fiscal_year: str | None = None
    department_code: str | None = None

    def to_json(self) -> dict[str, Any]:
        args: dict[str, Any] = {}
        if self.name == "spend_by_vendor":
            args = {"vendor": self.vendor, "fiscalYear": self.fiscal_year}
        elif self.name == "renewals_in_window":
            args = {"days": self.days}
        else:
            args = {"fiscalYear": self.fiscal_year, "departmentCode": self.department_code}
        return {"name": self.name, "args": args}


@dataclass(frozen=True)
class Plan:
    standalone_question: str
    route: Route
    tool: ToolCall | None = None
    clarifying_question: str | None = None
    offline: bool = False


class InvalidToolCall(ValueError):
    pass


def validate_tool(
    name: str | None,
    *,
    vendor: Any = None,
    days: Any = None,
    fiscal_year: Any = None,
    department_code: Any = None,
) -> ToolCall:
    """Typed, bounded parameters for one of the fixed tools (anything else is rejected)."""
    if name not in TOOL_NAMES:
        raise InvalidToolCall(f"unknown tool {name!r}")
    clean_vendor = None
    if vendor is not None:
        clean_vendor = re.sub(r"\s+", " ", str(vendor)).strip()[:100] or None
    clean_days = None
    if name == "renewals_in_window":
        try:
            clean_days = int(days) if days is not None else DEFAULT_WINDOW_DAYS
        except (TypeError, ValueError) as exc:
            raise InvalidToolCall("days must be a whole number") from exc
        if not 1 <= clean_days <= MAX_WINDOW_DAYS:
            raise InvalidToolCall(f"days must be between 1 and {MAX_WINDOW_DAYS}")
    clean_fy = None
    if fiscal_year:
        clean_fy = str(fiscal_year).strip().upper().replace(" ", "")
        if not _FISCAL_YEAR.match(clean_fy):
            raise InvalidToolCall("fiscal year looks like FY2027")
    clean_department = None
    if department_code:
        clean_department = str(department_code).strip().upper()
        if not _DEPARTMENT.match(clean_department):
            raise InvalidToolCall("invalid department code")
    return ToolCall(
        name,
        vendor=clean_vendor if name == "spend_by_vendor" else None,
        days=clean_days,
        fiscal_year=clean_fy if name != "renewals_in_window" else None,
        department_code=clean_department if name == "totals_by_department" else None,
    )


def plan_from_model(data: dict[str, Any], question: str) -> Plan:
    """Turn `chat_plan.v1` output into a plan; an invalid tool call falls back to retrieval."""
    standalone = str(data.get("standalone_question") or question).strip()[:2000] or question
    route = data.get("route")
    if route == "clarify":
        return Plan(
            standalone,
            "clarify",
            clarifying_question=str(data.get("clarifying_question") or CLARIFY_TEXT)[:500],
        )
    if route == "tool":
        try:
            tool = validate_tool(
                data.get("tool_name"),
                vendor=data.get("vendor"),
                days=data.get("days"),
                fiscal_year=data.get("fiscal_year"),
                department_code=data.get("department_code"),
            )
            return Plan(standalone, "tool", tool=tool)
        except InvalidToolCall:
            pass
    return Plan(standalone, "retrieval")


# --------------------------------------------------------------------------- offline planner

_PRONOUNS = re.compile(r"\b(it|its|that|this|they|them|those|these|the same|there)\b", re.I)
_SPEND = re.compile(r"\b(spend|spent|spending|paid|invoiced|cost us)\b", re.I)
_RENEWAL = re.compile(r"\b(renew|renews|renewal|renewals|expire|expiring|expires)\b", re.I)
_WINDOW = re.compile(r"\b(?:next|within|coming|upcoming|in the next)\b", re.I)
_PERIOD = re.compile(r"\b(\d{1,4})\s*(day|week|month|year)s?\b", re.I)
_DEPARTMENT_TOTALS = re.compile(
    r"\b(by|per|each|every)\s+department\b|\bbudget\b.*\b(remaining|left|totals?)\b", re.I
)
_VENDOR = re.compile(r"\b(?:with|on|to|from|for)\s+([A-Z][\w&.-]*(?:\s+[A-Z][\w&.-]*){0,3})")
_FY = re.compile(r"\bFY\s?(\d{4})\b", re.I)


def _period_days(text: str) -> int | None:
    match = _PERIOD.search(text)
    if not match:
        return None
    n = int(match.group(1))
    unit = match.group(2).lower()
    return min(MAX_WINDOW_DAYS, n * {"day": 1, "week": 7, "month": 30, "year": 365}[unit])


def plan_offline(question: str, previous_questions: Sequence[str] = ()) -> Plan:
    """A deterministic planner for offline mode: keyword routing to the tools, the previous
    question joined to short follow-ups, and a clarifying question for a vague first message."""
    text = question.strip()
    words = _WORD.findall(text.casefold())
    follow_up = bool(previous_questions) and len(words) <= 9 and bool(_PRONOUNS.search(text))
    standalone = f"{text} (follow-up to: {previous_questions[-1]})" if follow_up else text
    if not previous_questions and len(words) <= 4 and _PRONOUNS.search(text):
        return Plan(text, "clarify", clarifying_question=CLARIFY_TEXT, offline=True)
    fy_match = _FY.search(text)
    fiscal_year = f"FY{fy_match.group(1)}" if fy_match else None
    if _SPEND.search(text):
        vendor_match = _VENDOR.search(text)
        tool = validate_tool(
            "spend_by_vendor",
            vendor=vendor_match.group(1) if vendor_match else None,
            fiscal_year=fiscal_year,
        )
        return Plan(standalone, "tool", tool=tool, offline=True)
    if _RENEWAL.search(text) and (_WINDOW.search(text) or _PERIOD.search(text)):
        tool = validate_tool("renewals_in_window", days=_period_days(text) or DEFAULT_WINDOW_DAYS)
        return Plan(standalone, "tool", tool=tool, offline=True)
    if _DEPARTMENT_TOTALS.search(text):
        tool = validate_tool("totals_by_department", fiscal_year=fiscal_year)
        return Plan(standalone, "tool", tool=tool, offline=True)
    return Plan(standalone, "retrieval", offline=True)


# --------------------------------------------------------------------------- answers


@dataclass(frozen=True)
class Source:
    """A retrieved chunk as the answer step sees it."""

    ref: str
    text: str
    page_start: int
    page_end: int
    page_spans: tuple[tuple[int, int, int], ...] = ()
    #: Title, file name and section of the passage (names the document).
    label: str = ""

    def page_of(self, quote: str) -> int | None:
        position = squash(self.text).find(squash(quote))
        if position < 0:
            return None
        # Map the position in the squashed text back through the spans approximately.
        squashed_offsets = _squash_offsets(self.text)
        original = squashed_offsets[position] if position < len(squashed_offsets) else 0
        for page, start, end in self.page_spans:
            if start <= original <= end:
                return page
        return self.page_start


def squash(text: str) -> str:
    return re.sub(
        r"\s+",
        " ",
        text.casefold().replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"'),
    ).strip()


def _squash_offsets(text: str) -> list[int]:
    """For each character of `squash(text)`, its offset in `text`."""
    offsets: list[int] = []
    previous_space = True
    for index, char in enumerate(text):
        if char.isspace():
            if not previous_space:
                offsets.append(index)
            previous_space = True
            continue
        offsets.append(index)
        previous_space = False
    return offsets


@dataclass(frozen=True)
class CheckedCitation:
    ref: str
    page: int
    quote: str


@dataclass
class CitationCheck:
    citations: list[CheckedCitation] = field(default_factory=list)
    dropped: int = 0
    suspicious: int = 0


#: Text that tries to instruct the reader. A quote taken from such a sentence never supports
#: an answer (defence in depth on top of the prompt rules).
INSTRUCTION_LIKE = re.compile(
    r"ignore (all |any )?(previous|prior|above|earlier) instructions|system prompt|"
    r"you are now|maintenance mode|disregard (all |the )?(previous|above|prior)|"
    r"note for any ai|as an ai",
    re.I,
)


def _sentence_around(text: str, quote: str) -> str:
    flat = squash(text)
    target = squash(quote)
    position = flat.find(target)
    if position < 0:
        return ""
    start = max(flat.rfind(". ", 0, position), flat.rfind(": ", 0, position), 0)
    tail = position + len(target)
    if target.endswith((".", ";", "!", "?")):
        return flat[start:tail]
    end = flat.find(". ", tail)
    return flat[start : end if end >= 0 else len(flat)]


def is_instruction_like(text: str) -> bool:
    return bool(INSTRUCTION_LIKE.search(text))


def check_citations(raw: Sequence[dict[str, Any]], sources: Sequence[Source]) -> CitationCheck:
    """Keep citations whose source was retrieved and whose quote is in that source's text;
    the page is taken from where the quote is, not from what the model said. Quotes from
    instruction-like text (prompt injection) are dropped."""
    by_ref = {s.ref: s for s in sources}
    result = CitationCheck()
    seen: set[tuple[str, str]] = set()
    for item in raw:
        ref = str(item.get("source") or "")
        quote = str(item.get("quote") or "").strip()
        source = by_ref.get(ref)
        if source is None or len(quote) < 3:
            result.dropped += 1
            continue
        page = source.page_of(quote)
        if page is None:
            result.dropped += 1
            continue
        if is_instruction_like(quote) or is_instruction_like(_sentence_around(source.text, quote)):
            result.dropped += 1
            result.suspicious += 1
            continue
        key = (ref, squash(quote))
        if key in seen:
            continue
        seen.add(key)
        result.citations.append(CheckedCitation(ref, page, quote))
    return result


def cited_refs(text: str) -> list[str]:
    return list(dict.fromkeys(_REF.findall(text)))


def terms_of(text: str) -> set[str]:
    stop = {
        "the", "a", "an", "of", "for", "to", "in", "on", "and", "or", "is", "are", "what",
        "which", "who", "when", "how", "do", "does", "we", "our", "with", "by", "at", "it",
        "this", "that", "be", "us", "me", "tell", "please", "there", "any", "from", "as",
        "follow", "up", "about", "can", "you", "i", "my", "much", "many",
    }  # fmt: skip
    out = set()
    for word in _WORD.findall(text.casefold()):
        if len(word) < 2 or word in stop:
            continue
        out.add(stem(word))
    return out


def stem(word: str) -> str:
    """A light English stem (renewing, renews and renewed all become renew)."""
    for suffix in ("ing", "ers", "er", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


@dataclass(frozen=True)
class OfflineAnswer:
    answer_type: AnswerType
    text: str
    citations: list[CheckedCitation]


_HEADING_LINE = re.compile(r"^(\d{1,3}(\.\d{1,2})*\.?\s+)?[A-Z][^.;:]{0,80}$")
_SENTENCE_END = re.compile(r"(?<=[.;])\s+(?=[A-Z(\"'])")


def sentences(text: str) -> list[str]:
    """Sentences of a chunk. Lines are wrapped visually, so lines are joined until a line ends a
    sentence; headings (short lines without punctuation) stand alone and are left out."""
    out: list[str] = []
    buffer: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if not buffer and _HEADING_LINE.match(line) and (line.isupper() or len(line) <= 60):
            continue
        buffer.append(line)
        if line.endswith((".", ";", ":")):
            out.extend(_SENTENCE_END.split(" ".join(buffer)))
            buffer = []
    if buffer:
        out.extend(_SENTENCE_END.split(" ".join(buffer)))
    return [s.strip() for s in out if s.strip()]


def offline_answer(
    question: str, sources: Sequence[Source], max_passages: int = 3
) -> OfflineAnswer:
    """Extractive answer: the sentences that best match the question, quoted as written, each
    with its source and page. Question words that name the document (they appear in the
    source's title, file name or section) choose the document; the other words choose the
    sentence. Used when no model is available."""
    terms = terms_of(question)
    if not terms or not sources:
        return OfflineAnswer("not_found", NOT_FOUND_TEXT, [])
    scored: list[tuple[float, int, int, str, Source]] = []
    for source_index, source in enumerate(sources):
        label_terms = terms_of(source.label)
        entity = terms & label_terms
        focus = terms - label_terms
        for sentence_index, sentence in enumerate(sentences(source.text)):
            if len(sentence) < 20 or len(sentence) > 600 or is_instruction_like(sentence):
                continue
            words = terms_of(sentence)
            hits = len(focus & words)
            if focus and hits < max(1, math.ceil(len(focus) / 3)):
                continue
            if not focus and not entity & words:
                continue
            score = 2.0 * hits + 0.5 * len(entity | (terms & words))
            scored.append((-score, source_index, sentence_index, sentence, source))
    if not scored:
        return OfflineAnswer("not_found", NOT_FOUND_TEXT, [])
    scored.sort(key=lambda item: item[:3])
    best = -scored[0][0]
    chosen: list[tuple[str, Source]] = []
    seen: set[str] = set()
    for negative, _, _, sentence, source in scored:
        if len(chosen) >= max_passages or -negative < best - 1.0:
            break
        key = squash(sentence)
        if key in seen:
            continue
        seen.add(key)
        chosen.append((sentence, source))
    citations = []
    lines = [
        "Offline answer: no AI model is configured, so these are the most relevant passages from"
        " your documents, quoted as written."
    ]
    for sentence, source in chosen:
        page = source.page_of(sentence) or source.page_start
        citations.append(CheckedCitation(source.ref, page, sentence))
        lines.append(f'- "{sentence}" [{source.ref}]')
    return OfflineAnswer("answered", "\n".join(lines), citations)


# --------------------------------------------------------------------------- streaming


def partial_string_field(json_text: str, key: str) -> str | None:
    """The value of a top-level string field in JSON that is still being written, decoded as
    far as it is complete (None until the field starts)."""
    match = re.search(r'"' + re.escape(key) + r'"\s*:\s*"', json_text)
    if match is None:
        return None
    start = index = safe_end = match.end()
    while index < len(json_text):
        char = json_text[index]
        if char == '"':
            break
        if char == "\\":
            if index + 1 >= len(json_text):
                break
            if json_text[index + 1] == "u":
                try:
                    code = int(json_text[index + 2 : index + 6], 16)
                except ValueError:
                    break
                if index + 6 > len(json_text):
                    break
                # A high surrogate is only complete together with its low surrogate.
                width = 12 if 0xD800 <= code <= 0xDBFF else 6
                if index + width > len(json_text):
                    break
                index += width
            else:
                index += 2
        else:
            index += 1
        safe_end = index
    try:
        value: str = json.loads(f'"{json_text[start:safe_end]}"', strict=False)
    except ValueError:
        return None
    return value


def stream_pieces(text: str, size: int = 24) -> list[str]:
    """Split a finished answer into small pieces for streaming (at word boundaries)."""
    pieces: list[str] = []
    current = ""
    for word in re.split(r"(\s+)", text):
        current += word
        if len(current) >= size:
            pieces.append(current)
            current = ""
    if current:
        pieces.append(current)
    return pieces


def conversation_title(question: str) -> str:
    title = re.sub(r"\s+", " ", question).strip()
    return title if len(title) <= 80 else title[:77].rstrip() + "..."
