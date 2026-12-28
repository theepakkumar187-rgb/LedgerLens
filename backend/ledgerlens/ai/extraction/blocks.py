"""Prompt inputs built from page text, shared by the pipeline, `make eval` and `make record`.

The rendered prompt input decides the recording key (input hash), so every caller must build it
the same way. Pages are passed as untrusted `<document>` blocks, one per page, with a stable
document id so the same text always produces the same input.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from ledgerlens.ai.prompts import DocumentBlock

DOCUMENT_ID = "document"
CLASSIFY_MAX_PAGES = 3
CLASSIFY_MAX_CHARS = 12_000


class PageLike(Protocol):
    @property
    def page_number(self) -> int: ...

    @property
    def text(self) -> str: ...


@dataclass(frozen=True)
class PromptInputs:
    variables: dict[str, str]
    documents: list[DocumentBlock]
    truncated: bool = False


def _blocks(pages: Sequence[PageLike], max_chars: int) -> tuple[list[DocumentBlock], bool]:
    blocks: list[DocumentBlock] = []
    used = 0
    for page in pages:
        text = page.text.strip()
        if not text:
            continue
        if used + len(text) > max_chars:
            remaining = max_chars - used
            if remaining > 200:
                blocks.append(DocumentBlock(DOCUMENT_ID, text[:remaining], page=page.page_number))
            return blocks, True
        blocks.append(DocumentBlock(DOCUMENT_ID, text, page=page.page_number))
        used += len(text)
    return blocks, False


def classify_inputs(pages: Sequence[PageLike]) -> PromptInputs:
    """Inputs of `classify.v1`: the first pages are enough to tell what a document is."""
    blocks, truncated = _blocks(list(pages)[:CLASSIFY_MAX_PAGES], CLASSIFY_MAX_CHARS)
    return PromptInputs({}, blocks, truncated)


def extract_contract_inputs(
    pages: Sequence[PageLike], *, contract_type_hint: str | None, max_chars: int
) -> PromptInputs:
    """Inputs of `extract_contract.v1`: every page up to `max_chars`."""
    blocks, truncated = _blocks(pages, max_chars)
    return PromptInputs({"contract_type_hint": contract_type_hint or "unknown"}, blocks, truncated)


def extract_invoice_inputs(pages: Sequence[PageLike], *, max_chars: int) -> PromptInputs:
    """Inputs of `extract_invoice.v1`: every page up to `max_chars`."""
    blocks, truncated = _blocks(pages, max_chars)
    return PromptInputs({}, blocks, truncated)


def summary_inputs(pages: Sequence[PageLike], *, title: str, max_chars: int) -> PromptInputs:
    """Inputs of `summarize_contract.v1`: every page up to `max_chars`."""
    blocks, truncated = _blocks(pages, max_chars)
    return PromptInputs({"document_title": title}, blocks, truncated)
