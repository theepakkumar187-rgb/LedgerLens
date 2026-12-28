"""Helpers for finance tests: vendor master, a budget for a test department, invoice uploads.

The budget is the sample budget with both sample departments mapped to the test department,
so recorded `match_allocation.v1` responses (keyed by the candidate lines, which carry no
department) replay for invoices uploaded there.
"""

from __future__ import annotations

import io
import json
import uuid
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import text

from ledgerlens.core.config import REPO_ROOT, Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.storage import build_object_store
from ledgerlens.core.web import UnitOfWork
from ledgerlens.modules.documents import service as documents
from ledgerlens.modules.vendors import service as vendors
from tests.conftest import process_job, sample_bytes

ANSWER_KEY = REPO_ROOT / "samples" / "answer_key.json"
HEADERS = [
    "Department",
    "Cost Centre",
    "Project Code",
    "Vendor",
    "Description",
    "Fiscal Year",
    "Budget",
    "Currency",
]


def answer_key() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(ANSWER_KEY.read_text(encoding="utf-8"))
    return data


def entry(sample_id: str) -> dict[str, Any]:
    found: dict[str, Any] = next(e for e in answer_key()["invoices"] if e["sampleId"] == sample_id)
    return found


def department_code(app_db: Database, department_id: uuid.UUID) -> str:
    with app_db.transaction(DbContext.system()) as conn:
        return str(
            conn.execute(
                text("SELECT code FROM departments WHERE id = :id"), {"id": department_id}
            ).scalar_one()
        )


def budget_workbook(code: str, *, extras: bool = True) -> bytes:
    """The sample budget for one department, with a merged title, a pasted-twice row, a hidden
    row and a notes sheet when `extras` is set."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Budget FY2027"
    ws["A1"] = "Test budget FY2027"
    ws.merge_cells("A1:H1")
    ws.append([])
    ws.append(HEADERS)
    lines = answer_key()["budget"]["lines"]
    for line in lines:
        ws.append(
            [
                code,
                line["costCentre"],
                line["projectCode"],
                line["vendor"],
                line["description"],
                line["fiscalYear"],
                float(Decimal(line["amount"])),
                line["currency"],
            ]
        )
    if extras:
        first = lines[0]
        ws.append(
            [
                code,
                first["costCentre"],
                first["projectCode"],
                None,
                "Again",
                "FY2027",
                1.0,
                first["currency"],
            ]
        )
        ws.append([code, "CC-HIDDEN", "PRJ-HIDDEN", None, "Hidden", "FY2027", 1.0, "EUR"])
        ws.row_dimensions[ws.max_row].hidden = True
        wb.create_sheet("Notes")["A1"] = "Amounts exclude VAT."
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def seed_vendor_master(app_db: Database) -> None:
    data = sample_bytes("vendors/vendor-master.csv")
    with app_db.transaction(DbContext.system()) as conn:
        vendors.import_vendors(UnitOfWork.system(conn), filename="vendor-master.csv", data=data)


def import_budget(client: TestClient, headers: dict[str, str], code: str) -> dict[str, Any]:
    """Run the import wizard through the API and return the committed versions."""
    created = client.post(
        "/api/v1/budget-imports",
        headers=headers,
        files={"file": ("budget.xlsx", budget_workbook(code), "application/octet-stream")},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    mapped = client.put(
        f"/api/v1/budget-imports/{body['id']}/mapping",
        headers={**headers, "If-Match": created.headers["ETag"]},
        json={
            "sheetName": body["sheetName"],
            "headerRow": body["headerRow"],
            "mapping": body["mapping"],
            "options": {},
        },
    )
    assert mapped.status_code == 200, mapped.text
    committed = client.post(
        f"/api/v1/budget-imports/{body['id']}/commits",
        headers={
            **headers,
            "If-Match": mapped.headers["ETag"],
            "Idempotency-Key": str(uuid.uuid4()),
        },
        json={"skipInvalidRows": True},
    )
    assert committed.status_code == 201, committed.text
    result: dict[str, Any] = committed.json()
    return result


def upload_invoice(
    app_db: Database, settings: Settings, department_id: uuid.UUID, sample_id: str
) -> uuid.UUID:
    """Upload a sample invoice into the department and run the whole pipeline."""
    item = entry(sample_id)
    store = build_object_store(settings)
    with app_db.transaction(DbContext.system()) as conn:
        upload = documents.upload_document(
            conn,
            store=store,
            settings=settings,
            principal=None,
            department_id=department_id,
            filename=item["file"].split("/")[-1],
            data=sample_bytes(item["file"]),
            source="seed",
        )
    assert process_job(app_db, settings, upload.job_id) == "succeeded"
    return upload.document.id
