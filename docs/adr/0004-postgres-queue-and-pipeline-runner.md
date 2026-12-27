# ADR 0004: Postgres queue, outbox, pipeline runner and advisory-lock scheduler

- Status: Accepted
- Date: 2026-12-28

## Context

Document processing is a multi-step pipeline (scan, dedupe, normalise, extract text, sections, classify, extract fields, verify, link, persist, chunk, embed, summarise). Alerts and exports run on schedules. The original plan swapped in Step Functions, SQS and EventBridge on AWS. Volumes are small (thousands of documents, not millions), and we want one system of record with transactional guarantees.

## Decision

- Jobs live in a Postgres `jobs` table. Workers claim work with `SELECT ... FOR UPDATE SKIP LOCKED`, ordered by priority and `run_after`.
- Each job has an idempotency key; pipeline steps use `(file_sha256, step_name, step_version)`. Completed steps are skipped on retry.
- Failures retry with exponential backoff and full jitter up to a per-type limit, then move to a dead-letter state visible in admin.
- Domain events are written to an `outbox` table in the same transaction as the change; a relay turns them into jobs.
- The pipeline runner is in-process in the worker. It stores each step's status, input and output references and timings, so a single step can be retried.
- The scheduler runs inside the worker. Each schedule takes a Postgres advisory lock so only one worker runs it, records the window it covered, and catches up on missed windows after downtime.
- Step Functions, SQS and EventBridge are not planned. The AWS phase runs the same worker on Fargate against Aurora.

## Consequences

- No extra infrastructure locally or in AWS; jobs and data commit together.
- Throughput is bounded by Postgres, which is ample at this scale. Queue depth and age are exported as metrics.
- We own retry, dead-letter and scheduling code, covered by tests with freezegun.
