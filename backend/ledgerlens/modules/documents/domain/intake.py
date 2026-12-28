"""Pure checks on incoming files: type sniffing by magic bytes, near-duplicate sketches and a
language check. No I/O."""

from __future__ import annotations

import hashlib
import re
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from io import BytesIO
from typing import Literal

FileKind = Literal["pdf", "png", "jpeg", "tiff", "docx", "xlsx", "unknown"]

MIME_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpeg": "image/jpeg",
    "tiff": "image/tiff",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
IMAGE_KINDS = frozenset({"png", "jpeg", "tiff"})
OFFICE_KINDS = frozenset({"docx", "xlsx"})


def sniff(data: bytes) -> FileKind:
    """Detect the real file type from its first bytes (the client's content type is ignored)."""
    head = data[:16]
    if head.startswith(b"%PDF-") or data[:1024].lstrip().startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(BytesIO(data)) as archive:
                names = set(archive.namelist())
        except zipfile.BadZipFile:
            return "unknown"
        if "[Content_Types].xml" in names:
            if any(n.startswith("word/") for n in names):
                return "docx"
            if any(n.startswith("xl/") for n in names):
                return "xlsx"
    return "unknown"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_filename(name: str | None) -> str:
    """Display name only (never used as a path): last path segment, no control characters."""
    base = (name or "document").replace("\\", "/").split("/")[-1]
    base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip() or "document"
    return base[:200]


# --------------------------------------------------------------------------- near duplicates

SHINGLE_WORDS = 5
SKETCH_SIZE = 128
NEAR_DUPLICATE_THRESHOLD = 0.85
_WORD = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def shingle_sketch(text: str) -> list[int]:
    """Bottom-k sketch of 5-word shingles (signed 64-bit hashes, ascending)."""
    tokens = _tokens(text)
    if len(tokens) < SHINGLE_WORDS:
        return []
    hashes = set()
    for i in range(len(tokens) - SHINGLE_WORDS + 1):
        shingle = " ".join(tokens[i : i + SHINGLE_WORDS]).encode()
        digest = hashlib.blake2b(shingle, digest_size=8).digest()
        hashes.add(int.from_bytes(digest, "big", signed=True))
    return sorted(hashes)[:SKETCH_SIZE]


def sketch_similarity(a: Iterable[int], b: Iterable[int]) -> float:
    """Estimated Jaccard similarity of two bottom-k sketches."""
    set_a, set_b = set(a), set(b)
    if not set_a or not set_b:
        return 0.0
    union_bottom = sorted(set_a | set_b)[:SKETCH_SIZE]
    shared = sum(1 for h in union_bottom if h in set_a and h in set_b)
    return shared / len(union_bottom)


# --------------------------------------------------------------------------- language

_ENGLISH_STOPWORDS = frozenset(
    [
        "the",
        "of",
        "and",
        "to",
        "in",
        "a",
        "is",
        "that",
        "for",
        "it",
        "as",
        "with",
        "be",
        "by",
        "on",
        "not",
        "this",
        "are",
        "or",
        "at",
        "from",
        "which",
        "an",
        "shall",
        "any",
        "all",
        "such",
        "will",
        "may",
        "its",
        "has",
        "have",
        "each",
        "other",
        "under",
        "these",
        "than",
        "their",
    ]
)
MIN_TOKENS_FOR_LANGUAGE = 40


@dataclass(frozen=True)
class LanguageCheck:
    is_english: bool | None  # None when there is too little text to tell
    stopword_ratio: float


def check_english(text: str) -> LanguageCheck:
    tokens = _tokens(text)
    if len(tokens) < MIN_TOKENS_FOR_LANGUAGE:
        return LanguageCheck(None, 0.0)
    ratio = sum(1 for t in tokens if t in _ENGLISH_STOPWORDS) / len(tokens)
    return LanguageCheck(ratio >= 0.12, round(ratio, 4))
