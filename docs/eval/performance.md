# Performance report

Generated 2026-12-28 03:34 UTC by `make perf` (backend/ledgerlens/perf_report.py).
Model provider: **recorded**; embeddings: hash.

> Model calls were replayed from recordings, so the timings below exclude model
> latency and the recorded cost is zero. The live-cost column prices the recorded
> token counts at the pinned model prices (backend/ledgerlens/ai/usage.py). Set
> `ANTHROPIC_API_KEY` with `MODEL_PROVIDER=auto` and run `make perf` again after
> processing documents to measure Claude itself.

## Document processing time (upload to processed)

| Document type | Documents | Mean | Median | p95 | Max |
| --- | --- | --- | --- | --- | --- |
| contract | 17 | 645 ms | 152 ms | 4.27 s | 4.35 s |
| invoice | 44 | 57 ms | 54 ms | 69 ms | 92 ms |
| unclassified | 2 | 10 ms | 10 ms | 11 ms | 11 ms |

## Contract summary time per document

| Jobs | Count | Mean | Median | p95 | Max |
| --- | --- | --- | --- | --- | --- |
| contracts.summarize | 16 | 40 ms | 14 ms | 225 ms | 226 ms |

## Model usage and cost per document

| Document type | Documents | Calls per document | Tokens in / out per document | Cost per document (live calls) | Cost per document at live prices (recorded calls) |
| --- | --- | --- | --- | --- | --- |
| contract | 18 | 3.1 | 11,602 / 1,409 | $0.0000 | $0.0525 |
| invoice | 44 | 2.9 | 1,455 / 303 | $0.0000 | $0.0030 |

## Chat latency (measured now, through the API)

| Measure | Questions | Mean | Median | p95 | Max |
| --- | --- | --- | --- | --- | --- |
| Time to first streamed event | 6 | 5 ms | 5 ms | 7 ms | 7 ms |
| Time to complete answer | 6 | 47 ms | 26 ms | 149 ms | 149 ms |

| Question | First event | Complete | Answer |
| --- | --- | --- | --- |
| How much notice is needed to stop the Cloud CRM subscription from renewing? | 7 ms | 38 ms | answered |
| What is the annual fee in the Cloud CRM Subscription Agreement? | 5 ms | 26 ms | answered |
| What annual fee does Amendment No. 1 to the Cloud CRM agreement set? | 5 ms | 25 ms | answered |
| Until when does Amendment No. 2 extend the CRM agreement? | 5 ms | 21 ms | answered |
| What service availability does Brightwave promise each calendar month? | 4 ms | 149 ms | answered |
| By how much can Brightwave increase the CRM fees each year? | 5 ms | 21 ms | answered |

Target from the plan (Phase 5 acceptance): chat answers finish in under 10 seconds at
p95 on the sample set. With recorded responses this measures LedgerLens itself;
measure again with a live key to include Claude.
