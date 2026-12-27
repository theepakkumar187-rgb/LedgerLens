"""OCR fallback for pages without a text layer.

TesseractOcr runs the `tesseract` CLI when it is installed. Without it, NullOcr leaves the page
empty and flagged (`ocr_status = "unavailable"`), so the document goes to review instead of
silently producing no fields. Textract is an AWS-phase implementation of the same protocol.
"""

from __future__ import annotations

import csv
import io
import shutil
import subprocess
from dataclasses import dataclass
from typing import Protocol

from ledgerlens.ai.extraction.models import BBox, Word


@dataclass(frozen=True)
class OcrResult:
    words: tuple[Word, ...]
    confidence: float | None


class OcrEngine(Protocol):
    name: str

    @property
    def available(self) -> bool: ...

    def recognise(self, png: bytes, *, scale: float) -> OcrResult:
        """OCR a page image rendered at `scale` (pixels per PDF point)."""
        ...


class NullOcr:
    name = "none"

    @property
    def available(self) -> bool:
        return False

    def recognise(self, png: bytes, *, scale: float) -> OcrResult:
        return OcrResult((), None)


class TesseractOcr:
    name = "tesseract"

    def __init__(
        self, binary: str | None = None, *, lang: str = "eng", timeout: float = 120
    ) -> None:
        self.binary = binary or shutil.which("tesseract")
        self.lang = lang
        self.timeout = timeout

    @property
    def available(self) -> bool:
        return self.binary is not None

    def recognise(self, png: bytes, *, scale: float) -> OcrResult:
        if self.binary is None:
            return OcrResult((), None)
        proc = subprocess.run(  # noqa: S603 - argv list, binary from PATH lookup
            [self.binary, "stdin", "stdout", "-l", self.lang, "--psm", "3", "tsv"],
            input=png,
            capture_output=True,
            timeout=self.timeout,
            check=True,
        )
        return parse_tsv(proc.stdout.decode("utf-8", errors="replace"), scale)


def parse_tsv(tsv: str, scale: float) -> OcrResult:
    words: list[Word] = []
    confidences: list[float] = []
    reader = csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE)
    for row in reader:
        if row.get("level") != "5":
            continue
        text = (row.get("text") or "").strip()
        if not text:
            continue
        left, top = float(row["left"]), float(row["top"])
        width, height = float(row["width"]), float(row["height"])
        words.append(
            Word(
                text,
                BBox(left / scale, top / scale, (left + width) / scale, (top + height) / scale),
            )
        )
        conf = float(row.get("conf") or -1)
        if conf >= 0:
            confidences.append(conf / 100.0)
    confidence = sum(confidences) / len(confidences) if confidences else None
    return OcrResult(tuple(words), confidence)


def default_ocr() -> OcrEngine:
    engine = TesseractOcr()
    return engine if engine.available else NullOcr()
