"""Admin API: connectors, users and local role overrides, audit and access logs, jobs, LLM
usage, retention rules and the retention job, and the monthly burn CSV export."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from ledgerlens.core import jobs
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.errors import AppError
from ledgerlens.core.storage import build_object_store
from ledgerlens.core.time import ManualClock
from ledgerlens.core.web import UnitOfWork
from ledgerlens.modules.admin import service as admin
from ledgerlens.modules.allocations import service as allocations
from ledgerlens.modules.connectors import service as connectors
from ledgerlens.modules.documents import service as documents
from tests.conftest import sample_bytes
from tests.finance import department_code, import_budget, seed_vendor_master, upload_invoice

pytestmark = pytest.mark.integration

Headers = dict[str, dict[str, str]]


def _me(client: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    response = client.get("/api/v1/me", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _user_id(client: TestClient, headers: Headers, login: str) -> str:
    users = client.get("/api/v1/users", headers=headers["admin"], params={"q": login}).json()
    return str(next(u["id"] for u in users["items"] if u["subject"].endswith(login)))


# --------------------------------------------------------------------------- connectors


def test_connectors_list_patch_and_manual_sync(
    client: TestClient, auth_headers: Headers, app_db: Database
) -> None:
    with app_db.transaction(DbContext.system()) as conn:
        connectors.ensure_default_connectors(conn)
    listed = client.get("/api/v1/connectors", headers=auth_headers["admin"])
    assert listed.status_code == 200, listed.text
    items = {c["kind"]: c for c in listed.json()["items"]}
    assert {"drop_folder", "sharepoint", "mailbox", "manageengine", "ppm"} <= set(items)
    ppm = items["ppm"]
    assert ppm["departmentId"] is None

    missing = client.patch(
        f"/api/v1/connectors/{ppm['id']}", headers=auth_headers["admin"], json={"enabled": False}
    )
    assert missing.status_code == 428
    disabled = client.patch(
        f"/api/v1/connectors/{ppm['id']}",
        headers={**auth_headers["admin"], "If-Match": ppm["etag"]},
        json={"enabled": False, "syncIntervalMinutes": 120},
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["enabled"] is False
    refused = client.post(f"/api/v1/connectors/{ppm['id']}/syncs", headers=auth_headers["admin"])
    assert refused.status_code == 409
    assert refused.json()["code"] == "connector.disabled"
    enabled = client.patch(
        f"/api/v1/connectors/{ppm['id']}",
        headers={**auth_headers["admin"], "If-Match": disabled.json()["etag"]},
        json={"enabled": True},
    )
    assert enabled.status_code == 200

    started = client.post(f"/api/v1/connectors/{ppm['id']}/syncs", headers=auth_headers["admin"])
    assert started.status_code == 202, started.text
    again = client.post(f"/api/v1/connectors/{ppm['id']}/syncs", headers=auth_headers["admin"])
    assert again.json()["jobId"] == started.json()["jobId"]
    from tests.conftest import process_job

    assert process_job(app_db, make_settings_for(client), uuid.UUID(started.json()["jobId"])) == (
        "succeeded"
    )
    runs = client.get(f"/api/v1/connectors/{ppm['id']}/runs", headers=auth_headers["admin"])
    assert runs.json()["items"][0]["status"] == "succeeded"
    page = client.get(
        f"/api/v1/connectors/{ppm['id']}/items",
        headers=auth_headers["admin"],
        params={"limit": 5},
    )
    assert page.status_code == 200
    assert len(page.json()["items"]) == 5
    assert page.json()["nextCursor"]
    nxt = client.get(
        f"/api/v1/connectors/{ppm['id']}/items",
        headers=auth_headers["admin"],
        params={"limit": 5, "cursor": page.json()["nextCursor"]},
    )
    first_ids = {i["id"] for i in page.json()["items"]}
    assert first_ids.isdisjoint({i["id"] for i in nxt.json()["items"]})
    projects = client.get("/api/v1/external-projects", headers=auth_headers["owner.it"])
    assert projects.status_code == 200
    assert projects.json()["items"]
    assert {p["departmentCode"] for p in projects.json()["items"]} == {"IT"}
    assert client.get("/api/v1/connectors", headers=auth_headers["finance"]).status_code == 403


def make_settings_for(client: TestClient) -> Settings:
    settings: Settings = client.app.state.settings  # type: ignore[attr-defined]
    return settings


# --------------------------------------------------------------------------- users and roles


def test_local_role_override_is_audited_and_changes_access(
    client: TestClient, auth_headers: Headers
) -> None:
    viewer_id = _user_id(client, auth_headers, "viewer.it")
    groups = client.get("/api/v1/group-mappings", headers=auth_headers["admin"]).json()
    ops = next(d for d in groups["departments"] if d["code"] == "OPS")
    assert any(g["group"] == "LL-Viewers-IT" for g in groups["items"])
    assert "OPS" not in [d["code"] for d in _me(client, auth_headers["viewer.it"])["departments"]]

    invalid = client.post(
        f"/api/v1/users/{viewer_id}/role-grants",
        headers=auth_headers["admin"],
        json={"role": "Viewer", "reason": "covering Ops"},
    )
    assert invalid.status_code == 422
    granted = client.post(
        f"/api/v1/users/{viewer_id}/role-grants",
        headers=auth_headers["admin"],
        json={"role": "Viewer", "departmentId": ops["id"], "reason": "Covering Ops in January"},
    )
    assert granted.status_code == 201, granted.text
    grant_id = granted.json()["id"]
    try:
        twice = client.post(
            f"/api/v1/users/{viewer_id}/role-grants",
            headers=auth_headers["admin"],
            json={"role": "Viewer", "departmentId": ops["id"], "reason": "again"},
        )
        assert twice.status_code == 409
        me = _me(client, auth_headers["viewer.it"])
        assert "OPS" in [d["code"] for d in me["departments"]]
        detail = client.get(f"/api/v1/users/{viewer_id}", headers=auth_headers["admin"]).json()
        sources = {(g["role"], g["departmentCode"], g["source"]) for g in detail["grants"]}
        assert ("Viewer", "OPS", "local") in sources
        assert ("Viewer", "IT", "idp") in sources
        idp_grant = next(g for g in detail["grants"] if g["source"] == "idp")
        managed = client.delete(
            f"/api/v1/users/{viewer_id}/role-grants/{idp_grant['id']}",
            headers=auth_headers["admin"],
        )
        assert managed.status_code == 409
        assert managed.json()["code"] == "user_role.managed_by_idp"
        audit = client.get(
            "/api/v1/audit-log",
            headers=auth_headers["admin"],
            params={"action": "user_role.", "entityId": viewer_id, "limit": 10},
        ).json()
        granted_rows = [a for a in audit["items"] if a["action"] == "user_role.granted"]
        assert granted_rows[0]["after"]["source"] == "local"
        assert granted_rows[0]["after"]["reason"] == "Covering Ops in January"
        assert granted_rows[0]["actorName"] == "Avery Admin"
    finally:
        revoked = client.delete(
            f"/api/v1/users/{viewer_id}/role-grants/{grant_id}",
            headers=auth_headers["admin"],
            params={"reason": "back from cover"},
        )
    assert revoked.status_code == 204
    assert "OPS" not in [d["code"] for d in _me(client, auth_headers["viewer.it"])["departments"]]
    history = client.get(f"/api/v1/users/{viewer_id}", headers=auth_headers["admin"]).json()
    assert any(h["id"] == grant_id and h["revokedAt"] for h in history["history"])
    gone = client.delete(
        f"/api/v1/users/{viewer_id}/role-grants/{grant_id}", headers=auth_headers["admin"]
    )
    assert gone.status_code == 404


def test_users_list_filters_by_role(client: TestClient, auth_headers: Headers) -> None:
    finance = client.get(
        "/api/v1/users", headers=auth_headers["admin"], params={"role": "Finance"}
    ).json()
    assert any(u["subject"].endswith("finance") for u in finance["items"])
    assert all(any(g["role"] == "Finance" for g in u["grants"]) for u in finance["items"])


# --------------------------------------------------------------------------- logs and jobs


def test_audit_and_access_logs_page_and_filter(client: TestClient, auth_headers: Headers) -> None:
    first = client.get("/api/v1/audit-log", headers=auth_headers["admin"], params={"limit": 3})
    assert first.status_code == 200, first.text
    body = first.json()
    assert len(body["items"]) == 3
    assert body["nextCursor"]
    second = client.get(
        "/api/v1/audit-log",
        headers=auth_headers["admin"],
        params={"limit": 3, "cursor": body["nextCursor"]},
    ).json()
    assert body["items"][-1]["occurredAt"] >= second["items"][0]["occurredAt"]
    today = datetime.now(UTC).date().isoformat()
    dated = client.get(
        "/api/v1/audit-log",
        headers=auth_headers["admin"],
        params={"dateFrom": today, "dateTo": today, "limit": 5},
    ).json()
    assert all(item["occurredAt"].startswith(today[:7]) for item in dated["items"])
    filters = client.get("/api/v1/audit-log/filters", headers=auth_headers["admin"]).json()
    assert filters["actions"]
    access = client.get(
        "/api/v1/access-log",
        headers=auth_headers["admin"],
        params={"action": "audit_log.viewed", "limit": 5},
    ).json()
    assert access["items"][0]["action"] == "audit_log.viewed"
    assert access["items"][0]["userName"] == "Avery Admin"
    assert client.get("/api/v1/access-log/filters", headers=auth_headers["admin"]).json()["types"]
    bad = client.get("/api/v1/audit-log", headers=auth_headers["admin"], params={"cursor": "x"})
    assert bad.status_code == 400


def test_jobs_page_shows_dead_letters_and_retries_them(
    client: TestClient, auth_headers: Headers, app_db: Database
) -> None:
    with app_db.transaction(DbContext.system()) as conn:
        job_id = jobs.enqueue(
            conn,
            "test.dead_letter",
            payload={},
            idempotency_key=f"test-dead-{uuid.uuid4()}",
            max_attempts=1,
        )
        job = jobs.claim(conn, "test", job_types=["test.dead_letter"])
        assert job is not None
        jobs.fail(conn, job, "boom: the source is down", retryable=True)
    dead = client.get(
        "/api/v1/jobs",
        headers=auth_headers["admin"],
        params={"status": "dead", "jobType": "test.dead_letter"},
    ).json()
    row = next(j for j in dead["items"] if j["id"] == str(job_id))
    assert row["deadLetterReason"].startswith("max_attempts_exhausted")
    assert dead["counts"]["dead"] >= 1
    assert "test.dead_letter" in dead["jobTypes"]
    retried = client.post(f"/api/v1/jobs/{job_id}/retries", headers=auth_headers["admin"])
    assert retried.status_code == 202
    with app_db.transaction(DbContext.system()) as conn:
        conn.execute(text("UPDATE jobs SET status = 'cancelled' WHERE id = :id"), {"id": job_id})


def test_llm_usage_reports_calls_tokens_and_spend(
    client: TestClient, auth_headers: Headers, app_db: Database
) -> None:
    with app_db.transaction(DbContext.system()) as conn:
        conn.execute(
            text(
                "INSERT INTO llm_calls (id, occurred_at, provider, model_id, prompt_name,"
                " prompt_version, input_hash, status, input_tokens, output_tokens, cost_amount,"
                " latency_ms) VALUES (:id, now(), 'anthropic', 'claude-test', 'usage_test', 'v1',"
                " 'h', 'ok', 1000, 200, 0.012345, 850)"
            ),
            {"id": uuid.uuid4()},
        )
    usage = client.get("/api/v1/llm-usage", headers=auth_headers["admin"], params={"days": 7})
    assert usage.status_code == 200, usage.text
    body = usage.json()
    assert body["provider"] == "recorded"
    assert body["totals"]["calls"] >= 1
    assert Decimal(body["spentTodayUsd"]) >= Decimal("0.0123")
    prompt = next(p for p in body["byPrompt"] if p["promptName"] == "usage_test")
    assert prompt["inputTokens"] >= 1000
    assert body["byDay"][-1]["calls"] >= 1
    assert client.get("/api/v1/llm-usage", headers=auth_headers["finance"]).status_code == 403


# --------------------------------------------------------------------------- retention


def test_retention_rules_crud_limit_and_if_match(
    client: TestClient, auth_headers: Headers, app_db: Database
) -> None:
    headers = auth_headers["admin"]
    listed = client.get("/api/v1/retention-rules", headers=headers).json()
    assert listed["maxRules"] == 10
    for rule in listed["items"]:
        if rule["documentType"] == "other":
            client.delete(
                f"/api/v1/retention-rules/{rule['id']}",
                headers={**headers, "If-Match": rule["etag"]},
            )
    created = client.post(
        "/api/v1/retention-rules",
        headers=headers,
        json={"documentType": "other", "retainDays": 365, "description": "Misc"},
    )
    assert created.status_code == 201, created.text
    rule = created.json()
    duplicate = client.post(
        "/api/v1/retention-rules", headers=headers, json={"documentType": "other", "retainDays": 9}
    )
    assert duplicate.status_code == 409
    stale = client.put(
        f"/api/v1/retention-rules/{rule['id']}",
        headers={**headers, "If-Match": '"stale"'},
        json={"retainDays": 400, "enabled": True},
    )
    assert stale.status_code == 412
    updated = client.put(
        f"/api/v1/retention-rules/{rule['id']}",
        headers={**headers, "If-Match": rule["etag"]},
        json={"retainDays": 400, "enabled": False, "description": "Misc documents"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["retainDays"] == 400
    archived = client.delete(
        f"/api/v1/retention-rules/{rule['id']}",
        headers={**headers, "If-Match": updated.json()["etag"]},
    )
    assert archived.status_code == 204
    with app_db.transaction(DbContext.system()) as conn:
        uow = UnitOfWork.system(conn)
        with pytest.raises(AppError) as raised:
            admin.create_rule(
                uow,
                document_type="purchase_order",
                retain_days=10,
                enabled=True,
                description="",
                max_rules=0,
            )
    assert raised.value.code == "retention_rule.limit_reached"
    run = client.post("/api/v1/retention-runs", headers=headers)
    assert run.status_code == 202
    with app_db.transaction(DbContext.system()) as conn:
        conn.execute(
            text("UPDATE jobs SET status = 'cancelled' WHERE id = :id"),
            {"id": run.json()["jobId"]},
        )


def test_retention_archives_old_documents_with_an_audit_row_each(
    app_db: Database, settings: Settings, department: uuid.UUID, migrated: Engine
) -> None:
    with app_db.transaction(DbContext.system()) as conn:
        admin.ensure_default_rules(conn)
        upload = documents.upload_document(
            conn,
            store=build_object_store(settings),
            settings=settings,
            principal=None,
            department_id=department,
            filename="old-contract.pdf",
            data=sample_bytes("contracts/C07-quantix-analytics-licence.pdf"),
            source="seed",
        )
        conn.execute(
            text("UPDATE jobs SET status = 'cancelled' WHERE id = :id"), {"id": upload.job_id}
        )
    with migrated.begin() as conn:  # as if processed long ago
        conn.execute(
            text(
                "UPDATE documents SET document_type = 'contract', status = 'processed'"
                " WHERE id = :id"
            ),
            {"id": upload.document.id},
        )
    later = ManualClock(datetime.now(UTC) + timedelta(days=36600))
    result = admin.run_retention(app_db, clock=later, department_ids=[department])
    assert result.archived == 1
    assert result.by_type["contract"] == 1
    with migrated.begin() as conn:
        row = conn.execute(
            text(
                "SELECT archived_at, archive_reason, retention_rule_id FROM documents"
                " WHERE id = :id"
            ),
            {"id": upload.document.id},
        ).one()
        audit = conn.execute(
            text(
                "SELECT count(*) FROM audit_log WHERE action = 'document.archived_by_retention'"
                " AND entity_id = :id"
            ),
            {"id": str(upload.document.id)},
        ).scalar_one()
    assert row[0] is not None  # archived, never deleted
    assert row[1] == "retention"
    assert row[2] is not None
    assert audit == 1
    again = admin.run_retention(app_db, clock=later, department_ids=[department])
    assert again.archived == 0


# --------------------------------------------------------------------------- monthly burn export


def test_monthly_burn_export_streams_csv_for_finance_and_is_audited(
    client: TestClient,
    auth_headers: Headers,
    app_db: Database,
    settings: Settings,
    department: uuid.UUID,
) -> None:
    seed_vendor_master(app_db)
    code = department_code(app_db, department)
    import_budget(client, auth_headers["finance"], code)
    upload_invoice(app_db, settings, department, "I01")
    response = client.get(
        "/api/v1/budget-burn/monthly-export",
        headers=auth_headers["finance"],
        params={"fiscalYear": "FY2027", "departmentId": str(department)},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert 'filename="monthly-burn-FY2027.csv"' in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert rows
    assert {r["department_code"] for r in rows} == {code}
    assert {r["month"] for r in rows} >= {"2026-04", "2027-03"}
    with app_db.transaction(DbContext.system()) as conn:
        ledger = conn.execute(
            text("SELECT coalesce(sum(amount), 0) FROM allocation_ledger WHERE department_id = :d"),
            {"d": department},
        ).scalar_one()
        audit = conn.execute(
            text(
                "SELECT after FROM audit_log WHERE action = 'budget.burn_exported'"
                " AND department_id = :d"
            ),
            {"d": department},
        ).scalar_one()
    exported = sum((Decimal(r["spent_in_month"]) for r in rows), Decimal(0))
    assert exported == Decimal(ledger).quantize(Decimal("0.01"))
    assert exported > 0
    assert audit["fiscalYear"] == "FY2027"
    # Access-filtered: a caller limited to another department sees none of these rows.
    context = DbContext(user_id=uuid.uuid4(), roles=("Finance",), department_ids=(uuid.uuid4(),))
    with app_db.transaction(context) as conn:
        hidden = list(
            allocations.monthly_burn_rows(conn, "FY2027", start_month=4, department_id=department)
        )
    assert hidden == []
    denied = client.get("/api/v1/budget-burn/monthly-export", headers=auth_headers["owner.it"])
    assert denied.status_code == 403
