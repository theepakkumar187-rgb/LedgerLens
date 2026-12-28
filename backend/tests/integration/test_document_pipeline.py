"""Document pipeline against the real database: upload, process in recorded mode, idempotent
re-run, duplicates, rejections and families."""

from __future__ import annotations

import io
import uuid

import pytest
from PIL import Image
from pypdf import PdfWriter
from sqlalchemy import Engine, text

from ledgerlens.core import jobs
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.storage import build_object_store
from ledgerlens.modules.contracts import service as contracts
from ledgerlens.modules.documents import service as documents
from ledgerlens.modules.invoices import service as invoices
from tests.conftest import process_job, sample_bytes

pytestmark = pytest.mark.integration

C01 = "contracts/C01-brightwave-crm-subscription.pdf"
C02 = "contracts/C02-brightwave-crm-amendment-1.pdf"
C03 = "contracts/C03-brightwave-crm-amendment-2.pdf"


def _upload(
    app_db: Database, settings: Settings, department: uuid.UUID, data: bytes, name: str = "x.pdf"
) -> documents.UploadResult:
    with app_db.transaction(DbContext.system()) as conn:
        return documents.upload_document(
            conn,
            store=build_object_store(settings),
            settings=settings,
            principal=None,
            department_id=department,
            filename=name,
            data=data,
        )


def _document(app_db: Database, document_id: uuid.UUID) -> documents.Document:
    with app_db.transaction(DbContext.system()) as conn:
        return documents.get_document(conn, document_id)


def test_contract_upload_runs_every_step_and_creates_a_verified_contract(
    app_db: Database, settings: Settings, department: uuid.UUID, migrated: Engine
) -> None:
    upload = _upload(app_db, settings, department, sample_bytes(C01), "C01.pdf")
    assert upload.document.status == "received"
    assert process_job(app_db, settings, upload.job_id) == "succeeded"

    document = _document(app_db, upload.document.id)
    assert document.status == "processed"
    assert document.document_type == "contract"
    assert document.page_count == 4
    assert "not_virus_scanned" in document.flags
    assert {s["kind"] for s in document.sections} >= {"definitions", "schedule", "signature"}
    assert document.classification
    assert document.classification["evidenceVerified"]

    with app_db.transaction(DbContext.system()) as conn:
        contract_id = contracts.contract_for_document(conn, document.id)
        assert contract_id is not None
        contract = contracts.get_contract(conn, contract_id, document.created_at.date())
        fields = {
            f.name: f for f in contracts.fields(conn, contract_id, document.created_at.date())
        }
        job = jobs.get(conn, upload.job_id)
    assert contract.vendor_name == "Brightwave Software Ltd"
    assert contract.annual_value == {"amount": "48000.0000", "currency": "EUR"}
    assert contract.auto_renew is True
    assert contract.notice_period_days == 90
    assert contract.status == "ready"
    assert contract.review_count == 0
    assert contract.model_id == "claude-sonnet-4-5-20250929"
    assert contract.prompt_version == "extract_contract.v1"
    for f in fields.values():
        if f.value is not None:
            assert all((f.page is not None, f.quote, f.bbox)), f.name
            assert f.prompt_version == "extract_contract.v1"
            assert f.input_hash
    assert fields["end_date"].value == "2027-02-28"
    assert job is not None
    assert job.progress["message"] == "done"
    assert job.result is not None
    assert job.result["contractId"] == str(contract_id)

    with migrated.connect() as conn:
        steps = conn.execute(
            text("SELECT step_name, status FROM pipeline_steps WHERE file_sha256 = :k"),
            {"k": f"{document.sha256}:{document.id}"},
        ).all()
        audit = conn.execute(
            text("SELECT count(*) FROM audit_log WHERE entity_id = :id AND action = :a"),
            {"id": str(contract_id), "a": "contract.extracted"},
        ).scalar_one()
        calls = conn.execute(
            text("SELECT count(*) FROM llm_calls WHERE job_id = :j"), {"j": upload.job_id}
        ).scalar_one()
    # 6 document steps, split, extract, verify, link, persist and the search index.
    assert len(steps) == 12
    assert all(s.status == "succeeded" for s in steps)
    assert audit == 1
    assert calls == 2  # classify + extract, recorded


def test_rerunning_the_pipeline_skips_finished_steps_and_creates_nothing_twice(
    app_db: Database, settings: Settings, department: uuid.UUID, migrated: Engine
) -> None:
    upload = _upload(app_db, settings, department, sample_bytes(C01))
    assert process_job(app_db, settings, upload.job_id) == "succeeded"
    with app_db.system_transaction() as conn:
        conn.execute(
            text("UPDATE jobs SET status = 'queued' WHERE id = :id"), {"id": upload.job_id}
        )
    assert process_job(app_db, settings, upload.job_id) == "succeeded"
    with migrated.connect() as conn:
        contracts_count = conn.execute(
            text("SELECT count(*) FROM contracts WHERE document_id = :d"),
            {"d": upload.document.id},
        ).scalar_one()
        runs = conn.execute(
            text("SELECT steps FROM pipeline_runs WHERE document_id = :d ORDER BY started_at"),
            {"d": upload.document.id},
        ).all()
        calls = conn.execute(
            text("SELECT count(*) FROM llm_calls WHERE job_id = :j"), {"j": upload.job_id}
        ).scalar_one()
    assert contracts_count == 1
    assert len(runs) == 2
    assert all(step["skipped"] for step in runs[1].steps)
    assert calls == 2  # the second run made no model calls


def test_exact_duplicate_in_the_same_department_is_refused(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    data = sample_bytes(C02)
    first = _upload(app_db, settings, department, data)
    with pytest.raises(documents.DuplicateDocument) as caught:
        _upload(app_db, settings, department, data)
    assert caught.value.extra["existingDocumentId"] == str(first.document.id)


def test_amendments_join_the_family_and_override_only_what_they_change(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    # Uploaded out of order: versions are ordered by their own effective dates.
    for sample in (C03, C01, C02):
        upload = _upload(app_db, settings, department, sample_bytes(sample))
        assert process_job(app_db, settings, upload.job_id) == "succeeded"
    with app_db.transaction(DbContext.system()) as conn:
        heads, _ = contracts.list_contracts(
            conn,
            contracts.ContractFilters(department_id=department),
            sort="title",
            descending=False,
            after=None,
            limit=10,
            today=upload.document.created_at.date(),
        )
        assert len(heads) == 1
        head = heads[0]
        timeline = contracts.versions(conn, head.id, upload.document.created_at.date())
        amendment_fields = {
            f.name: f for f in contracts.fields(conn, timeline[1].id, head.created_at.date())
        }
    assert head.version_count == 3
    assert head.version_no == 3
    assert [v.document_kind for v in timeline] == ["agreement", "amendment", "amendment"]
    assert [v.is_head for v in timeline] == [False, False, True]
    assert head.title == "Cloud CRM Subscription Agreement"  # identity from the agreement
    assert head.annual_value == {"amount": "57330.0000", "currency": "EUR"}
    assert str(head.end_date) == "2028-02-29"
    assert head.notice_period_days == 60
    assert timeline[1].annual_value == {"amount": "54600.0000", "currency": "EUR"}
    assert str(timeline[1].end_date) == "2027-02-28"
    inherited = amendment_fields["end_date"].inherited
    assert amendment_fields["end_date"].value is None
    assert inherited is not None
    assert inherited.version_no == 1


def _encrypted_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", "document.empty"),
        (b"MZ not a document", "document.unsupported_type"),
        (b"%PDF-1.7\nbroken", "document.unreadable"),
        (None, "document.encrypted"),
    ],
)
def test_bad_files_are_rejected_at_upload(
    app_db: Database, settings: Settings, department: uuid.UUID, data: bytes | None, code: str
) -> None:
    with pytest.raises(documents.DocumentRejected) as caught:
        _upload(app_db, settings, department, data if data is not None else _encrypted_pdf())
    assert caught.value.code == code


def test_image_upload_is_normalised_and_flagged_without_ocr(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    image = Image.new("RGB", (400, 300), "white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    upload = _upload(app_db, settings, department, buffer.getvalue(), "scan.png")
    assert upload.document.mime_type == "image/png"
    assert process_job(app_db, settings, upload.job_id) == "succeeded"
    document = _document(app_db, upload.document.id)
    assert document.pdf_storage_key
    assert document.pdf_storage_key.endswith(".normalised.pdf")
    assert document.page_count == 1
    # Tesseract is optional: without it the page has no text and goes to review.
    if document.ocr_status == "unavailable":
        assert document.status == "needs_review"
        assert document.status_reason == "ocr_unavailable"


def test_invoices_are_classified_and_continue_into_the_invoice_steps(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    upload = _upload(
        app_db, settings, department, sample_bytes("invoices/I01-brightwave-clean.pdf")
    )
    assert process_job(app_db, settings, upload.job_id) == "succeeded"
    document = _document(app_db, upload.document.id)
    assert document.status == "processed"
    assert document.document_type == "invoice"
    assert document.status_reason == "invoice_ready"
    with app_db.transaction(DbContext.system()) as conn:
        assert contracts.contract_for_document(conn, document.id) is None
        assert invoices.invoice_for_document(conn, document.id) is not None


def test_unknown_document_in_recorded_mode_fails_permanently_with_a_clear_reason(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer)
    c.drawString(72, 720, f"A memo nobody recorded {uuid.uuid4()}")
    c.save()
    upload = _upload(app_db, settings, department, buffer.getvalue())
    assert process_job(app_db, settings, upload.job_id) == "dead"
    document = _document(app_db, upload.document.id)
    assert document.status == "failed"
    assert document.status_reason == "ai.recording_missing"


def test_sql_and_python_renewal_dates_agree(migrated: Engine) -> None:
    from datetime import date

    from ledgerlens.modules.contracts.domain.renewal import next_renewal

    cases = [
        (date(2026, 8, 31), True, 12, date(2026, 12, 28)),
        (date(2024, 2, 29), True, 12, date(2026, 12, 28)),
        (date(2020, 1, 31), True, 1, date(2026, 12, 28)),
        (date(2027, 1, 31), False, None, date(2026, 12, 28)),
    ]
    with migrated.connect() as conn:
        for end, auto, months, today in cases:
            sql = conn.execute(
                text("SELECT contract_next_renewal(:e, :a, :m, :t)"),
                {"e": end, "a": auto, "m": months, "t": today},
            ).scalar_one()
            assert sql == next_renewal(end, auto, months, today)
