"""API contract tests for vendors, the budget import wizard, notification rules, alerts,
invoices and the dashboard."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database
from tests.finance import budget_workbook, department_code, seed_vendor_master, upload_invoice

pytestmark = pytest.mark.integration

Headers = dict[str, dict[str, str]]


# --------------------------------------------------------------------------- vendors


def test_vendor_master_import_and_listing(client: TestClient, auth_headers: Headers) -> None:
    csv = (
        "Vendor Name,Aliases,Country\n"
        f"Zephyr Test Supplies {uuid.uuid4().hex[:6]} Ltd,Zephyr,GB\n"
        "Zephyr duplicate row,,\n"
    ).encode()
    response = client.post(
        "/api/v1/vendor-imports",
        headers=auth_headers["finance"],
        files={"file": ("vendors.csv", csv, "text/csv")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["created"] >= 1
    listed = client.get(
        "/api/v1/vendors", headers=auth_headers["viewer.it"], params={"q": "Zephyr Test"}
    )
    assert listed.status_code == 200
    assert any(v["name"].startswith("Zephyr Test Supplies") for v in listed.json()["items"])
    denied = client.post(
        "/api/v1/vendor-imports",
        headers=auth_headers["owner.it"],
        files={"file": ("vendors.csv", csv, "text/csv")},
    )
    assert denied.status_code == 403


def test_fuzzy_vendor_name_becomes_a_proposal_a_person_accepts(
    client: TestClient, auth_headers: Headers, app_db: Database
) -> None:
    from ledgerlens.core.db import DbContext
    from ledgerlens.modules.vendors import service as vendors

    seed_vendor_master(app_db)
    printed = f"Brightwave Software {uuid.uuid4().hex[:3]}"
    with app_db.transaction(DbContext.system()) as conn:
        resolution = vendors.resolve_vendor(conn, printed, source_type="invoice")
    assert resolution.status == "proposed"
    proposals = client.get(
        "/api/v1/vendor-match-proposals", headers=auth_headers["finance"], params={"limit": 200}
    ).json()
    proposal = next(p for p in proposals["items"] if p["alias"] == printed)
    assert proposal["vendorName"] == "Brightwave Software Ltd"
    missing = client.post(
        f"/api/v1/vendor-match-proposals/{proposal['id']}/acceptances",
        headers=auth_headers["finance"],
        json={},
    )
    assert missing.status_code == 428
    accepted = client.post(
        f"/api/v1/vendor-match-proposals/{proposal['id']}/acceptances",
        headers={**auth_headers["finance"], "If-Match": proposal["etag"]},
        json={},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"
    with app_db.transaction(DbContext.system()) as conn:
        again = vendors.resolve_vendor(conn, printed, source_type="invoice")
    assert again.status == "confirmed"
    assert again.vendor_id == resolution.vendor_id
    detail = client.get(f"/api/v1/vendors/{again.vendor_id}", headers=auth_headers["finance"])
    assert printed in {a["alias"] for a in detail.json()["aliases"]}


def test_merge_moves_aliases_and_keeps_the_source(
    client: TestClient, auth_headers: Headers
) -> None:
    suffix = uuid.uuid4().hex[:6]
    target = client.post(
        "/api/v1/vendors",
        headers=auth_headers["finance"],
        json={"name": f"Merge Target {suffix} Ltd", "aliases": [f"MT {suffix}"]},
    )
    source = client.post(
        "/api/v1/vendors",
        headers=auth_headers["finance"],
        json={"name": f"Merge Source {suffix} Limited", "aliases": [f"MS {suffix}"]},
    )
    assert target.status_code == 201
    assert source.status_code == 201
    duplicate = client.post(
        "/api/v1/vendors",
        headers=auth_headers["finance"],
        json={"name": f"merge target {suffix} limited"},
    )
    assert duplicate.status_code == 409
    merged = client.post(
        f"/api/v1/vendors/{target.json()['id']}/merges",
        headers={**auth_headers["finance"], "If-Match": target.headers["ETag"]},
        json={"sourceVendorId": source.json()["id"]},
    )
    assert merged.status_code == 200, merged.text
    aliases = {a["alias"] for a in merged.json()["aliases"]}
    assert {f"MT {suffix}", f"MS {suffix}", f"Merge Source {suffix} Limited"} <= aliases
    gone = client.get(f"/api/v1/vendors/{source.json()['id']}", headers=auth_headers["finance"])
    assert gone.json()["status"] == "merged"
    assert gone.json()["mergedIntoId"] == target.json()["id"]


# --------------------------------------------------------------------------- budget wizard


def test_budget_wizard_preview_reports_every_issue(
    client: TestClient, auth_headers: Headers, app_db: Database, department: uuid.UUID
) -> None:
    code = department_code(app_db, department)
    created = client.post(
        "/api/v1/budget-imports",
        headers=auth_headers["finance"],
        files={"file": ("budget.xlsx", budget_workbook(code), "application/octet-stream")},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert [s["name"] for s in body["sheets"]] == ["Budget FY2027", "Notes"]
    sheet = body["sheets"][0]
    assert sheet["headerRow"] == 3
    assert sheet["mergedRanges"] == ["A1:H1"]
    assert sheet["hiddenRows"]
    assert body["mapping"]["amount"] == "Budget"
    no_etag = client.put(
        f"/api/v1/budget-imports/{body['id']}/mapping",
        headers=auth_headers["finance"],
        json={"sheetName": "Budget FY2027", "headerRow": 3, "mapping": body["mapping"]},
    )
    assert no_etag.status_code == 428
    incomplete = client.put(
        f"/api/v1/budget-imports/{body['id']}/mapping",
        headers={**auth_headers["finance"], "If-Match": created.headers["ETag"]},
        json={
            "sheetName": "Budget FY2027",
            "headerRow": 3,
            "mapping": {"department": "Department"},
        },
    )
    assert incomplete.status_code == 200
    assert incomplete.json()["issues"][0]["code"] == "mapping.missing_columns"
    mapped = client.put(
        f"/api/v1/budget-imports/{body['id']}/mapping",
        headers={**auth_headers["finance"], "If-Match": incomplete.headers["ETag"]},
        json={
            "sheetName": "Budget FY2027",
            "headerRow": 3,
            "mapping": body["mapping"],
            "templateName": f"Test template {uuid.uuid4().hex[:6]}",
        },
    )
    assert mapped.status_code == 200, mapped.text
    preview = mapped.json()
    assert preview["counts"] == {"total": 32, "valid": 30, "warning": 0, "error": 1, "skipped": 1}
    assert {i["code"] for i in preview["issues"]} == {
        "rows.hidden_skipped",
        "rows.duplicate",
        "rows.invalid",
    }
    assert preview["rows"][0]["status"] == "error"  # errors are listed first
    strict = client.post(
        f"/api/v1/budget-imports/{body['id']}/commits",
        headers={**auth_headers["finance"], "If-Match": mapped.headers["ETag"]},
        json={"skipInvalidRows": False},
    )
    assert strict.status_code == 422
    templates = client.get("/api/v1/import-templates", headers=auth_headers["finance"]).json()
    assert any(t["name"].startswith("Test template") for t in templates["items"])
    denied = client.post(
        "/api/v1/budget-imports",
        headers=auth_headers["owner.it"],
        files={"file": ("budget.xlsx", budget_workbook(code), "application/octet-stream")},
    )
    assert denied.status_code == 403


def test_budget_upload_rejects_other_files(client: TestClient, auth_headers: Headers) -> None:
    response = client.post(
        "/api/v1/budget-imports",
        headers=auth_headers["finance"],
        files={"file": ("budget.pdf", b"%PDF-1.7 nonsense", "application/pdf")},
    )
    assert response.status_code == 422


# --------------------------------------------------------------------------- notification rules


def _rule(name: str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": name,
        "eventTypes": ["renewal"],
        "daysBefore": [60, 30],
        "channels": ["email"],
        "recipients": ["finance@ledgerlens.example"],
        "notifyOwners": False,
    }
    body.update(overrides)
    return body


def test_rules_are_validated_versioned_and_capped(
    client: TestClient, auth_headers: Headers, settings: Settings
) -> None:
    finance = auth_headers["finance"]
    invalid = client.post(
        "/api/v1/notification-rules",
        headers=finance,
        json=_rule("Bad", minValue="10.00", recipients=[], notifyOwners=False),
    )
    assert invalid.status_code == 422
    pointers = {e["pointer"] for e in invalid.json()["errors"]}
    assert {"/recipients", "/valueCurrency"} <= pointers
    created: list[dict[str, Any]] = []
    try:
        first = client.post("/api/v1/notification-rules", headers=finance, json=_rule("Cap 0"))
        assert first.status_code == 201, first.text
        created.append(first.json())
        stale = first.headers["ETag"]
        updated = client.put(
            f"/api/v1/notification-rules/{first.json()['id']}",
            headers={**finance, "If-Match": stale},
            json=_rule("Cap 0 renamed", daysBefore=[7]),
        )
        assert updated.status_code == 200
        assert updated.json()["daysBefore"] == [7]
        created[0] = updated.json()
        conflict = client.put(
            f"/api/v1/notification-rules/{first.json()['id']}",
            headers={**finance, "If-Match": stale},
            json=_rule("Cap 0 again"),
        )
        assert conflict.status_code == 412
        existing = len(client.get("/api/v1/notification-rules", headers=finance).json()["items"])
        for i in range(settings.alerts_max_rules - existing):
            response = client.post(
                "/api/v1/notification-rules", headers=finance, json=_rule(f"Cap {i + 1}")
            )
            assert response.status_code == 201, response.text
            created.append(response.json())
        over = client.post("/api/v1/notification-rules", headers=finance, json=_rule("Too many"))
        assert over.status_code == 409
        assert over.json()["code"] == "alerts.rule_limit_reached"
        owner = client.post(
            "/api/v1/notification-rules", headers=auth_headers["owner.it"], json=_rule("Owner")
        )
        assert owner.status_code == 403
    finally:
        for rule in created:
            archived = client.delete(
                f"/api/v1/notification-rules/{rule['id']}",
                headers={**finance, "If-Match": rule["etag"]},
            )
            assert archived.status_code == 204


def test_alert_queues_and_acknowledgement_permissions(
    client: TestClient, auth_headers: Headers
) -> None:
    for queue in ("needs-date", "evergreen"):
        response = client.get(f"/api/v1/alert-queues/{queue}", headers=auth_headers["owner.it"])
        assert response.status_code == 200
    assert client.get("/api/v1/alerts", headers=auth_headers["viewer.it"]).status_code == 403
    listed = client.get("/api/v1/alerts", headers=auth_headers["finance"])
    assert listed.status_code == 200
    assert "open" in listed.json()
    run = client.post("/api/v1/alert-runs", headers=auth_headers["finance"], json={})
    assert run.status_code == 202
    assert run.headers["Location"].startswith("/api/v1/jobs/")


# --------------------------------------------------------------------------- invoices, dashboard


def test_invoice_detail_shows_lines_checks_and_sources(
    client: TestClient,
    auth_headers: Headers,
    app_db: Database,
    settings: Settings,
    department: uuid.UUID,
) -> None:
    seed_vendor_master(app_db)
    upload_invoice(app_db, settings, department, "I10")
    listed = client.get(
        "/api/v1/invoices",
        headers=auth_headers["finance"],
        params={"departmentId": str(department)},
    ).json()
    [invoice] = listed["items"]
    assert invoice["status"] == "needs_review"
    assert invoice["fiscalYear"] == "FY2027"
    assert invoice["allocation"]["status"] == "open"
    detail = client.get(f"/api/v1/invoices/{invoice['id']}", headers=auth_headers["finance"])
    assert detail.status_code == 200
    body = detail.json()
    assert [ln["lineNo"] for ln in body["lines"]] == [1, 2]
    checks = {c["name"]: c["ok"] for c in body["checks"]}
    assert checks["line_math"] is False
    assert body["sources"]["invoice_number"]["verified"] is True
    assert body["sources"]["invoice_number"]["bbox"]["pageWidth"] > 0
    assert body["netAmount"] == {"amount": "6300.0000", "currency": "GBP"}
    assert client.get("/api/v1/invoices", headers=auth_headers["viewer.it"]).status_code == 403


def test_dashboard_sections_follow_permissions(client: TestClient, auth_headers: Headers) -> None:
    finance = client.get("/api/v1/dashboard", headers=auth_headers["finance"])
    assert finance.status_code == 200, finance.text
    body = finance.json()
    assert [w["withinDays"] for w in body["renewals"]] == [30, 60, 90]
    assert body["budgetBurn"] is not None
    assert body["work"]["openExceptions"] is not None
    viewer = client.get("/api/v1/dashboard", headers=auth_headers["viewer.it"]).json()
    assert viewer["budgetBurn"] is None
    assert viewer["work"]["openExceptions"] is None
    assert viewer["work"]["openAlerts"] is None
    burn = client.get("/api/v1/budget-burn", headers=auth_headers["finance"])
    assert burn.status_code == 200
    assert client.get("/api/v1/budget-burn", headers=auth_headers["viewer.it"]).status_code == 403
