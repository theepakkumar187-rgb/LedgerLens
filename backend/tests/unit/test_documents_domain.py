"""Documents domain: type sniffing, near-duplicate sketches, language check, sections."""

from __future__ import annotations

import io
import zipfile

import pytest

from ledgerlens.modules.documents.domain.intake import (
    NEAR_DUPLICATE_THRESHOLD,
    check_english,
    safe_filename,
    shingle_sketch,
    sketch_similarity,
    sniff,
)
from ledgerlens.modules.documents.domain.sections import detect_sections


def _zip(names: list[str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, "x")
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (b"%PDF-1.7\n...", "pdf"),
        (b"\x89PNG\r\n\x1a\n....", "png"),
        (b"\xff\xd8\xff\xe0....", "jpeg"),
        (b"II*\x00....", "tiff"),
        (_zip(["[Content_Types].xml", "word/document.xml"]), "docx"),
        (_zip(["[Content_Types].xml", "xl/workbook.xml"]), "xlsx"),
        (_zip(["readme.txt"]), "unknown"),
        (b"MZ\x90\x00 executable", "unknown"),
        (b"<html>not a pdf</html>", "unknown"),
    ],
)
def test_sniff_uses_magic_bytes(data: bytes, kind: str) -> None:
    assert sniff(data) == kind


def test_safe_filename_strips_paths_and_control_characters() -> None:
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename("C:\\docs\\contract\x00.pdf") == "contract.pdf"
    assert safe_filename(None) == "document"


TEXT = (
    "This Agreement is made between the Supplier and the Customer. The Supplier provides the"
    " cloud service to the Customer's sales teams, including hosting, support and upgrades."
    " Each party shall keep the other party's confidential information secret."
)


def test_near_duplicates_score_high_and_different_texts_low() -> None:
    a = shingle_sketch(TEXT)
    assert sketch_similarity(a, shingle_sketch(TEXT + " Signed.")) >= NEAR_DUPLICATE_THRESHOLD
    other = shingle_sketch(
        "Invoice number INV-1 for consulting days delivered in March to the client"
    )
    assert sketch_similarity(a, other) < 0.2
    assert shingle_sketch("too short") == []
    assert sketch_similarity([], a) == 0.0


def test_english_check() -> None:
    assert check_english(TEXT * 2).is_english is True
    german = (
        "Der Lizenzgeber gewährt dem Kunden eine nicht ausschließliche Lizenz zur Nutzung der"
        " Software auf bis zu sechzehn Prozessorkernen für interne Geschäftszwecke gemäß"
        " Anlage eins und zwei dieses Vertrages über die Laufzeit von fünf Jahren ab Beginn"
    )
    assert check_english(german * 2).is_english is False
    assert check_english("short").is_english is None


def test_detect_sections() -> None:
    pages = [
        (1, "CLOUD AGREEMENT\n1. Definitions\nwords\n2. Scope\nmore words"),
        (2, "Schedule 1 - Charges\nItem\n3. Amendment of Fees"),
        (3, "Signature Page\nIN WITNESS WHEREOF the parties have signed"),
    ]
    sections = detect_sections(pages)
    kinds = [(s.kind, s.page) for s in sections]
    assert ("definitions", 1) in kinds
    assert ("heading", 1) in kinds
    assert ("schedule", 2) in kinds
    assert ("amendment", 2) in kinds
    assert ("signature", 3) in kinds
