"""Quote verification: does an exact quote exist on a page, and where?

Matching ignores case, whitespace and typographic variants (curly quotes, dashes, ligatures,
non-breaking spaces). Text is compared with all whitespace removed, so words split or joined
differently by the PDF still match. A second pass also ignores hyphens, which covers words
hyphenated across line breaks. The result carries the union bounding box and one box per line.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from ledgerlens.ai.extraction.models import BBox, ExtractedDocument, PageText

_TRANSLATE = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u2032": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2033": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u00a0": " ",
        "\u00ad": "",
        "\u200b": "",
    }
)
_WS = re.compile(r"\s+")
MIN_QUOTE_CHARS = 3


def normalise(text: str) -> str:
    """NFKC, typographic folding, casefold, single spaces."""
    folded = unicodedata.normalize("NFKC", text).translate(_TRANSLATE).casefold()
    return _WS.sub(" ", folded).strip()


def _compact(text: str, *, drop_hyphens: bool) -> str:
    value = normalise(text).replace(" ", "")
    return value.replace("-", "") if drop_hyphens else value


@dataclass(frozen=True)
class QuoteMatch:
    page_number: int
    bbox: BBox
    line_boxes: tuple[BBox, ...]
    word_start: int
    word_end: int  # exclusive
    method: Literal["exact", "dehyphenated"]


def verify_quote(page: PageText, quote: str) -> QuoteMatch | None:
    """Return where `quote` appears on `page`, or None if it does not."""
    if len(normalise(quote)) < MIN_QUOTE_CHARS or not page.words:
        return None
    for drop_hyphens, method in ((False, "exact"), (True, "dehyphenated")):
        target = _compact(quote, drop_hyphens=drop_hyphens)
        if not target:
            continue
        chars: list[str] = []
        owners: list[int] = []
        for index, word in enumerate(page.words):
            piece = _compact(word.text, drop_hyphens=drop_hyphens)
            chars.append(piece)
            owners.extend([index] * len(piece))
        haystack = "".join(chars)
        position = haystack.find(target)
        if position < 0:
            continue
        first = owners[position]
        last = owners[position + len(target) - 1]
        words = page.words[first : last + 1]
        bbox = words[0].bbox
        for word in words[1:]:
            bbox = bbox.union(word.bbox)
        return QuoteMatch(
            page_number=page.page_number,
            bbox=bbox,
            line_boxes=_line_boxes([w.bbox for w in words]),
            word_start=first,
            word_end=last + 1,
            method=method,  # type: ignore[arg-type]
        )
    return None


def find_quote(
    document: ExtractedDocument, quote: str, *, page_hint: int | None = None
) -> QuoteMatch | None:
    """Look on the hinted page first, then on every other page."""
    order = list(range(1, document.page_count + 1))
    if page_hint is not None and 1 <= page_hint <= document.page_count:
        order.remove(page_hint)
        order.insert(0, page_hint)
    for number in order:
        match = verify_quote(document.page(number), quote)
        if match is not None:
            return match
    return None


def _line_boxes(boxes: list[BBox]) -> tuple[BBox, ...]:
    lines: list[BBox] = []
    for box in boxes:
        if lines:
            current = lines[-1]
            height = max(current.bottom - current.top, box.bottom - box.top, 1.0)
            if abs(box.top - current.top) < height * 0.5:
                lines[-1] = current.union(box)
                continue
        lines.append(box)
    return tuple(lines)
