"""Extracted text with coordinates. Coordinates are PDF points, origin top-left (pdfplumber)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

OcrStatus = Literal["not_needed", "applied", "unavailable", "failed"]


@dataclass(frozen=True)
class BBox:
    x0: float
    top: float
    x1: float
    bottom: float

    def union(self, other: BBox) -> BBox:
        return BBox(
            min(self.x0, other.x0),
            min(self.top, other.top),
            max(self.x1, other.x1),
            max(self.bottom, other.bottom),
        )

    def to_json(self) -> dict[str, float]:
        return {
            "x0": round(self.x0, 2),
            "top": round(self.top, 2),
            "x1": round(self.x1, 2),
            "bottom": round(self.bottom, 2),
        }


@dataclass(frozen=True)
class Word:
    text: str
    bbox: BBox

    def to_json(self) -> dict[str, Any]:
        return {"text": self.text, **self.bbox.to_json()}


@dataclass(frozen=True)
class PageText:
    page_number: int  # 1-based
    width: float
    height: float
    text: str
    words: tuple[Word, ...]
    has_text_layer: bool
    ocr_status: OcrStatus = "not_needed"
    ocr_confidence: float | None = None

    @property
    def needs_review(self) -> bool:
        return not self.words


@dataclass(frozen=True)
class ExtractedDocument:
    pages: tuple[PageText, ...]
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def page(self, number: int) -> PageText:
        return self.pages[number - 1]
