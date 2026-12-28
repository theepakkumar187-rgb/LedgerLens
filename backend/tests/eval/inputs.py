"""Prompt inputs for eval cases that point at a sample document (built like the pipeline)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ledgerlens.ai.extraction import extract_pdf
from ledgerlens.ai.extraction.blocks import (
    classify_inputs,
    extract_contract_inputs,
    extract_invoice_inputs,
    summary_inputs,
)
from ledgerlens.ai.extraction.ocr import NullOcr
from ledgerlens.ai.model_client import ModelClient
from ledgerlens.ai.prompts import DocumentBlock, load_prompt
from ledgerlens.core.config import REPO_ROOT, Settings
from ledgerlens.devtools.sample_finance import sample_ranking
from ledgerlens.modules.contracts import service as contracts
from tests.conftest import sample_bytes

ANSWER_KEY = REPO_ROOT / "samples" / "answer_key.json"


def answer_key() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(Path(ANSWER_KEY).read_text(encoding="utf-8"))
    return data


def case_inputs(
    case: dict[str, Any], settings: Settings, client: ModelClient | None = None
) -> tuple[dict[str, str], list[DocumentBlock]]:
    sample = case.get("sample")
    if not sample:
        return case["variables"], [DocumentBlock(**d) for d in case.get("documents", [])]
    pages = extract_pdf(sample_bytes(sample["file"]), ocr=NullOcr(), max_pages=500).pages
    if sample["inputs"] == "classify":
        inputs = classify_inputs(pages)
    elif sample["inputs"] == "summarize":
        inputs = summary_inputs(
            pages, title=Path(sample["file"]).name, max_chars=settings.extraction_max_chars
        )
    elif sample["inputs"] == "extract_part":
        plan = contracts.long_document_plan(pages, settings)
        part = (
            next(p for p in plan.parts if p.kind == "amendment")
            if sample.get("part") == "amendment"
            else plan.parts[0]
        )
        inputs = contracts.long_part_inputs(
            plan, part, contract_type_hint=case["variables"].get("contract_type_hint")
        )
    elif sample["inputs"] in ("extract_invoice", "match_allocation"):
        inputs = extract_invoice_inputs(pages, max_chars=settings.extraction_max_chars)
        if sample["inputs"] == "match_allocation":
            if client is None:
                raise ValueError("match_allocation cases need a model client")
            extracted = client.complete(
                load_prompt("extract_invoice", "v1"), inputs.variables, inputs.documents
            )
            key = answer_key()
            entry = next(e for e in key["invoices"] if e["file"] == sample["file"])
            ranking = sample_ranking(key, entry, extracted.data, settings.fiscal_year_start_month)
            return ranking.variables, ranking.documents
    else:
        inputs = extract_contract_inputs(
            pages,
            contract_type_hint=case["variables"].get("contract_type_hint"),
            max_chars=settings.extraction_max_chars,
        )
    return inputs.variables, inputs.documents
