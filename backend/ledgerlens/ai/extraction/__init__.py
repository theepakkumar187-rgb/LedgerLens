"""Local text extraction with coordinates, OCR fallback and quote verification."""

from ledgerlens.ai.extraction.models import BBox, ExtractedDocument, PageText, Word
from ledgerlens.ai.extraction.ocr import NullOcr, OcrEngine, TesseractOcr, default_ocr
from ledgerlens.ai.extraction.pdf import ExtractionError, extract_pdf, render_page_png
from ledgerlens.ai.extraction.quotes import QuoteMatch, find_quote, normalise, verify_quote

__all__ = [
    "BBox",
    "ExtractedDocument",
    "ExtractionError",
    "NullOcr",
    "OcrEngine",
    "PageText",
    "QuoteMatch",
    "TesseractOcr",
    "Word",
    "default_ocr",
    "extract_pdf",
    "find_quote",
    "normalise",
    "render_page_png",
    "verify_quote",
]
