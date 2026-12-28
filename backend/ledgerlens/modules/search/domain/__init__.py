"""Search domain: section-based chunking, reciprocal rank fusion, query terms and snippets.

Chunking (version CHUNKER_VERSION):
- Lines are rebuilt from word boxes, so every chunk knows where it is on each page (the viewer
  highlights it). Page footers ("... Page 3") are dropped.
- Headings (numbered clauses, schedules, annexes, exhibits, amendment titles, signature pages)
  start sections. Consecutive small sections share a chunk up to about TARGET_TOKENS; a long
  section is split between lines, preferring the end of a sentence.
- Tables (two or more lines laid out in columns) are never split: each table is a chunk of its
  own, with the heading of its section.
- Every chunk gets a contextual line (document title, kind, vendor, section) that is indexed and
  embedded with it, so a passage like "the fee is EUR 48,000" is found for its contract.
"""

from __future__ import annotations

import itertools
import math
import re
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal

CHUNKER_VERSION = 1
TARGET_TOKENS = 800
CHARS_PER_TOKEN = 4
#: A gap between two words wider than this (PDF points) separates table columns.
COLUMN_GAP = 14.0
#: Words whose tops differ by less than this (points) are on the same line.
LINE_TOLERANCE = 3.0
RRF_K = 60

ChunkKind = Literal["text", "table"]
SectionKind = Literal["cover", "body", "definitions", "schedule", "amendment", "signature"]

_NUMBERED = re.compile(r"^(\d{1,3}(?:\.\d{1,2})*)\.?\s+([A-Z][A-Za-z ,&'/()-]{2,80})$")
_SCHEDULE = re.compile(r"^(schedule|annex|appendix|exhibit)\s+([0-9A-Z]{1,3})\b(.*)$", re.I)
_AMENDMENT = re.compile(r"^(amendment|variation|addendum|renewal)\b", re.I)
_SIGNATURE = re.compile(r"^signature page\b", re.I)
_DEFINITIONS = re.compile(r"\b(definitions|interpretation|defined terms)\b", re.I)
_FOOTER = re.compile(r"\bPage \d+( of \d+)?\s*$")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?%?")
_TERM = re.compile(r"[a-z0-9]+")
HIGHLIGHT_START = "[[["
HIGHLIGHT_END = "]]]"


# --------------------------------------------------------------------------- input


@dataclass(frozen=True)
class WordBox:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float


@dataclass(frozen=True)
class PageWords:
    number: int
    width: float
    height: float
    words: tuple[WordBox, ...]


@dataclass(frozen=True)
class Line:
    page: int
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    column_gaps: int
    has_number: bool

    @property
    def tabular(self) -> bool:
        return self.column_gaps >= 2 or (self.column_gaps >= 1 and self.has_number)


def lines_of(page: PageWords) -> list[Line]:
    words = sorted(page.words, key=lambda w: (round(w.top, 1), w.x0))
    rows: list[list[WordBox]] = []
    for word in words:
        if rows and abs(rows[-1][0].top - word.top) <= LINE_TOLERANCE:
            rows[-1].append(word)
        else:
            rows.append([word])
    lines = []
    for row in rows:
        row.sort(key=lambda w: w.x0)
        gaps = sum(1 for a, b in itertools.pairwise(row) if b.x0 - a.x1 > COLUMN_GAP)
        text = " ".join(w.text for w in row).strip()
        if not text:
            continue
        lines.append(
            Line(
                page=page.number,
                text=text,
                x0=min(w.x0 for w in row),
                top=min(w.top for w in row),
                x1=max(w.x1 for w in row),
                bottom=max(w.bottom for w in row),
                column_gaps=gaps,
                has_number=bool(_NUMBER.search(text)),
            )
        )
    if lines and _FOOTER.search(lines[-1].text):
        lines = lines[:-1]
    return lines


# --------------------------------------------------------------------------- sections


def heading_kind(text: str) -> SectionKind | None:
    if len(text) > 90:
        return None
    if _SCHEDULE.match(text):
        return "definitions" if _DEFINITIONS.search(text) else "schedule"
    numbered = _NUMBERED.match(text)
    if numbered:
        return "definitions" if _DEFINITIONS.search(numbered.group(2)) else "body"
    if text.isupper() and len(text) > 8 and _AMENDMENT.match(text):
        return "amendment"
    if _SIGNATURE.match(text):
        return "signature"
    return None


@dataclass
class _Block:
    kind: ChunkKind
    lines: list[Line]


@dataclass
class _Section:
    title: str | None
    kind: SectionKind
    blocks: list[_Block] = field(default_factory=list)

    @property
    def tokens(self) -> int:
        return sum(estimate_tokens(" ".join(x.text for x in b.lines)) for b in self.blocks)


def _sections(pages: Sequence[PageWords]) -> list[_Section]:
    sections: list[_Section] = [_Section(None, "cover")]
    pending: list[Line] = []  # candidate table lines

    def add_text(line: Line) -> None:
        blocks = sections[-1].blocks
        if blocks and blocks[-1].kind == "text":
            blocks[-1].lines.append(line)
        else:
            blocks.append(_Block("text", [line]))

    def flush_pending() -> None:
        if len(pending) >= 2:
            sections[-1].blocks.append(_Block("table", list(pending)))
        else:
            for line in pending:
                add_text(line)
        pending.clear()

    for page in pages:
        for line in lines_of(page):
            kind = heading_kind(line.text)
            if kind is not None:
                flush_pending()
                sections.append(_Section(line.text, kind, [_Block("text", [line])]))
                continue
            if line.tabular:
                # A short header line right before the first row belongs to the table.
                if not pending:
                    blocks = sections[-1].blocks
                    last = blocks[-1].lines[-1] if blocks and blocks[-1].kind == "text" else None
                    if (
                        last is not None
                        and len(blocks[-1].lines) > 1
                        and last.column_gaps >= 1
                        and not last.text.endswith(".")
                    ):
                        blocks[-1].lines.pop()
                        pending.append(last)
                pending.append(line)
                continue
            flush_pending()
            add_text(line)
    flush_pending()
    return [s for s in sections if s.blocks]


# --------------------------------------------------------------------------- chunks


@dataclass(frozen=True)
class Chunk:
    chunk_no: int
    kind: ChunkKind
    section_title: str | None
    section_kind: SectionKind
    lines: tuple[Line, ...]

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @property
    def page_start(self) -> int:
        return self.lines[0].page

    @property
    def page_end(self) -> int:
        return self.lines[-1].page

    @property
    def token_count(self) -> int:
        return estimate_tokens(self.text)

    def page_spans(self) -> list[dict[str, int]]:
        """Character ranges of `text` per page: [{"page", "start", "end"}]."""
        spans: list[dict[str, int]] = []
        offset = 0
        for index, line in enumerate(self.lines):
            start = offset
            offset += len(line.text) + (1 if index < len(self.lines) - 1 else 0)
            if spans and spans[-1]["page"] == line.page:
                spans[-1]["end"] = start + len(line.text)
            else:
                spans.append({"page": line.page, "start": start, "end": start + len(line.text)})
        return spans

    def boxes(self, sizes: dict[int, tuple[float, float]]) -> list[dict[str, Any]]:
        """One box per page around the chunk's lines (PDF points, top-left origin)."""
        out: list[dict[str, Any]] = []
        for page in sorted({line.page for line in self.lines}):
            on_page = [line for line in self.lines if line.page == page]
            width, height = sizes.get(page, (0.0, 0.0))
            out.append(
                {
                    "page": page,
                    "x0": round(min(x.x0 for x in on_page), 2),
                    "top": round(min(x.top for x in on_page), 2),
                    "x1": round(max(x.x1 for x in on_page), 2),
                    "bottom": round(max(x.bottom for x in on_page), 2),
                    "pageWidth": round(width, 2),
                    "pageHeight": round(height, 2),
                }
            )
        return out

    def text_with_page_markers(self) -> str:
        """The text with "[page N]" before each page's lines (for prompts and citations)."""
        parts: list[str] = []
        current = None
        for line in self.lines:
            if line.page != current:
                current = line.page
                parts.append(f"[page {line.page}]")
            parts.append(line.text)
        return "\n".join(parts)


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def _split_text(lines: list[Line], budget: int) -> list[list[Line]]:
    """Split text lines into pieces of about `budget` tokens, preferring sentence ends."""
    pieces: list[list[Line]] = []
    current: list[Line] = []
    tokens = 0
    for line in lines:
        cost = estimate_tokens(line.text) + 1
        if current and tokens + cost > budget:
            cut = len(current)
            for index in range(len(current) - 1, max(0, len(current) // 2) - 1, -1):
                if current[index].text.rstrip().endswith((".", ";", ":")):
                    cut = index + 1
                    break
            pieces.append(current[:cut])
            current = current[cut:]
            tokens = sum(estimate_tokens(x.text) + 1 for x in current)
        current.append(line)
        tokens += cost
    if current:
        pieces.append(current)
    return pieces


def chunk_pages(pages: Sequence[PageWords], target_tokens: int = TARGET_TOKENS) -> list[Chunk]:
    chunks: list[Chunk] = []
    group: list[_Section] = []

    def emit(
        kind: ChunkKind, title: str | None, section_kind: SectionKind, lines: list[Line]
    ) -> None:
        if lines:
            chunks.append(Chunk(len(chunks), kind, title, section_kind, tuple(lines)))

    def flush_group() -> None:
        if not group:
            return
        title = "; ".join(s.title for s in group if s.title) or None
        lines = [line for s in group for b in s.blocks for line in b.lines]
        emit("text", title, group[0].kind, lines)
        group.clear()

    for section in _sections(pages):
        has_table = any(b.kind == "table" for b in section.blocks)
        group_tokens = sum(s.tokens for s in group)
        if not has_table and group_tokens + section.tokens <= target_tokens:
            group.append(section)
            continue
        flush_group()
        if not has_table and section.tokens <= target_tokens:
            group.append(section)
            continue
        text_lines: list[Line] = []
        for block in section.blocks:
            if block.kind == "table":
                lead: list[Line] = []
                if text_lines and estimate_tokens(" ".join(x.text for x in text_lines)) < 60:
                    # A heading or a short intro stays with its table.
                    lead, text_lines = text_lines, []
                for piece in _split_text(text_lines, target_tokens):
                    emit("text", section.title, section.kind, piece)
                text_lines = []
                emit("table", section.title, section.kind, lead + block.lines)
            else:
                text_lines.extend(block.lines)
        if text_lines:
            rest = _Section(section.title, section.kind, [_Block("text", text_lines)])
            if rest.tokens <= target_tokens:
                # Text after the last table can share a chunk with the next small sections.
                group.append(rest)
            else:
                for piece in _split_text(text_lines, target_tokens):
                    emit("text", section.title, section.kind, piece)
    flush_group()
    return chunks


def context_line(
    *,
    title: str | None,
    filename: str,
    document_type: str,
    vendor_name: str | None,
    section_title: str | None,
    page_start: int,
    page_end: int,
) -> str:
    kind = {"contract": "Contract", "invoice": "Invoice"}.get(document_type, "Document")
    pages = f"page {page_start}" if page_start == page_end else f"pages {page_start}-{page_end}"
    parts = [f"{kind}: {title or filename}"]
    if vendor_name:
        parts.append(f"vendor {vendor_name}")
    if section_title:
        parts.append(f"section {section_title}")
    parts.append(pages)
    return " | ".join(parts)


# --------------------------------------------------------------------------- ranking


def reciprocal_rank_fusion[K: Hashable](
    rankings: Sequence[Sequence[K]], k: int = RRF_K
) -> list[tuple[K, float]]:
    """Fuse ranked lists: score(d) = sum over lists of 1 / (k + rank). Ties go to the item with
    the better best rank, then to the one seen first, so the order is deterministic."""
    scores: dict[K, float] = {}
    best: dict[K, int] = {}
    seen: dict[K, int] = {}
    for ranking in rankings:
        for rank, key in enumerate(dict.fromkeys(ranking), start=1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
            best[key] = min(best.get(key, rank), rank)
            seen.setdefault(key, len(seen))
    return sorted(scores.items(), key=lambda kv: (-kv[1], best[kv[0]], seen[kv[0]]))


STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "please",
        "show",
        "tell",
        "that",
        "the",
        "their",
        "there",
        "these",
        "this",
        "to",
        "us",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
    ]
)


def query_terms(text: str, limit: int = 32) -> list[str]:
    """Lower-case word terms of a question (letters and digits only), without stop words."""
    terms = [t for t in _TERM.findall(text.casefold()) if len(t) > 1 and t not in STOPWORDS]
    return list(dict.fromkeys(terms))[:limit]


def or_tsquery(text: str) -> str | None:
    """A to_tsquery expression matching any term. Terms are [a-z0-9]+ only, so the expression
    cannot carry tsquery operators from user input."""
    terms = query_terms(text)
    return " | ".join(terms) if terms else None


def parse_snippet(headline: str) -> list[dict[str, Any]]:
    """Split a ts_headline result (matches between HIGHLIGHT_START/END) into text segments."""
    segments: list[dict[str, Any]] = []
    rest = headline
    while rest:
        start = rest.find(HIGHLIGHT_START)
        if start == -1:
            segments.append({"text": rest, "match": False})
            break
        end = rest.find(HIGHLIGHT_END, start)
        if end == -1:
            segments.append({"text": rest.replace(HIGHLIGHT_START, ""), "match": False})
            break
        if start:
            segments.append({"text": rest[:start], "match": False})
        segments.append({"text": rest[start + len(HIGHLIGHT_START) : end], "match": True})
        rest = rest[end + len(HIGHLIGHT_END) :]
    return [s for s in segments if s["text"]]


# --------------------------------------------------------------------------- filters

DOCUMENT_TYPES = ("contract", "invoice", "purchase_order", "other")
SECTION_KINDS = ("cover", "body", "definitions", "schedule", "amendment", "signature")


@dataclass(frozen=True)
class SearchFilters:
    """The search page's filters (all optional, combined with AND)."""

    department_id: Any = None
    document_type: str | None = None
    contract_type: str | None = None
    vendor: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    uploaded_from: datetime | None = None
    uploaded_to: datetime | None = None
    section_kind: str | None = None
    chunk_kind: str | None = None

    def active(self) -> int:
        return sum(1 for value in vars(self).values() if value not in (None, ""))
