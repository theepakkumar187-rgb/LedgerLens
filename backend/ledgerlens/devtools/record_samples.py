"""Write recorded model responses for every sample document without an API key.

    make record-samples      (python -m ledgerlens.devtools.record_samples, then the chat eval
                              in synthetic record mode)

Runs, with exactly the inputs the pipeline builds, through RecordedProvider in record mode
wrapping the synthetic answer-key provider:
  - `classify.v1` on every sample document with a text layer (and every agreement split out of
    the bundle),
  - `extract_contract.v1` on every short sample contract,
  - `extract_contract_part.v1` on every routed part of the long sample contracts (path C),
  - `summarize_contract.v1` on every sample contract (title = the uploaded file name),
  - `extract_invoice.v1` on every sample invoice,
  - `match_allocation.v1` on every allocatable sample invoice, with the candidate lines of the
    sample budget and no confirmed examples (the state after `make seed`), and
  - the explicit eval cases of `chat_plan.v1` and `chat_answer.v1`.
Chat answers over retrieved passages depend on the search index, so they are recorded by the
chat eval (`tests/eval/test_chat_eval.py` with CHAT_EVAL_RECORD=synthetic).
Old synthetic recordings of those prompts are removed first; live recordings (from
`make record`) are kept unless `--replace-live` is given.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ledgerlens.ai.extraction import PageText, extract_pdf
from ledgerlens.ai.extraction.blocks import (
    classify_inputs,
    extract_contract_inputs,
    extract_invoice_inputs,
    summary_inputs,
)
from ledgerlens.ai.extraction.ocr import NullOcr
from ledgerlens.ai.model_client import ModelClient
from ledgerlens.ai.prompts import DocumentBlock, load_prompt
from ledgerlens.ai.providers import RecordedProvider
from ledgerlens.core.config import REPO_ROOT, Settings, get_settings, resolve_path
from ledgerlens.devtools.sample_finance import sample_ranking
from ledgerlens.devtools.synthetic_model import PROVIDER_NAME, AnswerKeyProvider, load_answer_key
from ledgerlens.modules.contracts import service as contracts
from ledgerlens.modules.contracts.domain.long_document import detect_agreements
from ledgerlens.modules.documents.service import split_pdf_pages
from ledgerlens.modules.invoices.domain import ALLOCATABLE_KINDS

PROMPTS = (
    ("classify", "v1"),
    ("extract_contract", "v1"),
    ("extract_contract_part", "v1"),
    ("summarize_contract", "v1"),
    ("extract_invoice", "v1"),
    ("match_allocation", "v1"),
    ("chat_plan", "v1"),
    ("chat_answer", "v1"),
)
EXPLICIT_CASE_PROMPTS = (("chat_plan", "v1"), ("chat_answer", "v1"))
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


def child_filename(parent_file: str, number: int) -> str:
    """The file name `split_document` gives the n-th agreement of a bundle."""
    stem = Path(parent_file).name.removesuffix(".pdf")
    return f"{stem}-agreement-{number}.pdf"


class Recorder:
    def __init__(self, client: ModelClient, settings: Settings) -> None:
        self.client = client
        self.settings = settings
        self.written = 0

    def complete(self, prompt: tuple[str, str], inputs: Any) -> dict[str, Any]:
        result = self.client.complete(load_prompt(*prompt), inputs.variables, inputs.documents)
        self.written += 1
        return result.data

    def contract(self, pages: list[PageText], filename: str) -> None:
        """Classify, extract (short or long path) and summarise one contract document."""
        classified = self.complete(("classify", "v1"), classify_inputs(pages))
        hint = classified.get("contract_type")
        if sum(len(p.text.strip()) for p in pages) > self.settings.long_document_chars:
            plan = contracts.long_document_plan(pages, self.settings)
            for part in plan.parts:
                if plan.routes.get(part.index):
                    self.complete(
                        contracts.LONG_PART_PROMPT,
                        contracts.long_part_inputs(plan, part, contract_type_hint=hint),
                    )
        else:
            self.complete(
                ("extract_contract", "v1"),
                extract_contract_inputs(
                    pages, contract_type_hint=hint, max_chars=self.settings.extraction_max_chars
                ),
            )
        self.complete(
            contracts.SUMMARY_PROMPT,
            summary_inputs(pages, title=filename, max_chars=self.settings.extraction_max_chars),
        )


def _pages(data: bytes) -> list[PageText]:
    return list(extract_pdf(data, ocr=NullOcr(), max_pages=500).pages)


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
    recorder = Recorder(client, settings)
    extract_invoice = load_prompt("extract_invoice", "v1")
    rank = load_prompt("match_allocation", "v1")
    contracts_list = key["contracts"] + key.get("specialDocuments", [])
    for entry in contracts_list:
        data = (SAMPLES_OUT / entry["file"]).read_bytes()
        recorder.contract(_pages(data), Path(entry["file"]).name)
    for entry in key.get("longDocuments", []):
        data = (SAMPLES_OUT / entry["file"]).read_bytes()
        pages = _pages(data)
        if entry.get("path") == "bundle":
            recorder.complete(("classify", "v1"), classify_inputs(pages))
            ranges = detect_agreements([(p.page_number, p.text) for p in pages])
            for number, (first, last, _ref) in enumerate(ranges, start=1):
                child = split_pdf_pages(data, first, last)
                recorder.contract(_pages(child), child_filename(entry["file"], number))
            continue
        recorder.contract(pages, Path(entry["file"]).name)
    for entry in key["invoices"]:
        if entry.get("hasTextLayer") is False:
            continue
        pages = _pages((SAMPLES_OUT / entry["file"]).read_bytes())
        recorder.complete(("classify", "v1"), classify_inputs(pages))
        invoice_inputs = extract_invoice_inputs(pages, max_chars=settings.extraction_max_chars)
        extracted = client.complete(
            extract_invoice, invoice_inputs.variables, invoice_inputs.documents
        )
        recorder.written += 1
        ranking = sample_ranking(key, entry, extracted.data, settings.fiscal_year_start_month)
        allocatable = (
            ranking.invoice.document_kind in ALLOCATABLE_KINDS and entry["scenario"] != "duplicate"
        )
        if allocatable and ranking.candidates:
            client.complete(rank, ranking.variables, ranking.documents)
            recorder.written += 1
    for name, version in EXPLICIT_CASE_PROMPTS:
        prompt = load_prompt(name, version)
        for case in prompt.cases:
            client.complete(
                prompt, case["variables"], [DocumentBlock(**d) for d in case.get("documents", [])]
            )
            recorder.written += 1
    print(  # noqa: T201
        f"removed {removed} old recordings, wrote {recorder.written} recordings to {root}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
