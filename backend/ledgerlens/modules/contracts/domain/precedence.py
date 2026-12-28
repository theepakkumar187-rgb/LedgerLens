"""Effective values across a contract family (original agreement, amendments, renewals).

Versions are ordered by version number (effective date order). A later document changes only
what it states, so for each term the latest version with a value wins. Identity terms (title,
reference, type, customer and start date) come from the original agreement, unless it lacks
them. Values entered by a person count like any other value of their version.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

BASE_FIELDS = frozenset(
    {"title", "contract_number", "contract_type", "customer_name", "effective_date"}
)
#: Fields that describe one document only and never carry over.
DOCUMENT_ONLY_FIELDS = frozenset({"document_kind", "parent_reference"})


@dataclass(frozen=True)
class VersionValues:
    contract_id: uuid.UUID
    version_no: int
    values: dict[str, Any]  # field name -> JSON value (None when absent)


@dataclass(frozen=True)
class EffectiveValue:
    value: Any
    contract_id: uuid.UUID
    version_no: int


def effective_values(versions: Sequence[VersionValues]) -> dict[str, EffectiveValue]:
    """Effective value of every field for the last version in `versions`."""
    ordered = sorted(versions, key=lambda v: v.version_no)
    if not ordered:
        return {}
    head = ordered[-1]
    names = {name for v in ordered for name in v.values}
    result: dict[str, EffectiveValue] = {}
    for name in sorted(names):
        if name in DOCUMENT_ONLY_FIELDS:
            value = head.values.get(name)
            if value is not None:
                result[name] = EffectiveValue(value, head.contract_id, head.version_no)
            continue
        candidates = ordered if name in BASE_FIELDS else list(reversed(ordered))
        for version in candidates:
            value = version.values.get(name)
            if value is not None:
                result[name] = EffectiveValue(value, version.contract_id, version.version_no)
                break
    return result


def version_order_key(effective_date: str | None, created_order: int) -> tuple[date, int]:
    """Versions are ordered by their own effective date; undated documents go last."""
    when = date.fromisoformat(effective_date) if effective_date else date.max
    return when, created_order


def family_key(contract_number: Any, parent_reference: Any, fallback: str) -> str:
    """Documents that change an agreement join the agreement's family."""
    for candidate in (parent_reference, contract_number):
        if isinstance(candidate, str) and candidate.strip():
            return "".join(candidate.split()).upper()
    return f"DOC:{fallback}"
