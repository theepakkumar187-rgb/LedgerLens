"""Prompt inputs for eval cases that point at a sample document (built like the pipeline)."""

from __future__ import annotations

from typing import Any

from ledgerlens.ai.extraction import extract_pdf
from ledgerlens.ai.extraction.blocks import classify_inputs, extract_contract_inputs
from ledgerlens.ai.extraction.ocr import NullOcr
from ledgerlens.ai.prompts import DocumentBlock
from ledgerlens.core.config import Settings
from tests.conftest import sample_bytes


def case_inputs(
    case: dict[str, Any], settings: Settings
) -> tuple[dict[str, str], list[DocumentBlock]]:
    sample = case.get("sample")
    if not sample:
        return case["variables"], [DocumentBlock(**d) for d in case.get("documents", [])]
    pages = extract_pdf(sample_bytes(sample["file"]), ocr=NullOcr()).pages
    if sample["inputs"] == "classify":
        inputs = classify_inputs(pages)
    else:
        inputs = extract_contract_inputs(
            pages,
            contract_type_hint=case["variables"].get("contract_type_hint"),
            max_chars=settings.extraction_max_chars,
        )
    return inputs.variables, inputs.documents
