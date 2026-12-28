"""Vendor names: normalisation, fuzzy matching and vendor master rows. Pure functions."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz

#: Legal-form words dropped before comparing names ("Brightwave Software Ltd" and
#: "BrightWave Software Limited" are the same vendor).
LEGAL_FORMS = frozenset(
    {
        "ltd",
        "limited",
        "inc",
        "incorporated",
        "llc",
        "llp",
        "lp",
        "plc",
        "gmbh",
        "ag",
        "sa",
        "sas",
        "sarl",
        "bv",
        "nv",
        "corp",
        "corporation",
        "co",
        "company",
        "pty",
        "srl",
        "spa",
        "oy",
        "ab",
        "as",
    }
)
#: Scores (0 to 100) at or above this propose an alias of the best vendor; below it the name is
#: proposed as a new vendor. A person decides either way.
PROPOSE_THRESHOLD = 85.0
_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


def normalize_name(name: str | None) -> str:
    """Casefolded name without punctuation, accents or legal-form words."""
    if not name:
        return ""
    text = unicodedata.normalize("NFKD", name)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = text.replace("&", " and ")
    words = [w for w in _NON_WORD.sub(" ", text).split() if w]
    kept = [w for w in words if w not in LEGAL_FORMS]
    return " ".join(kept or words)


def similarity(a: str, b: str) -> float:
    """Similarity of two normalised names, 0 to 100."""
    if not a or not b:
        return 0.0
    if a == b:
        return 100.0
    return round(float(fuzz.WRatio(a, b)), 2)


@dataclass(frozen=True)
class NameCandidate:
    vendor_id: Any
    normalized: str


@dataclass(frozen=True)
class Match:
    vendor_id: Any
    score: float


def best_match(normalized: str, candidates: Iterable[NameCandidate]) -> Match | None:
    best: Match | None = None
    for candidate in candidates:
        score = similarity(normalized, candidate.normalized)
        if best is None or score > best.score:
            best = Match(candidate.vendor_id, score)
    return best


# --------------------------------------------------------------------------- vendor master rows

_HEADERS = {
    "name": ("vendor", "vendor name", "name", "supplier", "supplier name", "legal name"),
    "aliases": ("aliases", "alias", "also known as", "trading names", "other names"),
    "country": ("country", "country code"),
    "tax_id": ("tax id", "vat", "vat number", "tax number", "vat id"),
}


@dataclass(frozen=True)
class VendorRow:
    row: int
    name: str
    aliases: tuple[str, ...] = ()
    country: str | None = None
    tax_id: str | None = None


@dataclass
class ParsedVendors:
    rows: list[VendorRow] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)


def map_headers(headers: Sequence[str | None]) -> dict[str, int]:
    """Column index per known field, matched case-insensitively."""
    found: dict[str, int] = {}
    for index, header in enumerate(headers):
        label = re.sub(r"\s+", " ", str(header or "")).strip().casefold()
        for key, names in _HEADERS.items():
            if key not in found and label in names:
                found[key] = index
    return found


def parse_vendor_rows(table: Sequence[Sequence[Any]]) -> ParsedVendors:
    """Rows of a vendor master sheet (first non-empty row is the header)."""
    parsed = ParsedVendors()
    body = list(table)
    header_index = next(
        (i for i, r in enumerate(body) if any(str(c or "").strip() for c in r)), None
    )
    if header_index is None:
        parsed.errors.append({"row": 0, "detail": "The file is empty."})
        return parsed
    columns = map_headers([str(c) if c is not None else None for c in body[header_index]])
    if "name" not in columns:
        parsed.errors.append({"row": header_index + 1, "detail": "No vendor name column found."})
        return parsed
    seen: set[str] = set()

    def cell(row: Sequence[Any], key: str) -> str | None:
        index = columns.get(key)
        if index is None or index >= len(row) or row[index] is None:
            return None
        value = str(row[index]).strip()
        return value or None

    for offset, row in enumerate(body[header_index + 1 :], start=header_index + 2):
        name = cell(row, "name")
        if not name:
            if any(str(c or "").strip() for c in row):
                parsed.errors.append({"row": offset, "detail": "Vendor name is empty."})
            continue
        if len(name) > 300:
            parsed.errors.append({"row": offset, "detail": "Vendor name is too long."})
            continue
        key = normalize_name(name)
        if key in seen:
            parsed.errors.append({"row": offset, "detail": f"Duplicate vendor {name}."})
            continue
        seen.add(key)
        aliases = tuple(
            a.strip() for a in re.split(r"[;|]", cell(row, "aliases") or "") if a.strip()
        )
        country = cell(row, "country")
        parsed.rows.append(
            VendorRow(
                row=offset,
                name=name,
                aliases=aliases,
                country=country.upper()[:2] if country else None,
                tax_id=cell(row, "tax_id"),
            )
        )
    return parsed
