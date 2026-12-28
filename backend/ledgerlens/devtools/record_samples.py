"""Write recorded model responses for every sample document without an API key.

    make record-samples      (python -m ledgerlens.devtools.record_samples)

Runs, with exactly the inputs the pipeline builds, through RecordedProvider in record mode
wrapping the synthetic answer-key provider:
  - `classify.v1` on every sample document with a text layer,
  - `extract_contract.v1` on every sample contract,
  - `extract_invoice.v1` on every sample invoice, and
  - `match_allocation.v1` on every allocatable sample invoice, with the candidate lines of the
    sample budget and no confirmed examples (the state after `make seed`).
Old synthetic recordings of those prompts are removed first; live recordings (from
`make record`) are kept unless `--replace-live` is given.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ledgerlens.ai.extraction import extract_pdf
from ledgerlens.ai.extraction.blocks import (
    classify_inputs,
    extract_contract_inputs,
    extract_invoice_inputs,
)
from ledgerlens.ai.extraction.ocr import NullOcr
from ledgerlens.ai.model_client import ModelClient
from ledgerlens.ai.prompts import load_prompt
from ledgerlens.ai.providers import RecordedProvider
from ledgerlens.core.config import REPO_ROOT, get_settings, resolve_path
from ledgerlens.devtools.sample_finance import sample_ranking
from ledgerlens.devtools.synthetic_model import PROVIDER_NAME, AnswerKeyProvider, load_answer_key
from ledgerlens.modules.invoices.domain import ALLOCATABLE_KINDS

PROMPTS = (
    ("classify", "v1"),
    ("extract_contract", "v1"),
    ("extract_invoice", "v1"),
    ("match_allocation", "v1"),
)
SAMPLES_OUT = REPO_ROOT / "samples" / "out"


def _clean(root: Path, *, replace_live: bool) -> int:
    removed = 0
    for name, version in PROMPTS:
        folder = root / name / version
        if not folder.is_dir():
            continue
        for path in folder.glob("*.json"):
            recorded_with = json.loads(path.read_text(encoding="utf-8")).get("recordedWith")
            if replace_live or recorded_with == PROVIDER_NAME:
                path.unlink()
                removed += 1
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ledgerlens.devtools.record_samples")
    parser.add_argument("--replace-live", action="store_true")
    args = parser.parse_args(argv)
    settings = get_settings()
    root = resolve_path(settings.model_recordings_path)
    key = load_answer_key()
    removed = _clean(root, replace_live=args.replace_live)
    client = ModelClient(
        RecordedProvider(root, record_with=AnswerKeyProvider(key)),
        models={"fast": settings.anthropic_model_fast, "strong": settings.anthropic_model_strong},
    )
    classify = load_prompt("classify", "v1")
    extract = load_prompt("extract_contract", "v1")
    extract_invoice = load_prompt("extract_invoice", "v1")
    rank = load_prompt("match_allocation", "v1")
    written = 0
    for entry in key["contracts"] + key["invoices"]:
        if entry.get("hasTextLayer") is False:
            continue
        pages = extract_pdf((SAMPLES_OUT / entry["file"]).read_bytes(), ocr=NullOcr()).pages
        inputs = classify_inputs(pages)
        result = client.complete(classify, inputs.variables, inputs.documents)
        written += 1
        if entry["documentType"] == "invoice":
            invoice_inputs = extract_invoice_inputs(pages, max_chars=settings.extraction_max_chars)
            extracted = client.complete(
                extract_invoice, invoice_inputs.variables, invoice_inputs.documents
            )
            written += 1
            ranking = sample_ranking(key, entry, extracted.data, settings.fiscal_year_start_month)
            allocatable = (
                ranking.invoice.document_kind in ALLOCATABLE_KINDS
                and entry["scenario"] != "duplicate"
            )
            if allocatable and ranking.candidates:
                client.complete(rank, ranking.variables, ranking.documents)
                written += 1
            continue
        extract_inputs = extract_contract_inputs(
            pages,
            contract_type_hint=result.data.get("contract_type"),
            max_chars=settings.extraction_max_chars,
        )
        client.complete(extract, extract_inputs.variables, extract_inputs.documents)
        written += 1
    print(f"removed {removed} old recordings, wrote {written} recordings to {root}")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
