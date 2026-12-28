"""Section detection on page text: numbered headings, definitions, schedules, amendment and
renewal sections and signature pages. Used for navigation in the viewer and by later
long-document chunking."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

SectionKind = Literal["heading", "definitions", "schedule", "amendment", "signature"]

_NUMBERED = re.compile(r"^(\d{1,2}(?:\.\d{1,2})*)\.?\s+([A-Z][A-Za-z ,&'/-]{2,80})$")
_SCHEDULE = re.compile(r"^(schedule|annex|appendix|exhibit)\s+([0-9A-Z]{1,3})\b(.*)$", re.I)
_SIGNATURE = re.compile(
    r"in witness whereof|signature page|signed for and on behalf|signed by", re.I
)
_AMENDMENT = re.compile(r"^(amendment|renewal|variation)\b", re.I)


@dataclass(frozen=True)
class Section:
    kind: SectionKind
    title: str
    page: int

    def to_json(self) -> dict[str, object]:
        return {"kind": self.kind, "title": self.title, "page": self.page}


def detect_sections(pages: Sequence[tuple[int, str]]) -> list[Section]:
    sections: list[Section] = []
    signature_pages: set[int] = set()
    for page_number, text in pages:
        for raw in text.splitlines():
            line = raw.strip()
            if not line or len(line) > 90:
                continue
            numbered = _NUMBERED.match(line)
            schedule = _SCHEDULE.match(line)
            if schedule:
                sections.append(Section("schedule", line, page_number))
            elif numbered:
                title = numbered.group(2).strip()
                kind: SectionKind = "heading"
                if title.lower().startswith("definition"):
                    kind = "definitions"
                elif _AMENDMENT.match(title) or title.lower() in ("changes", "continuation"):
                    kind = "amendment"
                sections.append(Section(kind, f"{numbered.group(1)}. {title}", page_number))
            elif line.isupper() and len(line) > 8 and _AMENDMENT.match(line):
                sections.append(Section("amendment", line.title(), page_number))
        if _SIGNATURE.search(text) and page_number not in signature_pages:
            signature_pages.add(page_number)
            sections.append(Section("signature", "Signature page", page_number))
    return sections
