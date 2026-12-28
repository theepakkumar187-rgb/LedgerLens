"""Long documents (path C) through the real pipeline in recorded mode: part-by-part extraction
with definitions attached, conflicting amendment statements flagged with both quotes, a bundle
split into its agreements, and the Admin cost approval for a 200+ page contract."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from ledgerlens.core import jobs
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.modules.contracts import service as contracts
from ledgerlens.modules.documents import service as documents
from tests.chat_support import upload
from tests.conftest import process_job

pytestmark = pytest.mark.integration


def _contract_fields(app_db: Database, document_id: uuid.UUID) -> tuple[Any, dict[str, Any]]:
    with app_db.transaction(DbContext.system()) as conn:
        contract_id = contracts.contract_for_document(conn, document_id)
        assert contract_id is not None
        document = documents.get_document(conn, document_id)
        today = document.created_at.date()
        contract = contracts.get_contract(conn, contract_id, today)
        fields = {f.name: f for f in contracts.fields(conn, contract_id, today)}
    return contract, fields


def _step_output(app_db: Database, document_id: uuid.UUID, step: str) -> dict[str, Any]:
    with app_db.system_transaction() as conn:
        output = conn.execute(
            text(
                "SELECT output FROM pipeline_steps WHERE file_sha256 LIKE :key AND step_name = :s"
                " AND status = 'succeeded' ORDER BY step_version DESC LIMIT 1"
            ),
            {"key": f"%:{document_id}", "s": step},
        ).scalar_one()
    result: dict[str, Any] = output
    return result


def test_conflicting_amendment_prevails_and_is_flagged_with_both_quotes(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    result = upload(
        app_db, settings, department, "contracts/L03-quantum-data-platform-with-amendment.pdf"
    )
    assert process_job(app_db, settings, result.job_id) == "succeeded"
    contract, fields = _contract_fields(app_db, result.document.id)

    assert contract.prompt_version == "extract_contract_part.v1"
    assert contract.vendor_name == "Quantum Ledger Analytics Ltd"
    assert contract.annual_value == {"amount": "104500.0000", "currency": "EUR"}
    assert contract.notice_period_days == 60
    assert contract.status == "in_review"

    fee = fields["annual_value"]
    assert fee.status == "needs_review"
    assert "conflicting_values" in fee.review_reasons
    assert fee.confidence_factors["conflictResolution"] == "amendment_prevails"
    quotes = {c["quote"]: c for c in fee.confidence_factors["conflicts"]}
    assert set(quotes) == {
        "The annual fee is EUR 96,000.00",
        "With effect from 1 January 2026, the annual fee is EUR 104,500.00",
    }
    assert all(c["verified"] and c["bbox"] for c in quotes.values())
    assert quotes["The annual fee is EUR 96,000.00"]["page"] == 1
    assert quotes["With effect from 1 January 2026, the annual fee is EUR 104,500.00"]["page"] == 60
    assert fee.page == 60

    notice = fields["notice_period_days"]
    assert "conflicting_values" in notice.review_reasons
    assert len(notice.confidence_factors["conflicts"]) == 2
    # Identity fields come from the agreement, never from the amendment.
    assert fields["contract_number"].value == "NW-DPS-2024-007"

    extract = _step_output(app_db, result.document.id, "extract")
    assert extract["longDocument"] is True
    kinds = [p["kind"] for p in extract["parts"]]
    assert kinds[-1] == "amendment"
    assert kinds.count("amendment") == 1
    for part in extract["parts"]:
        # Parts are cut only between sections; the cover is in the first part.
        assert part["firstPage"] <= part["lastPage"]


def test_definitions_in_an_exhibit_are_attached_to_every_part(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    result = upload(
        app_db, settings, department, "contracts/L04-northline-logistics-definitions.pdf"
    )
    assert process_job(app_db, settings, result.job_id) == "succeeded"
    contract, fields = _contract_fields(app_db, result.document.id)
    fee = fields["annual_value"]
    assert fee.value == {"amount": "310000.0000", "currency": "GBP"}
    assert fee.status == "verified"
    assert fee.page == 60  # the exhibit at the end, although part 1 asked for it
    assert fields["end_date"].value == "2028-03-31"
    assert fields["auto_renew"].value is False
    assert contract.vendor_name == "Northline Freight Ltd"


def test_a_bundle_is_split_into_its_agreements(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    result = upload(app_db, settings, department, "contracts/L02-facilities-services-bundle.pdf")
    assert process_job(app_db, settings, result.job_id) == "succeeded"
    with app_db.transaction(DbContext.system()) as conn:
        parent = documents.get_document(conn, result.document.id)
        children = documents.children_of(conn, parent.id)
        parent_contract = contracts.contract_for_document(conn, parent.id)
    assert parent.status == "processed"
    assert parent.status_reason == "split_into_agreements"
    assert "bundle_split" in parent.flags
    assert parent_contract is None
    assert [c.parent_first_page for c in children] == [1, 5, 9]
    assert all(c.source == "split" for c in children)
    vendors = []
    for child in children:
        assert child.job_id is not None
        assert process_job(app_db, settings, child.job_id) == "succeeded"
        contract, _fields = _contract_fields(app_db, child.id)
        vendors.append(contract.vendor_name)
        with app_db.transaction(DbContext.system()) as conn:
            assert documents.get_document(conn, child.id).page_count == 4
    assert vendors == [
        "BrightClean Services Ltd",
        "Sentry Guard UK Ltd",
        "Harvest Table Catering Ltd",
    ]
    with app_db.transaction(DbContext.system()) as conn:
        indexed = (
            conn.execute(
                text(
                    "SELECT document_id FROM search_documents WHERE archived_at IS NULL"
                    " AND document_id = ANY(:ids)"
                ),
                {"ids": [parent.id, *[c.id for c in children]]},
            )
            .scalars()
            .all()
        )
    assert set(indexed) == {c.id for c in children}  # the bundle itself is not indexed twice


def test_a_very_long_contract_waits_for_an_admin_cost_approval(
    client: TestClient,
    auth_headers: dict[str, dict[str, str]],
    app_db: Database,
    settings: Settings,
    department: uuid.UUID,
) -> None:
    result = upload(
        app_db, settings, department, "contracts/L01-meridian-enterprise-platform-msa.pdf"
    )
    assert process_job(app_db, settings, result.job_id) == "succeeded"
    with app_db.transaction(DbContext.system()) as conn:
        document = documents.get_document(conn, result.document.id)
        job = jobs.get(conn, result.job_id)
        run = documents.latest_run(conn, document.id)
    assert document.status == "awaiting_approval"
    assert document.page_count == 205
    estimate = document.cost_estimate
    assert estimate is not None
    assert estimate["pages"] == 205
    assert estimate["parts"] >= 5
    assert float(estimate["costUsd"]) > 0
    assert estimate["approvalPageLimit"] == settings.long_document_approval_pages
    assert job is not None
    assert job.result is not None
    assert job.result["status"] == "awaiting_approval"
    assert run is not None
    assert run["status"] == "waiting"

    url = f"/api/v1/documents/{document.id}/cost-approvals"
    assert client.post(url, headers=auth_headers["owner.it"]).status_code == 403
    approved = client.post(url, headers=auth_headers["admin"])
    assert approved.status_code == 202, approved.text
    job_id = uuid.UUID(approved.json()["jobId"])
    assert approved.headers["location"] == f"/api/v1/jobs/{job_id}"
    assert client.post(url, headers=auth_headers["admin"]).status_code == 409

    assert process_job(app_db, settings, job_id) == "succeeded"
    contract, fields = _contract_fields(app_db, document.id)
    assert contract.annual_value == {"amount": "1250000.0000", "currency": "GBP"}
    assert contract.payment_terms_days == 45
    assert contract.notice_period_days == 180
    assert fields["governing_law"].value == "England and Wales"
    assert fields["annual_value"].page == 204  # Schedule 4, before the signature page
    with app_db.system_transaction() as conn:
        part_calls = conn.execute(
            text(
                "SELECT count(*) FROM llm_calls WHERE job_id = :job"
                " AND prompt_name = 'extract_contract_part'"
            ),
            {"job": job_id},
        ).scalar_one()
        audit = (
            conn.execute(
                text(
                    "SELECT action FROM audit_log WHERE entity_id = :id"
                    " AND entity_type = 'document'"
                    " ORDER BY occurred_at"
                ),
                {"id": str(document.id)},
            )
            .scalars()
            .all()
        )
    assert part_calls >= 3
    assert "document.cost_approval_requested" in audit
    assert "document.cost_approved" in audit
