"""Extraction eval over every sample document (`make eval`).

Runs classify -> extract -> verify exactly as the pipeline does (recorded responses by default,
live with `make record`), scores the verified values against samples/answer_key.json, writes
docs/eval/extraction.md and fails if a score drops below backend/tests/eval/baseline.json.

Metrics:
  field accuracy           verified value equals the answer key, over fields where either side
                           has a value (an unverifiable value counts as wrong)
  values without a valid   share of non-null values whose quote was not found on the page
  quote                    (must stay 0: verification nulls them)
  review-queue rate        share of all fields routed to the review queue
  classification accuracy  document type (and contract type for contracts)
  clause recall            answer-key clause types found with a verified quote
"""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from ledgerlens.ai.extraction import ExtractedDocument, extract_pdf
from ledgerlens.ai.extraction.blocks import classify_inputs, extract_contract_inputs
from ledgerlens.ai.extraction.ocr import NullOcr
from ledgerlens.ai.model_client import ModelClient, build_model_client
from ledgerlens.ai.prompts import load_prompt
from ledgerlens.core.config import REPO_ROOT, Settings
from ledgerlens.modules.contracts.domain.fields import FIELD_SPECS
from ledgerlens.modules.contracts.domain.verification import Verification, verify_extraction
from ledgerlens.modules.contracts.service import locator_for
from tests.conftest import make_settings, sample_bytes

pytestmark = pytest.mark.eval

BASELINE = Path(__file__).with_name("baseline.json")
REPORT = REPO_ROOT / "docs" / "eval" / "extraction.md"
ANSWER_KEY = REPO_ROOT / "samples" / "answer_key.json"


@dataclass
class Scores:
    compared: int = 0
    correct: int = 0
    total_fields: int = 0
    with_value: int = 0
    without_valid_quote: int = 0
    review: int = 0
    classified: int = 0
    classified_correct: int = 0
    clauses_expected: int = 0
    clauses_found: int = 0
    per_field: dict[str, list[int]] = field(default_factory=lambda: defaultdict(lambda: [0, 0]))
    per_document: list[dict[str, Any]] = field(default_factory=list)

    def ratio(self, num: int, den: int) -> float:
        return round(num / den, 4) if den else 0.0

    def summary(self) -> dict[str, float]:
        return {
            "fieldAccuracy": self.ratio(self.correct, self.compared),
            "shareWithoutValidQuote": self.ratio(self.without_valid_quote, self.with_value),
            "reviewQueueRate": self.ratio(self.review, self.total_fields),
            "classificationAccuracy": self.ratio(self.classified_correct, self.classified),
            "clauseRecall": self.ratio(self.clauses_found, self.clauses_expected),
        }


def _same(expected: Any, actual: Any) -> bool:
    if isinstance(expected, str) and isinstance(actual, str):
        return re.sub(r"\s+", " ", expected).strip().casefold() == (
            re.sub(r"\s+", " ", actual).strip().casefold()
        )
    return bool(expected == actual)


def _classify(client: ModelClient, pages: Any) -> dict[str, Any]:
    inputs = classify_inputs(pages)
    return client.complete(load_prompt("classify", "v1"), inputs.variables, inputs.documents).data


def _extract(
    client: ModelClient, settings: Settings, document: ExtractedDocument, hint: str | None
) -> tuple[Verification, str]:
    inputs = extract_contract_inputs(
        document.pages, contract_type_hint=hint, max_chars=settings.extraction_max_chars
    )
    result = client.complete(
        load_prompt("extract_contract", "v1"), inputs.variables, inputs.documents
    )
    return verify_extraction(result.data, locator_for(document)), result.model_id


def _score_contract(scores: Scores, entry: dict[str, Any], verification: Verification) -> None:
    correct = compared = review = 0
    for spec in FIELD_SPECS:
        expected = entry["fields"][spec.name]["value"]
        verified = verification.field(spec.name)
        scores.total_fields += 1
        if verified.status == "needs_review":
            scores.review += 1
            review += 1
        if verified.value is not None:
            scores.with_value += 1
            if verified.quote is None or verified.page is None or verified.bbox is None:
                scores.without_valid_quote += 1
        if expected is None and verified.value is None:
            continue
        compared += 1
        ok = _same(expected, verified.value)
        correct += ok
        scores.per_field[spec.name][0] += ok
        scores.per_field[spec.name][1] += 1
    scores.compared += compared
    scores.correct += correct
    expected_clauses = {c["clauseType"] for c in entry.get("clauses", [])}
    found = {c.clause_type for c in verification.clauses if c.verified}
    scores.clauses_expected += len(expected_clauses)
    scores.clauses_found += len(expected_clauses & found)
    scores.per_document.append(
        {
            "sample": entry["sampleId"],
            "file": entry["file"].split("/")[-1],
            "accuracy": scores.ratio(correct, compared),
            "review": review,
        }
    )


def _report(scores: Scores, baseline: dict[str, float], provider: str, models: set[str]) -> str:
    summary = scores.summary()
    lines = [
        "# Extraction eval",
        "",
        "Generated by `make eval` (backend/tests/eval/test_extraction_eval.py). Do not edit.",
        "",
        f"Provider: `{provider}`. Models: {', '.join(f'`{m}`' for m in sorted(models))}.",
        "Prompts: `classify.v1`, `extract_contract.v1`. Schema: `contract.v1`.",
        f"Documents: {len(scores.per_document)} contracts and"
        f" {scores.classified - len(scores.per_document)}"
        " invoices with a text layer (samples/answer_key.json).",
        "",
        "| Metric | Score | Baseline | Rule |",
        "| --- | --- | --- | --- |",
        f"| Field accuracy | {summary['fieldAccuracy']:.2%} | {baseline['fieldAccuracy']:.2%}"
        " | at least the baseline |",
        f"| Values without a valid quote | {summary['shareWithoutValidQuote']:.2%} |"
        f" {baseline['maxShareWithoutValidQuote']:.2%} | at most the baseline |",
        f"| Review-queue rate | {summary['reviewQueueRate']:.2%} |"
        f" {baseline['maxReviewQueueRate']:.2%} | at most the baseline |",
        f"| Classification accuracy | {summary['classificationAccuracy']:.2%} |"
        f" {baseline['classificationAccuracy']:.2%} | at least the baseline |",
        f"| Clause recall | {summary['clauseRecall']:.2%} | {baseline['clauseRecall']:.2%}"
        " | at least the baseline |",
        "",
        "## Per field",
        "",
        "| Field | Correct | Compared | Accuracy |",
        "| --- | --- | --- | --- |",
    ]
    for spec in FIELD_SPECS:
        ok, n = scores.per_field.get(spec.name, [0, 0])
        lines.append(f"| {spec.name} | {ok} | {n} | {scores.ratio(ok, n):.0%} |")
    lines += [
        "",
        "## Per document",
        "",
        "| Sample | File | Field accuracy | Fields for review |",
        "| --- | --- | --- | --- |",
    ]
    for doc in scores.per_document:
        lines.append(
            f"| {doc['sample']} | {doc['file']} | {doc['accuracy']:.0%} | {doc['review']} |"
        )
    lines += [
        "",
        "Recorded responses for the samples are synthetic (`recordedWith: synthetic-answer-key`,"
        " see backend/ledgerlens/devtools/synthetic_model.py) and include deliberate mistakes so"
        " verification and review are exercised. Run `make record` with ANTHROPIC_API_KEY set to"
        " score the live model on the same inputs.",
        "",
    ]
    return "\n".join(lines)


def test_extraction_meets_the_baseline() -> None:
    settings = make_settings(
        model_provider=os.environ.get("MODEL_PROVIDER", "recorded"),
        record_mode=os.environ.get("RECORD_MODE", "0") == "1",
    )
    client = build_model_client(settings)
    key = json.loads(ANSWER_KEY.read_text(encoding="utf-8"))
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    scores = Scores()
    models: set[str] = set()

    for entry in key["contracts"] + key["invoices"]:
        if entry.get("hasTextLayer") is False:
            continue
        document = extract_pdf(sample_bytes(entry["file"]), ocr=NullOcr())
        classified = _classify(client, document.pages)
        scores.classified += 1
        expected_type = entry["documentType"]
        ok = classified["document_type"] == expected_type
        if expected_type == "contract":
            ok = ok and classified["contract_type"] == entry["fields"]["contract_type"]["value"]
        scores.classified_correct += ok
        if expected_type != "contract":
            continue
        verification, model_id = _extract(client, settings, document, classified["contract_type"])
        models.add(model_id)
        _score_contract(scores, entry, verification)

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(_report(scores, baseline, client.provider.name, models), encoding="utf-8")
    summary = scores.summary()
    assert summary["fieldAccuracy"] >= baseline["fieldAccuracy"], summary
    assert summary["shareWithoutValidQuote"] <= baseline["maxShareWithoutValidQuote"], summary
    assert summary["reviewQueueRate"] <= baseline["maxReviewQueueRate"], summary
    assert summary["classificationAccuracy"] >= baseline["classificationAccuracy"], summary
    assert summary["clauseRecall"] >= baseline["clauseRecall"], summary
