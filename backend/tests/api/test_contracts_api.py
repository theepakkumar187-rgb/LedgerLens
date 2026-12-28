"""Documents and contracts API: upload 202 + job, fields with provenance, If-Match edits (412 on
stale), audit and history, department isolation (RLS), review queue and the PDF endpoint."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database
from tests.conftest import process_job, sample_bytes

pytestmark = pytest.mark.integration

C04 = "contracts/C04-corelink-managed-network.pdf"
C08 = "contracts/C08-atlas-hardware-maintenance.pdf"


def _upload_and_process(
    client: TestClient,
    app_db: Database,
    settings: Settings,
    headers: dict[str, str],
    department: uuid.UUID,
    sample: str,
) -> dict[str, Any]:
    response = client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": (sample.split("/")[-1], sample_bytes(sample), "application/pdf")},
        data={"departmentId": str(department)},
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert response.headers["location"] == f"/api/v1/jobs/{body['jobId']}"
    assert body["document"]["status"] == "received"
    assert process_job(app_db, settings, uuid.UUID(body["jobId"])) == "succeeded"
    document: dict[str, Any] = client.get(
        f"/api/v1/documents/{body['document']['id']}", headers=headers
    ).json()
    assert document["status"] == "processed"
    assert document["contractId"]
    return document


def test_upload_then_read_contract_fields_with_provenance(
    client: TestClient,
    app_db: Database,
    settings: Settings,
    auth_headers: dict[str, dict[str, str]],
    department: uuid.UUID,
) -> None:
    admin = auth_headers["admin"]
    document = _upload_and_process(client, app_db, settings, admin, department, C08)
    assert [s["name"] for s in document["pipeline"]["steps"]][-1] == "persist"
    contract_id = document["contractId"]

    detail = client.get(f"/api/v1/contracts/{contract_id}", headers=admin)
    assert detail.status_code == 200
    assert detail.headers["etag"]
    contract = detail.json()
    assert contract["vendorName"] == "Atlas Data Systems Ltd"
    assert contract["annualValue"] == {"amount": "21600.0000", "currency": "GBP"}
    assert contract["autoRenew"] is True
    assert contract["renewalDate"] == "2027-02-14"
    assert contract["noticeDeadline"] == "2027-01-15"
    assert contract["contractType"] == "maintenance"

    fields = client.get(f"/api/v1/contracts/{contract_id}/fields", headers=admin).json()["items"]
    by_name = {f["name"]: f for f in fields}
    assert len(fields) == 16
    for f in fields:
        if f["value"] is not None:
            assert all((f["page"], f["quote"], f["bbox"]["lines"])), f["name"]
            assert f["source"] == "ai"
            assert f["modelId"]
            assert f["promptVersion"]
    assert by_name["notice_period_days"]["value"] == 30
    assert by_name["auto_renew"]["value"] is True
    assert by_name["effective_date"]["confidence"] == 1.0

    clauses = client.get(f"/api/v1/contracts/{contract_id}/clauses", headers=admin).json()
    assert {c["clauseType"] for c in clauses["items"]} >= {"liability", "termination", "sla"}
    assert all(c["verified"] for c in clauses["items"])

    listing = client.get(
        "/api/v1/contracts",
        headers=admin,
        params={"departmentId": str(department), "renewalWithinDays": 120},
    ).json()
    assert [c["id"] for c in listing["items"]] == [contract_id]
    assert listing["items"][0]["termStatus"] in ("expiring", "active", "expired")


def test_field_edit_requires_a_current_etag_and_is_audited(
    client: TestClient,
    app_db: Database,
    settings: Settings,
    migrated: Engine,
    auth_headers: dict[str, dict[str, str]],
    department: uuid.UUID,
) -> None:
    admin = auth_headers["admin"]
    document = _upload_and_process(client, app_db, settings, admin, department, C04)
    contract_id = document["contractId"]
    fields = client.get(f"/api/v1/contracts/{contract_id}/fields", headers=admin).json()["items"]
    end = next(f for f in fields if f["name"] == "end_date")
    assert end["status"] == "needs_review"  # the recorded model misread the date
    assert "second_reading_disagrees" in end["reviewReasons"]
    url = f"/api/v1/contracts/{contract_id}/fields/end_date"

    missing = client.patch(url, headers=admin, json={"value": "2025-01-31"})
    assert missing.status_code == 428
    request_id = f"rq-edit-{uuid.uuid4()}"
    ok = client.patch(
        url,
        headers={**admin, "If-Match": end["etag"], "X-Request-Id": request_id},
        json={"value": "2025-01-31", "reason": "Checked against page 1"},
    )
    assert ok.status_code == 200, ok.text
    edited = ok.json()
    assert edited["value"] == "2025-01-31"
    assert edited["status"] == "edited"
    assert edited["source"] == "manual"
    assert edited["quote"] == end["quote"]  # the source still supports the corrected value
    assert ok.headers["etag"] == edited["etag"] != end["etag"]

    stale = client.patch(
        url, headers={**admin, "If-Match": end["etag"]}, json={"value": "2025-02-01"}
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "precondition_failed"

    invalid = client.patch(
        url, headers={**admin, "If-Match": edited["etag"]}, json={"value": "31/01/2025"}
    )
    assert invalid.status_code == 422
    assert invalid.json()["errors"][0]["pointer"] == "/value"

    with migrated.connect() as conn:
        audit = (
            conn.execute(
                text("SELECT action, before, after FROM audit_log WHERE request_id = :r"),
                {"r": request_id},
            )
            .mappings()
            .all()
        )
        edits = conn.execute(
            text("SELECT count(*) FROM field_edits WHERE contract_id = :c"), {"c": contract_id}
        ).scalar_one()
    assert len(audit) == 1
    assert audit[0]["action"] == "contract.field_updated"
    assert audit[0]["before"]["value"] == "2025-01-30"
    assert audit[0]["after"]["value"] == "2025-01-31"
    assert edits == 1

    history = client.get(f"/api/v1/contracts/{contract_id}/history", headers=admin).json()
    actions = [h["action"] for h in history["items"]]
    assert actions[0] == "contract.field_updated"
    assert "contract.extracted" in actions
    assert history["items"][0]["actorName"] == "Avery Admin"


def test_review_queue_and_confirmation(
    client: TestClient,
    app_db: Database,
    settings: Settings,
    auth_headers: dict[str, dict[str, str]],
    department: uuid.UUID,
) -> None:
    finance = auth_headers["finance"]
    document = _upload_and_process(client, app_db, settings, finance, department, C04)
    queue = client.get(
        "/api/v1/review-queue", headers=finance, params={"departmentId": str(department)}
    ).json()
    item = next(i for i in queue["items"] if i["contractId"] == document["contractId"])
    assert item["field"]["name"] == "end_date"
    assert item["field"]["proposedQuote"]
    assert queue["total"] >= 1
    url = f"/api/v1/contracts/{item['contractId']}/fields/end_date/confirmations"
    confirmed = client.post(url, headers={**finance, "If-Match": item["field"]["etag"]})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"
    again = client.get(
        "/api/v1/review-queue", headers=finance, params={"departmentId": str(department)}
    ).json()
    assert all(i["contractId"] != document["contractId"] for i in again["items"])
    contract = client.get(f"/api/v1/contracts/{item['contractId']}", headers=finance).json()
    assert contract["status"] == "ready"
    assert contract["reviewCount"] == 0


def test_other_departments_are_invisible(
    client: TestClient,
    app_db: Database,
    settings: Settings,
    migrated: Engine,
    auth_headers: dict[str, dict[str, str]],
) -> None:
    with migrated.connect() as conn:
        ops = conn.execute(text("SELECT id FROM departments WHERE code = 'OPS'")).scalar_one()
    # A fresh OPS copy of a sample (a trailing PDF comment changes the hash, not the text).
    data = sample_bytes(C04) + f"\n%{uuid.uuid4()}\n".encode()
    response = client.post(
        "/api/v1/documents",
        headers=auth_headers["admin"],
        files={"file": ("ops.pdf", data, "application/pdf")},
        data={"departmentId": str(ops)},
    )
    assert response.status_code == 202, response.text
    body = response.json()
    process_job(app_db, settings, uuid.UUID(body["jobId"]))
    document_id = body["document"]["id"]
    contract_id = client.get(
        f"/api/v1/documents/{document_id}", headers=auth_headers["admin"]
    ).json()["contractId"]

    for user in ("viewer.it", "owner.it"):
        headers = auth_headers[user]
        assert client.get(f"/api/v1/contracts/{contract_id}", headers=headers).status_code == 404
        assert client.get(f"/api/v1/documents/{document_id}", headers=headers).status_code == 404
        assert (
            client.get(f"/api/v1/documents/{document_id}/file", headers=headers).status_code == 404
        )
        ids = [c["id"] for c in client.get("/api/v1/contracts", headers=headers).json()["items"]]
        assert contract_id not in ids
    owner_edit = client.patch(
        f"/api/v1/contracts/{contract_id}/fields/end_date",
        headers={**auth_headers["owner.it"], "If-Match": "*"},
        json={"value": "2025-01-31"},
    )
    assert owner_edit.status_code == 404
    assert (
        client.get(
            f"/api/v1/contracts/{contract_id}", headers=auth_headers["viewer.ops"]
        ).status_code
        == 200
    )

    # Upload into a department the user does not belong to is refused.
    refused = client.post(
        "/api/v1/documents",
        headers=auth_headers["owner.it"],
        files={"file": ("x.pdf", data, "application/pdf")},
        data={"departmentId": str(ops)},
    )
    assert refused.status_code == 422


def test_pdf_and_page_image_are_served_and_access_is_logged(
    client: TestClient,
    app_db: Database,
    settings: Settings,
    migrated: Engine,
    auth_headers: dict[str, dict[str, str]],
    department: uuid.UUID,
) -> None:
    admin = auth_headers["admin"]
    document = _upload_and_process(client, app_db, settings, admin, department, C08)
    pdf = client.get(f"/api/v1/documents/{document['id']}/file", headers=admin)
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    assert pdf.headers["cache-control"] == "private, no-store"
    png = client.get(f"/api/v1/documents/{document['id']}/pages/1/image", headers=admin)
    assert png.status_code == 200
    assert png.content.startswith(b"\x89PNG")
    missing = client.get(f"/api/v1/documents/{document['id']}/pages/9/image", headers=admin)
    assert missing.status_code == 404
    with migrated.connect() as conn:
        actions = (
            conn.execute(
                text("SELECT action FROM access_log WHERE resource_id = :id ORDER BY occurred_at"),
                {"id": document["id"]},
            )
            .scalars()
            .all()
        )
    assert actions == ["document.viewed", "document.page_viewed"]


def test_duplicate_and_bad_uploads_return_problem_details(
    client: TestClient,
    app_db: Database,
    settings: Settings,
    auth_headers: dict[str, dict[str, str]],
    department: uuid.UUID,
) -> None:
    admin = auth_headers["admin"]
    data = sample_bytes("contracts/C05-corelink-renewal-2025.pdf")
    files = {"file": ("c05.pdf", data, "application/pdf")}
    first = client.post(
        "/api/v1/documents", headers=admin, files=files, data={"departmentId": str(department)}
    )
    assert first.status_code == 202
    duplicate = client.post(
        "/api/v1/documents", headers=admin, files=files, data={"departmentId": str(department)}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "document.duplicate"
    assert duplicate.json()["existingDocumentId"] == first.json()["document"]["id"]
    exe = client.post(
        "/api/v1/documents",
        headers=admin,
        files={"file": ("x.exe", b"MZ\x90\x00", "application/pdf")},
        data={"departmentId": str(department)},
    )
    assert exe.status_code == 415
    assert exe.json()["code"] == "document.unsupported_type"
    viewer = client.post(
        "/api/v1/documents",
        headers=auth_headers["viewer.it"],
        files=files,
        data={"departmentId": str(department)},
    )
    assert viewer.status_code == 403


def test_list_cursor_pagination_and_filters(
    client: TestClient,
    app_db: Database,
    settings: Settings,
    auth_headers: dict[str, dict[str, str]],
    department: uuid.UUID,
) -> None:
    admin = auth_headers["admin"]
    for sample in (C04, C08, "contracts/C07-quantix-analytics-licence.pdf"):
        _upload_and_process(client, app_db, settings, admin, department, sample)
    params: dict[str, Any] = {"departmentId": str(department), "sort": "vendor", "limit": 2}
    first = client.get("/api/v1/contracts", headers=admin, params=params).json()
    assert len(first["items"]) == 2
    assert first["nextCursor"]
    second = client.get(
        "/api/v1/contracts", headers=admin, params={**params, "cursor": first["nextCursor"]}
    ).json()
    vendors = [c["vendorName"] for c in first["items"] + second["items"]]
    assert vendors == sorted(vendors, key=str.lower)
    assert second["nextCursor"] is None
    wrong = client.get(
        "/api/v1/contracts",
        headers=admin,
        params={**params, "sort": "title", "cursor": first["nextCursor"]},
    )
    assert wrong.status_code == 400
    licences = client.get(
        "/api/v1/contracts",
        headers=admin,
        params={"departmentId": str(department), "contractType": "licence"},
    ).json()
    assert [c["vendorName"] for c in licences["items"]] == ["Quantix Analytics GmbH"]
    review = client.get(
        "/api/v1/contracts",
        headers=admin,
        params={"departmentId": str(department), "reviewStatus": "in_review"},
    ).json()
    assert {c["vendorName"] for c in review["items"]} == {
        "Corelink Networks Inc.",
        "Quantix Analytics GmbH",
    }
    search = client.get(
        "/api/v1/contracts", headers=admin, params={"departmentId": str(department), "q": "atlas"}
    ).json()
    assert [c["vendorName"] for c in search["items"]] == ["Atlas Data Systems Ltd"]
