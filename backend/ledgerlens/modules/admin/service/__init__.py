"""Administration service.

- Users and roles: users are created at first sign-in from the IdP; their roles come from IdP
  groups (`source = idp`). An Admin can add local overrides (`source = local`) and revoke them;
  both are audited. IdP grants can only be changed in the IdP.
- Audit and access logs, jobs and LLM usage are read models for the Admin pages.
- Retention: at most RETENTION_MAX_RULES rules, one per document type. The retention job
  archives documents older than the rule (and the contract, invoice and search rows read from
  them), with one audit row per archived document. Nothing is deleted: rows get `archived_at`
  and the stored file stays in the object store.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, RowMapping

from ledgerlens.core import jobs
from ledgerlens.core.audit import write_audit
from ledgerlens.core.authz import register_permission
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.errors import AppError, Conflict, NotFound, ValidationProblem
from ledgerlens.core.logging import get_logger
from ledgerlens.core.time import Clock, system_clock
from ledgerlens.core.web import UnitOfWork, check_if_match, make_etag
from ledgerlens.modules.admin import repository as repo
from ledgerlens.modules.admin.domain import (
    RETENTION_DOCUMENT_TYPES,
    GrantProblem,
    check_grant,
    check_retention_rule,
)
from ledgerlens.modules.contracts import service as contracts_service
from ledgerlens.modules.documents import service as documents_service
from ledgerlens.modules.invoices import service as invoices_service
from ledgerlens.modules.search import service as search_service

log = get_logger("admin.service")

register_permission("users:manage", "See users and add or revoke local role overrides", ["Admin"])
register_permission("retention:manage", "Manage retention rules and run retention", ["Admin"])
register_permission("usage:read", "See LLM usage and spend", ["Admin"])

RETENTION_JOB_TYPE = "admin.retention"
RETENTION_BATCH = 100


# --------------------------------------------------------------------------- users and roles


def list_users(
    conn: Connection, *, q: str | None, role: str | None, limit: int = 200
) -> list[RowMapping]:
    return repo.list_users(conn, q=q.strip() if q else None, role=role, limit=limit)


def get_user(conn: Connection, user_id: uuid.UUID) -> RowMapping:
    row = repo.get_user(conn, user_id)
    if row is None:
        raise NotFound(code="user.not_found")
    return row


def grant_history(conn: Connection, user_id: uuid.UUID) -> list[RowMapping]:
    get_user(conn, user_id)
    return repo.grant_history(conn, user_id)


def list_departments(conn: Connection) -> list[RowMapping]:
    return repo.list_departments(conn)


def grant_local_role(
    uow: UnitOfWork,
    user_id: uuid.UUID,
    *,
    role: str,
    department_id: uuid.UUID | None,
    reason: str,
    all_department_roles: frozenset[str],
    clock: Clock = system_clock,
) -> uuid.UUID:
    get_user(uow.conn, user_id)
    problems = check_grant(role, department_id, all_department_roles)
    if department_id is not None and not repo.department_exists(uow.conn, department_id):
        problems.append(GrantProblem("/departmentId", "Choose an existing department."))
    if problems:
        raise ValidationProblem(
            [{"pointer": p.pointer, "detail": p.detail} for p in problems],
            detail="The role grant is not valid.",
        )
    grant_id = repo.insert_local_grant(
        uow.conn, user_id, role, department_id, uow.actor_id, clock.now()
    )
    if grant_id is None:
        raise Conflict(
            "The user already has this role for this department.", code="user_role.exists"
        )
    uow.audit(
        "user_role.granted",
        "user",
        user_id,
        department_id=department_id,
        after={
            "grantId": str(grant_id),
            "role": role,
            "departmentId": department_id,
            "source": "local",
            "reason": reason,
        },
    )
    return grant_id


def revoke_local_role(
    uow: UnitOfWork,
    user_id: uuid.UUID,
    grant_id: uuid.UUID,
    *,
    reason: str | None,
    clock: Clock = system_clock,
) -> None:
    grant = repo.get_grant(uow.conn, user_id, grant_id)
    if grant is None or grant["revoked_at"] is not None:
        raise NotFound(code="user_role.not_found")
    if grant["source"] != "local":
        raise AppError(
            "This role comes from an identity provider group. Change the group in the IdP.",
            status=409,
            code="user_role.managed_by_idp",
            title="Managed by the identity provider",
        )
    if user_id == uow.principal.user_id and grant["role"] == "Admin":
        raise AppError(
            "You cannot remove your own Admin role.",
            status=409,
            code="user_role.self_admin",
            title="Cannot remove your own Admin role",
        )
    repo.revoke_grant(uow.conn, grant_id, uow.actor_id, clock.now())
    uow.audit(
        "user_role.revoked",
        "user",
        user_id,
        department_id=grant["department_id"],
        before={
            "grantId": str(grant_id),
            "role": grant["role"],
            "departmentId": grant["department_id"],
            "source": "local",
        },
        after={"reason": reason} if reason else None,
    )


# --------------------------------------------------------------------------- logs and jobs


def list_audit(conn: Connection, **filters: Any) -> list[RowMapping]:
    return repo.list_audit(conn, **filters)


def list_access(conn: Connection, **filters: Any) -> list[RowMapping]:
    return repo.list_access(conn, **filters)


def filter_values(conn: Connection, table: str, column: str) -> list[str]:
    return repo.distinct_values(conn, table, column)


def list_jobs(
    conn: Connection,
    *,
    status: str | None,
    job_type: str | None,
    position: tuple[str, uuid.UUID] | None,
    limit: int,
) -> list[RowMapping]:
    return repo.list_jobs(conn, status=status, job_type=job_type, position=position, limit=limit)


def job_counts(conn: Connection) -> dict[str, int]:
    return repo.job_counts(conn)


# --------------------------------------------------------------------------- LLM usage


@dataclass(frozen=True)
class Usage:
    since: datetime
    totals: RowMapping
    by_day: list[RowMapping]
    by_prompt: list[RowMapping]
    spent_today: Decimal


def llm_usage(conn: Connection, *, days: int, clock: Clock = system_clock) -> Usage:
    now = clock.now()
    since = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return Usage(
        since=since,
        totals=repo.usage_totals(conn, since),
        by_day=repo.usage_by_day(conn, since),
        by_prompt=repo.usage_by_prompt(conn, since),
        spent_today=Decimal(str(repo.spend_since(conn, today))),
    )


# --------------------------------------------------------------------------- retention rules


def rule_etag(row: RowMapping) -> str:
    return make_etag(row["id"], row["row_version"])


def list_rules(conn: Connection, *, clock: Clock = system_clock) -> list[tuple[RowMapping, int]]:
    """Rules with the number of documents they would archive now."""
    now = clock.now()
    return [
        (
            rule,
            documents_service.count_retention_candidates(
                conn, rule["document_type"], now - timedelta(days=rule["retain_days"])
            ),
        )
        for rule in repo.list_rules(conn)
    ]


def get_rule(conn: Connection, rule_id: uuid.UUID) -> RowMapping:
    row = repo.get_rule(conn, rule_id)
    if row is None:
        raise NotFound(code="retention_rule.not_found")
    return row


def _validate_rule(document_type: str, retain_days: int) -> None:
    problems = check_retention_rule(document_type, retain_days)
    if problems:
        raise ValidationProblem(
            [{"pointer": p.pointer, "detail": p.detail} for p in problems],
            detail="The retention rule is not valid.",
        )


def create_rule(
    uow: UnitOfWork,
    *,
    document_type: str,
    retain_days: int,
    enabled: bool,
    description: str,
    max_rules: int,
    clock: Clock = system_clock,
) -> RowMapping:
    _validate_rule(document_type, retain_days)
    repo.lock_rules(uow.conn)
    if repo.count_rules(uow.conn) >= max_rules:
        raise AppError(
            f"There can be at most {max_rules} retention rules.",
            status=409,
            code="retention_rule.limit_reached",
            title="Too many retention rules",
        )
    if repo.rule_for_type(uow.conn, document_type) is not None:
        raise Conflict(
            "There is already a rule for this document type; edit it instead.",
            code="retention_rule.exists",
        )
    values = {
        "document_type": document_type,
        "retain_days": retain_days,
        "enabled": enabled,
        "description": description,
    }
    rule_id = repo.insert_rule(uow.conn, values, uow.actor_id, clock.now())
    uow.audit("retention_rule.created", "retention_rule", rule_id, after=values)
    return get_rule(uow.conn, rule_id)


def update_rule(
    uow: UnitOfWork,
    rule_id: uuid.UUID,
    *,
    if_match: str | None,
    retain_days: int,
    enabled: bool,
    description: str,
    clock: Clock = system_clock,
) -> RowMapping:
    row = repo.get_rule(uow.conn, rule_id, lock=True)
    if row is None:
        raise NotFound(code="retention_rule.not_found")
    check_if_match(if_match, rule_etag(row))
    _validate_rule(row["document_type"], retain_days)
    values = {"retain_days": retain_days, "enabled": enabled, "description": description}
    changed = {k: v for k, v in values.items() if row[k] != v}
    if changed:
        repo.update_rule(uow.conn, rule_id, changed, uow.actor_id, clock.now())
        uow.audit(
            "retention_rule.updated",
            "retention_rule",
            rule_id,
            before={k: row[k] for k in changed},
            after=changed,
        )
    return get_rule(uow.conn, rule_id)


def archive_rule(
    uow: UnitOfWork, rule_id: uuid.UUID, *, if_match: str | None, clock: Clock = system_clock
) -> None:
    row = repo.get_rule(uow.conn, rule_id, lock=True)
    if row is None:
        raise NotFound(code="retention_rule.not_found")
    check_if_match(if_match, rule_etag(row))
    repo.archive_rule(uow.conn, rule_id, uow.actor_id, clock.now())
    uow.audit(
        "retention_rule.archived",
        "retention_rule",
        rule_id,
        before={"documentType": row["document_type"], "retainDays": row["retain_days"]},
    )


def request_retention_run(uow: UnitOfWork, *, clock: Clock = system_clock) -> uuid.UUID:
    now = clock.now()
    job_id = jobs.enqueue(
        uow.conn,
        RETENTION_JOB_TYPE,
        payload={"trigger": "manual"},
        idempotency_key=f"{RETENTION_JOB_TYPE}:manual:{now.replace(second=0, microsecond=0)}",
        requested_by=uow.actor_id,
        max_attempts=3,
        clock=clock,
    )
    uow.audit("retention.run_requested", "retention_run", job_id)
    return job_id


@dataclass(frozen=True)
class RetentionResult:
    rules: int
    archived: int
    by_type: dict[str, int]


def run_retention(
    db: Database,
    *,
    clock: Clock = system_clock,
    actor: uuid.UUID | None = None,
    department_ids: list[uuid.UUID] | None = None,
) -> RetentionResult:
    """Archive every document older than its type's enabled rule. One audit row per document;
    each batch is one transaction, so a crash keeps what was done and the next run continues.
    `department_ids` limits the run (tests)."""
    now = clock.now()
    with db.transaction(DbContext.system()) as conn:
        rules = repo.list_rules(conn, enabled_only=True)
    by_type: dict[str, int] = dict.fromkeys(RETENTION_DOCUMENT_TYPES, 0)
    total = 0
    for rule in rules:
        cutoff = now - timedelta(days=rule["retain_days"])
        while True:
            with db.transaction(DbContext.system()) as conn:
                batch = documents_service.retention_candidates(
                    conn, rule["document_type"], cutoff, RETENTION_BATCH, department_ids
                )
                for doc in batch:
                    if not documents_service.archive_document(
                        conn, doc["id"], reason="retention", retention_rule_id=rule["id"], now=now
                    ):
                        continue
                    contracts = contracts_service.archive_for_document(conn, doc["id"], now)
                    invoices = invoices_service.archive_for_document(conn, doc["id"], now)
                    search_service.archive_index_for(conn, doc["id"], now)
                    write_audit(
                        conn,
                        actor_user_id=actor,
                        action="document.archived_by_retention",
                        entity_type="document",
                        entity_id=doc["id"],
                        department_id=doc["department_id"],
                        after={
                            "ruleId": str(rule["id"]),
                            "documentType": rule["document_type"],
                            "retainDays": rule["retain_days"],
                            "uploadedAt": doc["created_at"],
                            "contractFamilies": [str(c) for c in contracts],
                            "invoices": [str(i) for i in invoices],
                        },
                        occurred_at=now,
                    )
                    by_type[rule["document_type"]] += 1
                    total += 1
            if len(batch) < RETENTION_BATCH:
                break
    with db.transaction(DbContext.system()) as conn:
        write_audit(
            conn,
            actor_user_id=actor,
            action="retention.run_completed",
            entity_type="retention_run",
            after={"rules": len(rules), "archived": total, "byType": by_type},
        )
    log.info("retention_run_completed", rules=len(rules), archived=total)
    return RetentionResult(len(rules), total, by_type)


def ensure_default_rules(conn: Connection, *, clock: Clock = system_clock) -> int:
    """Seed: keep contracts ten years and invoices seven years after upload."""
    created = 0
    defaults = (
        ("contract", 3650, "Contracts are kept ten years after upload."),
        ("invoice", 2555, "Invoices are kept seven years (statutory period)."),
    )
    for document_type, days, description in defaults:
        if repo.rule_for_type(conn, document_type) is not None:
            continue
        values = {
            "document_type": document_type,
            "retain_days": days,
            "enabled": True,
            "description": description,
        }
        rule_id = repo.insert_rule(conn, values, None, clock.now())
        write_audit(
            conn,
            actor_user_id=None,
            action="retention_rule.created",
            entity_type="retention_rule",
            entity_id=rule_id,
            after=values,
        )
        created += 1
    return created


__all__ = [
    "RETENTION_JOB_TYPE",
    "RetentionResult",
    "Usage",
    "archive_rule",
    "create_rule",
    "ensure_default_rules",
    "filter_values",
    "get_rule",
    "get_user",
    "grant_history",
    "grant_local_role",
    "job_counts",
    "list_access",
    "list_audit",
    "list_departments",
    "list_jobs",
    "list_rules",
    "list_users",
    "llm_usage",
    "request_retention_run",
    "revoke_local_role",
    "rule_etag",
    "run_retention",
    "update_rule",
]
