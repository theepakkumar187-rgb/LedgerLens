import io

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from ledgerlens.ai.extraction import (
    BBox,
    ExtractionError,
    NullOcr,
    PageText,
    Word,
    extract_pdf,
    find_quote,
    normalise,
    render_page_png,
    verify_quote,
)
from ledgerlens.ai.extraction.ocr import OcrResult, parse_tsv


def _pdf(pages: list[list[str]]) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    for lines in pages:
        y = 780
        for line in lines:
            pdf.drawString(72, y, line)
            y -= 18
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _page(words: list[str]) -> PageText:
    items = []
    x = 0.0
    for i, text in enumerate(words):
        line = i // 4
        items.append(Word(text, BBox(x, line * 20.0, x + 40, line * 20.0 + 10)))
        x = 0.0 if (i + 1) % 4 == 0 else x + 50
    return PageText(1, 600, 800, " ".join(words), tuple(items), True)


def test_normalise_folds_typography_case_and_whitespace() -> None:
    expected = 'the "term" shall - renew'
    assert normalise("  The \u201cTerm\u201d\u00a0shall \u2013 RENEW\n") == expected


def test_verify_quote_finds_bbox_across_lines() -> None:
    page = _page(["This", "Agreement", "renews", "automatically", "for", "one", "year", "unless"])
    match = verify_quote(page, "renews  AUTOMATICALLY for one")
    assert match is not None
    assert (match.word_start, match.word_end) == (2, 6)
    assert match.method == "exact"
    assert match.bbox == BBox(0, 0, 190, 30)
    assert len(match.line_boxes) == 2
    assert verify_quote(page, "renews manually") is None
    assert verify_quote(page, "ab") is None


def test_verify_quote_handles_hyphenation_and_curly_quotes() -> None:
    page = _page(["the", "\u201cServices\u201d", "are", "re-", "newed", "yearly"])
    match = verify_quote(page, 'the "services" are renewed')
    assert match is not None
    assert match.method == "dehyphenated"


def test_extract_pdf_words_with_coordinates_and_verify_quotes() -> None:
    data = _pdf(
        [
            ["MASTER SERVICES AGREEMENT", "Effective Date: 1 March 2026"],
            ["Term. This Agreement renews automatically", "for successive periods of 12 months."],
        ]
    )
    doc = extract_pdf(data, ocr=NullOcr())
    assert doc.page_count == 2
    page2 = doc.page(2)
    assert page2.has_text_layer
    assert page2.width == pytest.approx(A4[0])
    assert any(w.text == "automatically" for w in page2.words)
    match = find_quote(doc, "renews automatically for successive periods", page_hint=1)
    assert match is not None
    assert match.page_number == 2
    assert 60 < match.bbox.x0 < 80
    assert match.bbox.top < match.bbox.bottom
    assert find_quote(doc, "terminates immediately") is None


def test_image_only_page_is_flagged_when_ocr_unavailable() -> None:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.rect(100, 100, 200, 200, fill=1)
    pdf.showPage()
    pdf.save()
    doc = extract_pdf(buffer.getvalue(), ocr=NullOcr())
    page = doc.page(1)
    assert not page.has_text_layer
    assert page.ocr_status == "unavailable"
    assert page.needs_review
    assert doc.warnings


class _StubOcr:
    name = "stub"
    available = True

    def recognise(self, png: bytes, *, scale: float) -> OcrResult:
        assert png.startswith(b"\x89PNG")
        header = (
            "level page_num block_num par_num line_num word_num left top width height conf text"
        )

        def row(n: int, left: int, conf: int, word: str) -> str:
            box = [int(left * scale), int(50 * scale), int(40 * scale), int(10 * scale)]
            return "\t".join(["5", "1", "1", "1", "1", str(n), *map(str, box), str(conf), word])

        tsv = "\n".join(
            [header.replace(" ", "\t"), row(1, 100, 91, "Scanned"), row(2, 150, 89, "invoice")]
        )
        return parse_tsv(tsv + "\n", scale)


def test_ocr_fallback_is_used_for_pages_without_text() -> None:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.rect(100, 100, 50, 50, fill=1)
    pdf.showPage()
    pdf.save()
    doc = extract_pdf(buffer.getvalue(), ocr=_StubOcr())
    page = doc.page(1)
    assert page.ocr_status == "applied"
    assert page.ocr_confidence == pytest.approx(0.90)
    match = verify_quote(page, "scanned invoice")
    assert match is not None
    assert match.bbox.x0 == pytest.approx(100, abs=1)


def test_render_and_errors() -> None:
    data = _pdf([["Hello"]])
    assert render_page_png(data, 1, scale=1.0).startswith(b"\x89PNG")
    with pytest.raises(ExtractionError):
        render_page_png(data, 2)
    with pytest.raises(ExtractionError) as info:
        extract_pdf(b"not a pdf", ocr=NullOcr())
    assert info.value.code == "extraction.unreadable"
    with pytest.raises(ExtractionError) as limit:
        extract_pdf(_pdf([["a"], ["b"]]), ocr=NullOcr(), max_pages=1)
    assert limit.value.code == "extraction.too_many_pages"
