"""Administration API (Admin only): users and local role overrides, group mappings, audit and
access logs, jobs, LLM usage and retention rules."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy import RowMapping

from ledgerlens.core.auth.mapping import GroupMapping
from ledgerlens.core.authz import require_permission
from ledgerlens.core.time import system_clock
from ledgerlens.core.web import (
    MAX_PAGE_LIMIT,
    ApiModel,
    UoW,
    decode_position,
    encode_position,
)
from ledgerlens.modules.admin import service as admin

router = APIRouter(prefix="/api/v1", tags=["admin"])

Role = Literal["Admin", "Owner", "Finance", "Viewer"]
JobStatus = Literal["queued", "running", "succeeded", "dead", "cancelled"]
RetentionDocumentType = Literal["contract", "invoice", "purchase_order", "other"]


# --------------------------------------------------------------------------- users


class RoleGrantOut(ApiModel):
    id: uuid.UUID
    role: Role
    department_id: uuid.UUID | None
    department_code: str | None
    department_name: str | None
    source: Literal["idp", "local"]
    granted_at: datetime


class UserOut(ApiModel):
    id: uuid.UUID
    subject: str
    email: str
    display_name: str
    last_login_at: datetime | None
    created_at: datetime
    grants: list[RoleGrantOut]


class UserList(ApiModel):
    items: list[UserOut]


class GrantHistoryOut(ApiModel):
    id: uuid.UUID
    role: Role
    department_id: uuid.UUID | None
    department_code: str | None
    department_name: str | None
    source: Literal["idp", "local"]
    granted_at: datetime
    revoked_at: datetime | None


class UserDetail(UserOut):
    history: list[GrantHistoryOut]


class RoleGrantIn(ApiModel):
    role: Role
    department_id: uuid.UUID | None = None
    reason: str = Field(min_length=3, max_length=500, description="Why the override is needed")


class RoleGrantCreated(ApiModel):
    id: uuid.UUID


class GroupMappingOut(ApiModel):
    group: str
    role: Role
    department_code: str | None


class DepartmentOut(ApiModel):
    id: uuid.UUID
    code: str
    name: str


class GroupMappingList(ApiModel):
    all_department_roles: list[Role]
    items: list[GroupMappingOut]
    departments: list[DepartmentOut]


def _grant(g: dict[str, Any]) -> RoleGrantOut:
    return RoleGrantOut(
        id=g["id"],
        role=g["role"],
        department_id=g.get("departmentId"),
        department_code=g.get("departmentCode"),
        department_name=g.get("departmentName"),
        source=g["source"],
        granted_at=g["grantedAt"],
    )


def _user(row: RowMapping) -> dict[str, Any]:
    return {
        "id": row["id"],
        "subject": row["external_subject"],
        "email": row["email"],
        "display_name": row["display_name"],
        "last_login_at": row["last_login_at"],
        "created_at": row["created_at"],
        "grants": [_grant(g) for g in row["grants"]],
    }


@router.get(
    "/users",
    dependencies=[require_permission("users:manage")],
    summary="Users with their active roles (from IdP groups and local overrides)",
)
def list_users(
    uow: UoW,
    q: Annotated[str | None, Query(max_length=200)] = None,
    role: Role | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> UserList:
    rows = admin.list_users(uow.conn, q=q, role=role, limit=limit)
    return UserList(items=[UserOut(**_user(r)) for r in rows])


@router.get(
    "/users/{user_id}",
    dependencies=[require_permission("users:manage")],
    summary="One user with the full history of role grants",
)
def get_user(user_id: uuid.UUID, uow: UoW) -> UserDetail:
    row = admin.get_user(uow.conn, user_id)
    history = admin.grant_history(uow.conn, user_id)
    return UserDetail(
        **_user(row),
        history=[
            GrantHistoryOut(
                id=h["id"],
                role=h["role"],
                department_id=h["department_id"],
                department_code=h["department_code"],
                department_name=h["department_name"],
                source=h["source"],
                granted_at=h["granted_at"],
                revoked_at=h["revoked_at"],
            )
            for h in history
        ],
    )


@router.post(
    "/users/{user_id}/role-grants",
    status_code=201,
    dependencies=[require_permission("users:manage")],
    summary="Add a local role override (audited; takes effect at the user's next request)",
)
def grant_role(
    user_id: uuid.UUID, body: RoleGrantIn, request: Request, uow: UoW
) -> RoleGrantCreated:
    mapping: GroupMapping = request.app.state.authenticator.mapping
    grant_id = admin.grant_local_role(
        uow,
        user_id,
        role=body.role,
        department_id=body.department_id,
        reason=body.reason.strip(),
        all_department_roles=mapping.all_department_roles,
    )
    request.app.state.authenticator.clear_cache()
    return RoleGrantCreated(id=grant_id)


@router.delete(
    "/users/{user_id}/role-grants/{grant_id}",
    status_code=204,
    dependencies=[require_permission("users:manage")],
    summary="Revoke a local role override (IdP grants change in the IdP; nothing is deleted)",
)
def revoke_role(
    user_id: uuid.UUID,
    grant_id: uuid.UUID,
    request: Request,
    uow: UoW,
    reason: Annotated[str | None, Query(max_length=500)] = None,
) -> Response:
    admin.revoke_local_role(uow, user_id, grant_id, reason=reason)
    request.app.state.authenticator.clear_cache()
    return Response(status_code=204)


@router.get(
    "/group-mappings",
    dependencies=[require_permission("users:manage")],
    summary="IdP groups and the role and department each one grants",
)
def group_mappings(request: Request, uow: UoW) -> GroupMappingList:
    mapping: GroupMapping = request.app.state.authenticator.mapping
    return GroupMappingList(
        all_department_roles=sorted(mapping.all_department_roles),
        items=[
            GroupMappingOut(group=name, role=grant.role, department_code=grant.department)
            for name, grant in sorted(mapping.groups.items())
        ],
        departments=[
            DepartmentOut(id=d["id"], code=d["code"], name=d["name"])
            for d in admin.list_departments(uow.conn)
        ],
    )


# --------------------------------------------------------------------------- logs


class AuditEntryOut(ApiModel):
    id: uuid.UUID
    occurred_at: datetime
    actor_user_id: uuid.UUID | None
    actor_name: str | None
    actor_email: str | None
    action: str
    entity_type: str
    entity_id: str | None
    department_id: uuid.UUID | None
    department_name: str | None
    before: Any = None
    after: Any = None
    request_id: str | None
    trace_id: str | None


class AuditPage(ApiModel):
    items: list[AuditEntryOut]
    next_cursor: str | None


class AccessEntryOut(ApiModel):
    id: uuid.UUID
    occurred_at: datetime
    user_id: uuid.UUID | None
    user_name: str | None
    user_email: str | None
    action: str
    resource_type: str
    resource_id: str | None
    department_id: uuid.UUID | None
    department_name: str | None
    request_id: str | None
    details: dict[str, Any]


class AccessPage(ApiModel):
    items: list[AccessEntryOut]
    next_cursor: str | None


class LogFilters(ApiModel):
    actions: list[str]
    types: list[str]


def _next(rows: list[RowMapping], limit: int, key: str = "occurred_at") -> str | None:
    if len(rows) <= limit:
        return None
    last = rows[limit - 1]
    return encode_position((last[key].isoformat(), last["id"]))


def _to_datetime(value: date | None, *, end: bool = False) -> datetime | None:
    if value is None:
        return None
    moment = datetime.combine(value, time.min, tzinfo=UTC)
    return moment + timedelta(days=1) if end else moment


@router.get(
    "/audit-log",
    dependencies=[require_permission("audit:read")],
    summary="Audit log (every change), newest first, with filters",
)
def audit_log(
    uow: UoW,
    actor_id: Annotated[uuid.UUID | None, Query(alias="actorId")] = None,
    action: Annotated[str | None, Query(max_length=100, description="Action prefix")] = None,
    entity_type: Annotated[str | None, Query(alias="entityType", max_length=100)] = None,
    entity_id: Annotated[str | None, Query(alias="entityId", max_length=200)] = None,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    date_from: Annotated[date | None, Query(alias="dateFrom")] = None,
    date_to: Annotated[date | None, Query(alias="dateTo", description="Inclusive")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> AuditPage:
    rows = admin.list_audit(
        uow.conn,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        department_id=department_id,
        occurred_from=_to_datetime(date_from),
        occurred_to=_to_datetime(date_to, end=True),
        position=decode_position(cursor),
        limit=limit,
    )
    uow.access("audit_log.viewed", "audit_log", details={"results": min(len(rows), limit)})
    return AuditPage(
        items=[
            AuditEntryOut(
                id=r["id"],
                occurred_at=r["occurred_at"],
                actor_user_id=r["actor_user_id"],
                actor_name=r["actor_name"],
                actor_email=r["actor_email"],
                action=r["action"],
                entity_type=r["entity_type"],
                entity_id=r["entity_id"],
                department_id=r["department_id"],
                department_name=r["department_name"],
                before=r["before"],
                after=r["after"],
                request_id=r["request_id"],
                trace_id=r["trace_id"],
            )
            for r in rows[:limit]
        ],
        next_cursor=_next(rows, limit),
    )


@router.get(
    "/audit-log/filters",
    dependencies=[require_permission("audit:read")],
    summary="Actions and entity types that appear in the audit log",
)
def audit_filters(uow: UoW) -> LogFilters:
    return LogFilters(
        actions=admin.filter_values(uow.conn, "audit_log", "action"),
        types=admin.filter_values(uow.conn, "audit_log", "entity_type"),
    )


@router.get(
    "/access-log",
    dependencies=[require_permission("audit:read")],
    summary="Access log (who opened which document, search and chat sources), newest first",
)
def access_log(
    uow: UoW,
    user_id: Annotated[uuid.UUID | None, Query(alias="userId")] = None,
    action: Annotated[str | None, Query(max_length=100, description="Action prefix")] = None,
    resource_type: Annotated[str | None, Query(alias="resourceType", max_length=100)] = None,
    resource_id: Annotated[str | None, Query(alias="resourceId", max_length=200)] = None,
    department_id: Annotated[uuid.UUID | None, Query(alias="departmentId")] = None,
    date_from: Annotated[date | None, Query(alias="dateFrom")] = None,
    date_to: Annotated[date | None, Query(alias="dateTo", description="Inclusive")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> AccessPage:
    rows = admin.list_access(
        uow.conn,
        user_id=user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        department_id=department_id,
        occurred_from=_to_datetime(date_from),
        occurred_to=_to_datetime(date_to, end=True),
        position=decode_position(cursor),
        limit=limit,
    )
    uow.access("access_log.viewed", "access_log", details={"results": min(len(rows), limit)})
    return AccessPage(
        items=[
            AccessEntryOut(
                id=r["id"],
                occurred_at=r["occurred_at"],
                user_id=r["user_id"],
                user_name=r["user_name"],
                user_email=r["user_email"],
                action=r["action"],
                resource_type=r["resource_type"],
                resource_id=r["resource_id"],
                department_id=r["department_id"],
                department_name=r["department_name"],
                request_id=r["request_id"],
                details=r["details"] or {},
            )
            for r in rows[:limit]
        ],
        next_cursor=_next(rows, limit),
    )


@router.get(
    "/access-log/filters",
    dependencies=[require_permission("audit:read")],
    summary="Actions and resource types that appear in the access log",
)
def access_filters(uow: UoW) -> LogFilters:
    return LogFilters(
        actions=admin.filter_values(uow.conn, "access_log", "action"),
        types=admin.filter_values(uow.conn, "access_log", "resource_type"),
    )


# --------------------------------------------------------------------------- jobs


class JobSummaryOut(ApiModel):
    id: uuid.UUID
    job_type: str
    status: JobStatus
    priority: int
    attempts: int
    max_attempts: int
    next_run_at: datetime
    progress_message: str
    last_error: str | None
    dead_letter_reason: str | None
    requested_by: uuid.UUID | None
    requested_by_name: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobPage(ApiModel):
    items: list[JobSummaryOut]
    next_cursor: str | None
    counts: dict[str, int]
    job_types: list[str]


@router.get(
    "/jobs",
    dependencies=[require_permission("jobs:manage")],
    summary="All jobs with status, retries and dead-letter reasons, newest first",
)
def list_jobs(
    uow: UoW,
    status: JobStatus | None = None,
    job_type: Annotated[str | None, Query(alias="jobType", max_length=100)] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_LIMIT)] = 50,
) -> JobPage:
    rows = admin.list_jobs(
        uow.conn,
        status=status,
        job_type=job_type,
        position=decode_position(cursor),
        limit=limit,
    )
    return JobPage(
        items=[
            JobSummaryOut(
                id=r["id"],
                job_type=r["job_type"],
                status=r["status"],
                priority=r["priority"],
                attempts=r["attempts"],
                max_attempts=r["max_attempts"],
                next_run_at=r["next_run_at"],
                progress_message=str((r["progress"] or {}).get("message", "")),
                last_error=r["last_error"],
                dead_letter_reason=r["dead_letter_reason"],
                requested_by=r["requested_by"],
                requested_by_name=r["requested_by_name"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
                started_at=r["started_at"],
                finished_at=r["finished_at"],
            )
            for r in rows[:limit]
        ],
        next_cursor=_next(rows, limit, "created_at"),
        counts=admin.job_counts(uow.conn),
        job_types=admin.filter_values(uow.conn, "jobs", "job_type"),
    )


# --------------------------------------------------------------------------- LLM usage


class UsageTotals(ApiModel):
    calls: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_usd: str
    avg_latency_ms: int
    errors: int


class UsageDay(ApiModel):
    day: date
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: str


class UsagePrompt(ApiModel):
    prompt_name: str
    prompt_version: str
    model_id: str
    provider: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: str
    avg_latency_ms: int
    errors: int


class UsageOut(ApiModel):
    provider: str = Field(description="anthropic (live), recorded or fake")
    since: datetime
    days: int
    daily_spend_cap_usd: str
    spent_today_usd: str
    totals: UsageTotals
    by_day: list[UsageDay]
    by_prompt: list[UsagePrompt]


def _usd(value: Any) -> str:
    return str(Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


@router.get(
    "/llm-usage",
    dependencies=[require_permission("usage:read")],
    summary="Model calls, tokens and spend by day and by prompt",
)
def llm_usage(
    request: Request,
    uow: UoW,
    days: Annotated[int, Query(ge=1, le=366)] = 30,
) -> UsageOut:
    settings = request.app.state.settings
    usage = admin.llm_usage(uow.conn, days=days)
    t = usage.totals
    return UsageOut(
        provider=settings.effective_model_provider,
        since=usage.since,
        days=days,
        daily_spend_cap_usd=_usd(settings.llm_daily_spend_cap),
        spent_today_usd=_usd(usage.spent_today),
        totals=UsageTotals(
            calls=t["calls"],
            input_tokens=t["input_tokens"],
            output_tokens=t["output_tokens"],
            cache_read_tokens=t["cache_read_tokens"],
            cache_write_tokens=t["cache_write_tokens"],
            cost_usd=_usd(t["cost"]),
            avg_latency_ms=round(float(t["avg_latency_ms"])),
            errors=t["errors"],
        ),
        by_day=[
            UsageDay(
                day=d["day"],
                calls=d["calls"],
                input_tokens=d["input_tokens"],
                output_tokens=d["output_tokens"],
                cost_usd=_usd(d["cost"]),
            )
            for d in usage.by_day
        ],
        by_prompt=[
            UsagePrompt(
                prompt_name=p["prompt_name"],
                prompt_version=p["prompt_version"],
                model_id=p["model_id"],
                provider=p["provider"],
                calls=p["calls"],
                input_tokens=p["input_tokens"],
                output_tokens=p["output_tokens"],
                cost_usd=_usd(p["cost"]),
                avg_latency_ms=round(float(p["avg_latency_ms"])),
                errors=p["errors"],
            )
            for p in usage.by_prompt
        ],
    )


# --------------------------------------------------------------------------- retention


class RetentionRuleOut(ApiModel):
    id: uuid.UUID
    document_type: RetentionDocumentType
    retain_days: int
    enabled: bool
    description: str
    eligible_now: int = Field(description="Documents the rule would archive if it ran now")
    created_at: datetime
    updated_at: datetime
    etag: str


class RetentionRuleList(ApiModel):
    items: list[RetentionRuleOut]
    max_rules: int
    document_types: list[RetentionDocumentType]


class RetentionRuleIn(ApiModel):
    document_type: RetentionDocumentType
    retain_days: int = Field(ge=1, le=36500)
    enabled: bool = True
    description: str = Field(default="", max_length=500)


class RetentionRuleUpdate(ApiModel):
    retain_days: int = Field(ge=1, le=36500)
    enabled: bool
    description: str = Field(default="", max_length=500)


class RetentionRunAccepted(ApiModel):
    job_id: uuid.UUID


def _rule(row: RowMapping, eligible: int) -> RetentionRuleOut:
    return RetentionRuleOut(
        id=row["id"],
        document_type=row["document_type"],
        retain_days=row["retain_days"],
        enabled=row["enabled"],
        description=row["description"],
        eligible_now=eligible,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        etag=admin.rule_etag(row),
    )


@router.get(
    "/retention-rules",
    dependencies=[require_permission("retention:manage")],
    summary="Retention rules (one per document type) with what each would archive now",
)
def list_retention_rules(request: Request, uow: UoW) -> RetentionRuleList:
    return RetentionRuleList(
        items=[_rule(r, n) for r, n in admin.list_rules(uow.conn)],
        max_rules=request.app.state.settings.retention_max_rules,
        document_types=["contract", "invoice", "purchase_order", "other"],
    )


@router.post(
    "/retention-rules",
    status_code=201,
    dependencies=[require_permission("retention:manage")],
    summary="Add a retention rule",
)
def create_retention_rule(
    body: RetentionRuleIn, request: Request, uow: UoW, response: Response
) -> RetentionRuleOut:
    row = admin.create_rule(
        uow,
        document_type=body.document_type,
        retain_days=body.retain_days,
        enabled=body.enabled,
        description=body.description.strip(),
        max_rules=request.app.state.settings.retention_max_rules,
    )
    response.headers["ETag"] = admin.rule_etag(row)
    return _rule(row, 0)


@router.put(
    "/retention-rules/{rule_id}",
    dependencies=[require_permission("retention:manage")],
    summary="Change a retention rule (If-Match required)",
)
def update_retention_rule(
    rule_id: uuid.UUID,
    body: RetentionRuleUpdate,
    uow: UoW,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> RetentionRuleOut:
    row = admin.update_rule(
        uow,
        rule_id,
        if_match=if_match,
        retain_days=body.retain_days,
        enabled=body.enabled,
        description=body.description.strip(),
    )
    response.headers["ETag"] = admin.rule_etag(row)
    return _rule(row, 0)


@router.delete(
    "/retention-rules/{rule_id}",
    status_code=204,
    dependencies=[require_permission("retention:manage")],
    summary="Archive a retention rule (If-Match required; nothing is deleted)",
)
def archive_retention_rule(
    rule_id: uuid.UUID,
    uow: UoW,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Response:
    admin.archive_rule(uow, rule_id, if_match=if_match)
    return Response(status_code=204)


@router.post(
    "/retention-runs",
    status_code=202,
    dependencies=[require_permission("retention:manage")],
    summary="Run retention now (it also runs every day); archives, never deletes",
)
def run_retention(uow: UoW, response: Response) -> RetentionRunAccepted:
    job_id = admin.request_retention_run(uow, clock=system_clock)
    response.headers["Location"] = f"/api/v1/jobs/{job_id}"
    return RetentionRunAccepted(job_id=job_id)
