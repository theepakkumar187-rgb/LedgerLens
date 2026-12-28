"""Performance report: `make perf` (`python -m ledgerlens.perf_report`).

Measures, against the configured database (after `make seed`, or after real use):

- document processing time per document type (pipeline runs, upload to processed);
- contract summary time per document (`contracts.summarize` jobs);
- model tokens and cost per document (`llm_calls` of each document's jobs), with the cost a live
  run would have at the pinned model prices when the calls were replayed from recordings;
- chat latency, measured now: questions from the chat eval are asked through the real API
  (in process, mock sign-in) and the time to the first streamed event and to the answer is kept.

Writes docs/eval/performance.md. Local and test environments only (it signs in with the mock
identity provider).
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import text

from ledgerlens.ai.types import Usage
from ledgerlens.ai.usage import cost_usd
from ledgerlens.api.app import create_app
from ledgerlens.core.config import REPO_ROOT, Settings, get_settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.devtools.mock_oidc import MockOidcProvider

REPORT = REPO_ROOT / "docs" / "eval" / "performance.md"
CHAT_CASES = REPO_ROOT / "backend" / "tests" / "eval" / "chat_cases.json"


@dataclass(frozen=True)
class Stats:
    count: int
    mean: float
    p50: float
    p95: float
    max: float


def stats(values: Sequence[float]) -> Stats | None:
    if not values:
        return None
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return Stats(
        len(ordered), statistics.fmean(ordered), statistics.median(ordered), p95, ordered[-1]
    )


def _fmt_seconds(value: float) -> str:
    return f"{value:.2f} s" if value >= 1 else f"{value * 1000:.0f} ms"


def _row(label: str, s: Stats | None, fmt: Any = _fmt_seconds) -> str:
    if s is None:
        return f"| {label} | 0 | n/a | n/a | n/a | n/a |"
    return f"| {label} | {s.count} | {fmt(s.mean)} | {fmt(s.p50)} | {fmt(s.p95)} | {fmt(s.max)} |"


def processing_times(db: Database) -> dict[str, list[float]]:
    with db.transaction(DbContext.system()) as conn:
        rows = conn.execute(
            text(
                "SELECT coalesce(d.document_type, 'unclassified') AS type,"
                " extract(epoch FROM r.finished_at - r.started_at) AS seconds"
                " FROM pipeline_runs r JOIN documents d ON d.id = r.document_id"
                " WHERE r.status = 'succeeded' AND r.finished_at IS NOT NULL"
            )
        ).all()
    result: dict[str, list[float]] = {}
    for row in rows:
        result.setdefault(str(row[0]), []).append(float(row[1]))
    return result


def summary_times(db: Database) -> list[float]:
    with db.transaction(DbContext.system()) as conn:
        rows = conn.execute(
            text(
                "SELECT extract(epoch FROM finished_at - started_at) FROM jobs"
                " WHERE job_type = 'contracts.summarize' AND status = 'succeeded'"
                " AND started_at IS NOT NULL AND finished_at IS NOT NULL"
            )
        ).all()
    return [float(r[0]) for r in rows]


@dataclass(frozen=True)
class DocumentCost:
    document_type: str
    calls: int
    input_tokens: int
    output_tokens: int
    recorded_cost: Decimal
    live_cost: Decimal
    live_calls: int


def costs_per_document(db: Database) -> list[DocumentCost]:
    """Model usage of every document's jobs (processing and summary)."""
    with db.transaction(DbContext.system()) as conn:
        rows = conn.execute(
            text(
                "SELECT j.payload->>'documentId' AS doc, coalesce(d.document_type, 'unclassified'),"
                " c.provider, c.model_id, c.input_tokens, c.output_tokens, c.cache_read_tokens,"
                " c.cache_write_tokens, c.cost_amount"
                " FROM llm_calls c JOIN jobs j ON j.id = c.job_id"
                " JOIN documents d ON d.id::text = j.payload->>'documentId'"
                " WHERE j.payload ? 'documentId'"
            )
        ).all()
        summary_rows = conn.execute(
            text(
                "SELECT d.id::text, coalesce(d.document_type, 'unclassified'), c.provider,"
                " c.model_id, c.input_tokens, c.output_tokens, c.cache_read_tokens,"
                " c.cache_write_tokens, c.cost_amount"
                " FROM llm_calls c JOIN jobs j ON j.id = c.job_id"
                " JOIN contracts k ON k.id::text = j.payload->>'contractId'"
                " JOIN documents d ON d.id = k.document_id"
                " WHERE j.job_type = 'contracts.summarize'"
            )
        ).all()
    per: dict[str, dict[str, Any]] = {}
    for doc, doc_type, provider, model, tin, tout, cread, cwrite, cost in [*rows, *summary_rows]:
        entry = per.setdefault(
            str(doc),
            {
                "type": str(doc_type),
                "calls": 0,
                "in": 0,
                "out": 0,
                "recorded": Decimal(0),
                "live": Decimal(0),
                "live_calls": 0,
            },
        )
        entry["calls"] += 1
        entry["in"] += int(tin)
        entry["out"] += int(tout)
        if provider == "anthropic":
            entry["live"] += Decimal(cost)
            entry["live_calls"] += 1
        else:
            entry["recorded"] += cost_usd(
                str(model),
                Usage(
                    input_tokens=int(tin),
                    output_tokens=int(tout),
                    cache_read_tokens=int(cread),
                    cache_write_tokens=int(cwrite),
                ),
            )
    return [
        DocumentCost(
            e["type"], e["calls"], e["in"], e["out"], e["recorded"], e["live"], e["live_calls"]
        )
        for e in per.values()
    ]


@dataclass(frozen=True)
class ChatTiming:
    question: str
    first_event: float
    total: float
    answer_type: str


def chat_latency(settings: Settings, db: Database, questions: int) -> list[ChatTiming]:
    cases = [c for c in json.loads(CHAT_CASES.read_text(encoding="utf-8")) if c["user"] == "it"]
    app = create_app(settings, db=db)
    timings: list[ChatTiming] = []
    with TestClient(app) as client:
        provider: MockOidcProvider = app.state.mock_oidc
        headers = {"Authorization": f"Bearer {provider.mint_access_token('viewer.it')}"}
        for case in cases[:questions]:
            created = client.post(
                "/api/v1/chat/conversations", headers=headers, json={"title": "perf"}
            )
            created.raise_for_status()
            conversation = created.json()["id"]
            started = time.perf_counter()
            first: float | None = None
            answer_type = "unknown"
            with client.stream(
                "POST",
                f"/api/v1/chat/conversations/{conversation}/messages",
                headers=headers,
                json={"content": case["question"]},
            ) as response:
                event = ""
                for line in response.iter_lines():
                    if line.startswith("event:"):
                        event = line.split(":", 1)[1].strip()
                        if first is None and event in ("status", "delta", "message"):
                            first = time.perf_counter() - started
                    elif line.startswith("data:") and event == "done":
                        data = json.loads(line.split(":", 1)[1])
                        answer_type = str(data.get("answerType") or data.get("type") or "done")
            total = time.perf_counter() - started
            timings.append(ChatTiming(case["question"], first or total, total, answer_type))
            client.delete(f"/api/v1/chat/conversations/{conversation}", headers=headers)
    return timings


def render(
    settings: Settings,
    processing: dict[str, list[float]],
    summaries: list[float],
    costs: list[DocumentCost],
    chat: list[ChatTiming],
) -> str:
    provider = settings.effective_model_provider
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Performance report",
        "",
        f"Generated {now} by `make perf` (backend/ledgerlens/perf_report.py).",
        f"Model provider: **{provider}**; embeddings: {settings.effective_embeddings_provider}.",
        "",
    ]
    if provider != "anthropic":
        lines += [
            "> Model calls were replayed from recordings, so the timings below exclude model",
            "> latency and the recorded cost is zero. The live-cost column prices the recorded",
            "> token counts at the pinned model prices (backend/ledgerlens/ai/usage.py). Set",
            "> `ANTHROPIC_API_KEY` with `MODEL_PROVIDER=auto` and run `make perf` again after",
            "> processing documents to measure Claude itself.",
            "",
        ]
    lines += [
        "## Document processing time (upload to processed)",
        "",
        "| Document type | Documents | Mean | Median | p95 | Max |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for doc_type in sorted(processing):
        lines.append(_row(doc_type, stats(processing[doc_type])))
    lines += [
        "",
        "## Contract summary time per document",
        "",
        "| Jobs | Count | Mean | Median | p95 | Max |",
        "| --- | --- | --- | --- | --- | --- |",
        _row("contracts.summarize", stats(summaries)),
        "",
        "## Model usage and cost per document",
        "",
        "| Document type | Documents | Calls per document | Tokens in / out per document"
        " | Cost per document (live calls) | Cost per document at live prices (recorded calls) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    by_type: dict[str, list[DocumentCost]] = {}
    for c in costs:
        by_type.setdefault(c.document_type, []).append(c)
    for doc_type in sorted(by_type):
        items = by_type[doc_type]
        n = len(items)
        lines.append(
            f"| {doc_type} | {n} | {sum(i.calls for i in items) / n:.1f}"
            f" | {sum(i.input_tokens for i in items) // n:,} /"
            f" {sum(i.output_tokens for i in items) // n:,}"
            f" | ${sum((i.live_cost for i in items), Decimal(0)) / n:.4f}"
            f" | ${sum((i.recorded_cost for i in items), Decimal(0)) / n:.4f} |"
        )
    first = stats([t.first_event for t in chat])
    total = stats([t.total for t in chat])
    lines += [
        "",
        "## Chat latency (measured now, through the API)",
        "",
        "| Measure | Questions | Mean | Median | p95 | Max |",
        "| --- | --- | --- | --- | --- | --- |",
        _row("Time to first streamed event", first),
        _row("Time to complete answer", total),
        "",
        "| Question | First event | Complete | Answer |",
        "| --- | --- | --- | --- |",
    ]
    for t in chat:
        question = t.question.replace("|", "/")
        lines.append(
            f"| {question} | {_fmt_seconds(t.first_event)} | {_fmt_seconds(t.total)}"
            f" | {t.answer_type} |"
        )
    lines += [
        "",
        "Target from the plan (Phase 5 acceptance): chat answers finish in under 10 seconds at",
        "p95 on the sample set. With recorded responses this measures LedgerLens itself;",
        "measure again with a live key to include Claude.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ledgerlens.perf_report")
    parser.add_argument("--questions", type=int, default=6, help="chat questions to time")
    parser.add_argument("--output", type=Path, default=REPORT)
    args = parser.parse_args(argv)
    settings = get_settings()
    if settings.app_env not in ("local", "test") or settings.oidc_provider != "mock":
        raise SystemExit("perf_report signs in with the mock IdP: local or test only")
    db = Database(settings.effective_app_database_url, pool_size=4)
    try:
        report = render(
            settings,
            processing_times(db),
            summary_times(db),
            costs_per_document(db),
            chat_latency(settings, db, args.questions),
        )
    finally:
        db.dispose()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(report, encoding="utf-8")
    print(f"wrote {args.output}")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
