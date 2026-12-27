"""Local PDF text extraction: pdfplumber words with bounding boxes, pypdfium2 page rendering, and
OCR fallback for pages without a text layer."""

from __future__ import annotations

import io

import pdfplumber
import pypdfium2 as pdfium
from pdfminer.pdfdocument import PDFPasswordIncorrect

from ledgerlens.ai.extraction.models import BBox, ExtractedDocument, PageText, Word
from ledgerlens.ai.extraction.ocr import OcrEngine, default_ocr

OCR_SCALE = 300 / 72  # 300 dpi
MIN_TEXT_CHARS = 3


class ExtractionError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def render_page_png(pdf_bytes: bytes, page_number: int, *, scale: float = 2.0) -> bytes:
    """Render a 1-based page to PNG."""
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        if not 1 <= page_number <= len(pdf):
            raise ExtractionError("extraction.page_out_of_range", f"page {page_number} not found")
        page = pdf[page_number - 1]
        bitmap = page.render(scale=scale)
        image = bitmap.to_pil()
        out = io.BytesIO()
        image.save(out, format="PNG")
        page.close()
        return out.getvalue()
    finally:
        pdf.close()


def extract_pdf(
    pdf_bytes: bytes, *, ocr: OcrEngine | None = None, max_pages: int | None = None
) -> ExtractedDocument:
    engine = ocr if ocr is not None else default_ocr()
    pages: list[PageText] = []
    warnings: list[str] = []
    try:
        pdf = pdfplumber.open(io.BytesIO(pdf_bytes))
    except PDFPasswordIncorrect as exc:
        raise ExtractionError("extraction.encrypted", "the PDF is password protected") from exc
    except Exception as exc:
        raise ExtractionError("extraction.unreadable", "the file is not a readable PDF") from exc
    with pdf:
        total = len(pdf.pages)
        if max_pages is not None and total > max_pages:
            raise ExtractionError(
                "extraction.too_many_pages", f"{total} pages exceeds the limit of {max_pages}"
            )
        for index, page in enumerate(pdf.pages, start=1):
            raw_words = page.extract_words(keep_blank_chars=False, use_text_flow=True)
            words = tuple(
                Word(
                    str(w["text"]),
                    BBox(float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"])),
                )
                for w in raw_words
                if str(w["text"]).strip()
            )
            text = page.extract_text() or ""
            has_text = len(text.strip()) >= MIN_TEXT_CHARS
            width, height = float(page.width), float(page.height)
            if has_text:
                pages.append(PageText(index, width, height, text, words, True))
                continue
            if not engine.available:
                warnings.append(f"page {index}: no text layer and OCR is unavailable")
                pages.append(PageText(index, width, height, "", (), False, "unavailable"))
                continue
            try:
                png = render_page_png(pdf_bytes, index, scale=OCR_SCALE)
                result = engine.recognise(png, scale=OCR_SCALE)
            except Exception:
                warnings.append(f"page {index}: OCR failed")
                pages.append(PageText(index, width, height, "", (), False, "failed"))
                continue
            ocr_text = " ".join(w.text for w in result.words)
            pages.append(
                PageText(
                    index,
                    width,
                    height,
                    ocr_text,
                    result.words,
                    False,
                    "applied",
                    result.confidence,
                )
            )
    return ExtractedDocument(tuple(pages), tuple(warnings))
