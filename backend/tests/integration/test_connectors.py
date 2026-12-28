"""Connector fixture tests against the real database: every connector imports what its fixture
holds, never twice, and handles token expiry, throttling with Retry-After, expired delta tokens
(full resync) and source downtime."""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from ledgerlens.core import jobs
from ledgerlens.core.config import REPO_ROOT, Settings, resolve_path
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.jobs import Job, RetryLater
from ledgerlens.core.storage import build_object_store
from ledgerlens.core.time import ManualClock
from ledgerlens.modules.connectors import repository as connectors_repo
from ledgerlens.modules.connectors import service as connectors
from ledgerlens.modules.connectors.domain import Connector, SourceUnavailable
from ledgerlens.modules.connectors.service.sources import FIXTURE_SOURCES, build_source
from ledgerlens.worker.admin_jobs import build_sync_handler
from ledgerlens.worker.consumer import Worker
from tests.conftest import sample_bytes

pytestmark = pytest.mark.integration

FIXTURES = REPO_ROOT / "samples" / "connectors"


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data


class Factory:
    """Builds fixture sources from in-memory fixtures, so a test can add changes between syncs
    and keep the last source to inspect its calls."""

    def __init__(self, fixture: dict[str, Any], failures: list[dict[str, Any]] | None = None):
        self.fixture = fixture
        self.failures = failures or []
        self.last: Any = None

    def __call__(self, kind: str, config: Mapping[str, Any], settings: Settings) -> Connector:
        if kind == "drop_folder":
            source = build_source(kind, config, settings)
        else:
            source = FIXTURE_SOURCES[kind](
                copy.deepcopy(self.fixture),
                files_root=resolve_path(settings.connector_fixture_files_path),
                failures=copy.deepcopy(self.failures),
            )
        self.last = source
        return source


def make_connector(
    app_db: Database, kind: str, department: uuid.UUID | None, config: dict[str, Any]
) -> uuid.UUID:
    now = datetime.now(UTC)
    with app_db.transaction(DbContext.system()) as conn:
        connector_id = connectors_repo.insert_connector(
            conn,
            {
                "name": f"test {kind} {uuid.uuid4().hex[:8]}",
                "kind": kind,
                "department_id": department,
                "config": config,
                "sync_interval_minutes": 30,
            },
            now,
        )
        # Tests run syncs directly; the scheduler must never pick these up on its own.
        connectors_repo.update_connector(
            conn, connector_id, {"next_sync_at": now + timedelta(days=1)}, now=now
        )
    CREATED.append(connector_id)
    return connector_id


def run(
    app_db: Database, settings: Settings, connector_id: uuid.UUID, factory: Factory
) -> connectors.SyncResult:
    return connectors.sync(
        app_db,
        settings,
        build_object_store(settings),
        connector_id,
        source_factory=factory,
    )


def connector_row(app_db: Database, connector_id: uuid.UUID) -> Any:
    with app_db.transaction(DbContext.system()) as conn:
        return connectors.get_connector(conn, connector_id)


def item_statuses(app_db: Database, connector_id: uuid.UUID) -> dict[tuple[str, str], str]:
    with app_db.transaction(DbContext.system()) as conn:
        rows = connectors_repo.list_items(conn, connector_id, limit=200, position=None, status=None)
    return {(r["external_id"], r["version"]): r["status"] for r in rows}


def documents_in(app_db: Database, department: uuid.UUID) -> list[str]:
    with app_db.transaction(DbContext.system()) as conn:
        rows = conn.execute(
            text(
                "SELECT filename FROM documents WHERE department_id = :d AND source = 'connector'"
                " AND archived_at IS NULL ORDER BY filename"
            ),
            {"d": department},
        ).all()
    return [r[0] for r in rows]


CREATED: list[uuid.UUID] = []


@pytest.fixture(autouse=True)
def _samples_and_cleanup(migrated: Engine) -> Iterator[None]:
    sample_bytes("contracts/C07-quantix-analytics-licence.pdf")
    yield
    # Test connectors are archived afterwards so they never show in Admin (e2e shares the DB).
    with migrated.begin() as conn:
        conn.execute(
            text("UPDATE connectors SET archived_at = now(), enabled = false WHERE id = ANY(:ids)"),
            {"ids": list(CREATED)},
        )
    CREATED.clear()


# --------------------------------------------------------------------------- SharePoint


def test_sharepoint_full_sync_then_delta_never_imports_twice(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    fixture = load("sharepoint.json")
    factory = Factory(fixture)
    connector_id = make_connector(app_db, "sharepoint", department, {"fixture": "sharepoint.json"})

    first = run(app_db, settings, connector_id, factory)
    assert first.mode == "full"
    assert first.stats["imported"] == 2
    assert first.stats["skipped"] == 0
    assert documents_in(app_db, department) == [
        "C07-quantix-analytics-licence.pdf",
        "C10-sentinel-endpoint-security.pdf",
    ]
    row = connector_row(app_db, connector_id)
    assert row["status"] == "ok"
    assert row["cursor"] == "delta:4"
    assert row["next_sync_at"] is not None
    assert row["consecutive_failures"] == 0
    # Each imported document has a processing job, like an upload.
    with app_db.transaction(DbContext.system()) as conn:
        queued = conn.execute(
            text(
                "SELECT count(*) FROM jobs j JOIN documents d ON d.job_id = j.id"
                " WHERE d.department_id = :d AND j.job_type = 'documents.process'"
            ),
            {"d": department},
        ).scalar_one()
    assert queued == 2

    second = run(app_db, settings, connector_id, factory)
    assert second.mode == "delta"
    assert second.stats["deleted"] == 1
    assert second.stats["imported"] == 0
    # A new version of a file with the same content is recognised as already in the library.
    fixture["changes"].append(
        {
            "change": 6,
            "id": "01SP7QUANTIX",
            "name": "C07-quantix-analytics-licence.pdf",
            "eTag": '"{6A1F07},2"',
            "file": "contracts/C07-quantix-analytics-licence.pdf",
        }
    )
    third = run(app_db, settings, connector_id, factory)
    assert third.stats["duplicates"] == 1
    assert third.stats["imported"] == 0
    statuses = item_statuses(app_db, connector_id)
    assert statuses[("01SP7QUANTIX", '"{6A1F07},2"')] == "duplicate"
    assert statuses[("01SPNOTES", "deleted-5")] == "deleted"
    assert len(documents_in(app_db, department)) == 2
    assert all(call.startswith("GET ") for call in factory.last.calls)


def test_expired_access_token_is_refreshed_and_counted(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    fixture = load("sharepoint.json") | {"tokenLifetimeCalls": 1}
    factory = Factory(fixture)
    connector_id = make_connector(app_db, "sharepoint", department, {})
    result = run(app_db, settings, connector_id, factory)
    assert result.stats["imported"] == 2
    # list (1 call), fetch C07 (expired -> refresh -> retry), fetch C10 (same)
    assert result.stats["tokenRefreshes"] == 2
    assert connector_row(app_db, connector_id)["token_refreshes"] == 2


def test_expired_delta_token_triggers_a_full_resync_without_duplicates(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    fixture = load("sharepoint.json")
    factory = Factory(fixture)
    connector_id = make_connector(app_db, "sharepoint", department, {})
    run(app_db, settings, connector_id, factory)
    fixture["oldestValidChange"] = 10  # the stored token delta:4 is now too old (410)
    result = run(app_db, settings, connector_id, factory)
    assert result.mode == "full"
    assert result.stats["fullResyncs"] == 1
    assert result.stats["unchanged"] == 2
    assert result.stats["imported"] == 0
    row = connector_row(app_db, connector_id)
    assert row["full_resyncs"] == 1
    assert row["last_full_resync_at"] is not None
    assert len(documents_in(app_db, department)) == 2


def test_throttling_keeps_progress_and_retries_after_retry_after(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    fixture = load("sharepoint.json") | {"pageSize": 1, "tokenLifetimeCalls": 0}
    # Call 1 lists page 1, call 2 fetches C07, call 3 (the second page) is throttled.
    factory = Factory(fixture, failures=[{"call": 3, "error": "throttled", "retryAfter": 120}])
    connector_id = make_connector(app_db, "sharepoint", department, {})
    with pytest.raises(RetryLater) as raised:
        run(app_db, settings, connector_id, factory)
    assert raised.value.seconds == 120
    row = connector_row(app_db, connector_id)
    assert row["status"] == "throttled"
    assert row["last_error_code"] == "connector.throttled"
    assert row["cursor"] == "delta:1"  # page 1 is kept
    with app_db.transaction(DbContext.system()) as conn:
        runs = connectors.list_runs(conn, connector_id)
    assert runs[0]["status"] == "throttled"
    assert runs[0]["stats"]["retryAfterSeconds"] == 120

    factory.failures = []
    resumed = run(app_db, settings, connector_id, factory)
    assert resumed.mode == "delta"
    assert resumed.stats["imported"] == 1  # C10 only; C07 came in before the 429
    assert len(documents_in(app_db, department)) == 2


def test_throttling_without_retry_after_waits_the_configured_default(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    factory = Factory(load("mailbox.json"), failures=[{"call": 1, "error": "throttled"}])
    connector_id = make_connector(app_db, "mailbox", department, {})
    with pytest.raises(RetryLater) as raised:
        run(app_db, settings, connector_id, factory)
    assert raised.value.seconds == settings.connector_default_retry_after_seconds


def test_worker_requeues_a_throttled_sync_no_earlier_than_retry_after(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    factory = Factory(
        load("sharepoint.json"), failures=[{"call": 1, "error": "throttled", "retryAfter": 300}]
    )
    connector_id = make_connector(app_db, "sharepoint", department, {})
    clock = ManualClock(datetime.now(UTC))
    with app_db.transaction(DbContext.system()) as conn:
        job_id = jobs.enqueue(
            conn,
            connectors.SYNC_JOB_TYPE,
            payload={"connectorId": str(connector_id), "trigger": "manual"},
            idempotency_key=f"test-throttle-{connector_id}",
            clock=clock,
        )
        job = jobs.claim(conn, "test", job_types=[connectors.SYNC_JOB_TYPE], clock=clock)
    assert job is not None
    assert job.id == job_id
    worker = Worker(
        app_db,
        {connectors.SYNC_JOB_TYPE: build_sync_handler(settings, source_factory=factory)},
        clock=clock,
    )
    assert worker.execute(job) == "queued"
    with app_db.transaction(DbContext.system()) as conn:
        after = jobs.get(conn, job_id)
    assert after is not None
    assert after.next_run_at >= clock.now() + timedelta(seconds=300)
    assert (after.last_error or "").startswith("RetryLater")


def test_source_downtime_degrades_then_errors_and_dead_letters(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    factory = Factory(load("mailbox.json"), failures=[{"call": 1, "error": "unavailable"}])
    connector_id = make_connector(app_db, "mailbox", department, {})
    for expected in ("degraded", "degraded", "error"):
        with pytest.raises(SourceUnavailable):
            run(app_db, settings, connector_id, factory)
        assert connector_row(app_db, connector_id)["status"] == expected
    assert connector_row(app_db, connector_id)["consecutive_failures"] == 3

    # Through the worker: retries with backoff until max attempts, then dead-letter.
    clock = ManualClock(datetime.now(UTC))
    with app_db.transaction(DbContext.system()) as conn:
        job_id = jobs.enqueue(
            conn,
            connectors.SYNC_JOB_TYPE,
            payload={"connectorId": str(connector_id)},
            idempotency_key=f"test-down-{connector_id}",
            max_attempts=2,
            clock=clock,
        )
    worker = Worker(
        app_db,
        {connectors.SYNC_JOB_TYPE: build_sync_handler(settings, source_factory=factory)},
        clock=clock,
    )
    statuses = []
    for _ in range(2):
        with app_db.transaction(DbContext.system()) as conn:
            conn.execute(
                text("UPDATE jobs SET next_run_at = :now WHERE id = :id"),
                {
                    "now": clock.now(),
                    "id": job_id,
                },
            )
            row = (
                conn.execute(
                    text(
                        "UPDATE jobs SET status = 'running', attempts = attempts + 1 WHERE id = :id"
                        " RETURNING *"
                    ),
                    {"id": job_id},
                )
                .mappings()
                .one()
            )
        statuses.append(worker.execute(Job.from_row(row)))
    assert statuses == ["queued", "dead"]
    with app_db.transaction(DbContext.system()) as conn:
        dead = jobs.get(conn, job_id)
    assert dead is not None
    assert "SourceUnavailable" in (dead.dead_letter_reason or "")

    factory.failures = []
    recovered = run(app_db, settings, connector_id, factory)
    assert recovered.status == "succeeded"
    row = connector_row(app_db, connector_id)
    assert row["status"] == "ok"
    assert row["consecutive_failures"] == 0


# --------------------------------------------------------------------------- other connectors


def test_mailbox_imports_pdf_attachments_and_skips_the_rest(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    sample_bytes("invoices/I05-quantix-clean.pdf")
    connector_id = make_connector(app_db, "mailbox", department, {})
    result = run(app_db, settings, connector_id, Factory(load("mailbox.json")))
    assert result.stats["pages"] == 2
    assert result.stats["imported"] == 3
    assert result.stats["skipped"] == 2  # the inline logo and the zip
    assert documents_in(app_db, department) == [
        "I05-quantix-clean.pdf",
        "I06-atlas-clean.pdf",
        "I09-sentinel-clean.pdf",
    ]
    again = run(app_db, settings, connector_id, Factory(load("mailbox.json")))
    assert again.stats["seen"] == 0  # the cursor is past every message


def test_manageengine_imports_contract_attachments_read_only(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    factory = Factory(load("manageengine.json"))
    connector_id = make_connector(app_db, "manageengine", department, {})
    result = run(app_db, settings, connector_id, factory)
    assert result.stats["imported"] == 1
    assert documents_in(app_db, department) == ["C08-atlas-hardware-maintenance.pdf"]
    assert factory.last.calls
    assert all(c.startswith("GET ") for c in factory.last.calls)
    with app_db.transaction(DbContext.system()) as conn:
        audit = conn.execute(
            text(
                "SELECT count(*) FROM audit_log WHERE action = 'connector.item_imported'"
                " AND department_id = :d"
            ),
            {"d": department},
        ).scalar_one()
    assert audit == 1


def test_ppm_syncs_project_codes_and_updates_changed_versions(
    app_db: Database, settings: Settings
) -> None:
    fixture = load("ppm.json")
    suffix = uuid.uuid4().hex[:6].upper()
    for project in fixture["projects"]:
        project["code"] = f"{project['code']}-{suffix}"
    factory = Factory(fixture)
    connector_id = make_connector(app_db, "ppm", None, {})
    first = run(app_db, settings, connector_id, factory)
    assert first.stats["records"] == 12
    assert first.stats["pages"] == 2
    with app_db.transaction(DbContext.system()) as conn:
        projects = {
            p["code"]: p
            for p in connectors.list_projects(conn, department_codes=None, status=None)
            if p["code"].endswith(suffix)
        }
        it_only = connectors.list_projects(conn, department_codes=["IT"], status=None)
    assert len(projects) == 12
    assert projects[f"PRJ-ERP-05-{suffix}"]["status"] == "on_hold"
    assert all(p["department_code"] == "IT" for p in it_only)

    fixture["projects"][4] |= {"status": "active", "version": 2, "updatedAt": "2026-12-01T00:00Z"}
    second = run(app_db, settings, connector_id, factory)
    assert second.stats["records"] == 1
    with app_db.transaction(DbContext.system()) as conn:
        updated = [
            p
            for p in connectors.list_projects(conn, department_codes=None, status="active")
            if p["code"] == f"PRJ-ERP-05-{suffix}"
        ]
    assert updated
    assert updated[0]["source_version"] == "2"


def test_drop_folder_imports_new_files_and_recognises_changed_ones(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    folder = f"test-{uuid.uuid4().hex[:8]}"
    root: Path = resolve_path(settings.connector_drop_folder_path) / folder
    root.mkdir(parents=True)
    (root / "C07.pdf").write_bytes(sample_bytes("contracts/C07-quantix-analytics-licence.pdf"))
    (root / "readme.txt").write_text("not a document")
    connector_id = make_connector(app_db, "drop_folder", department, {"folder": folder})
    factory = Factory({})
    first = run(app_db, settings, connector_id, factory)
    assert (first.stats["imported"], first.stats["skipped"]) == (1, 1)
    second = run(app_db, settings, connector_id, factory)
    assert second.stats["unchanged"] == 2
    (root / "C10.pdf").write_bytes(sample_bytes("contracts/C10-sentinel-endpoint-security.pdf"))
    third = run(app_db, settings, connector_id, factory)
    assert third.stats["imported"] == 1
    assert documents_in(app_db, department) == ["C07.pdf", "C10.pdf"]


def test_scheduler_queues_only_due_enabled_connectors(
    app_db: Database, settings: Settings, department: uuid.UUID
) -> None:
    due = make_connector(app_db, "ppm", None, {})
    later = make_connector(app_db, "ppm", None, {})
    off = make_connector(app_db, "ppm", None, {})
    now = datetime.now(UTC)
    with app_db.transaction(DbContext.system()) as conn:
        connectors_repo.update_connector(
            conn, due, {"next_sync_at": now - timedelta(minutes=1)}, now=now
        )
        connectors_repo.update_connector(conn, off, {"enabled": False}, now=now)
    connectors.enqueue_due(app_db)
    connectors.enqueue_due(app_db)  # a sync already queued is not queued again
    with app_db.transaction(DbContext.system()) as conn:
        rows = conn.execute(
            text(
                "SELECT payload->>'connectorId' FROM jobs WHERE job_type = :t"
                " AND status = 'queued' AND payload->>'connectorId' = ANY(:ids)"
            ),
            {"t": connectors.SYNC_JOB_TYPE, "ids": [str(due), str(later), str(off)]},
        ).all()
        conn.execute(
            text("UPDATE connectors SET enabled = false WHERE id = ANY(:ids)"),
            {"ids": [due, later, off]},
        )
        conn.execute(
            text("UPDATE jobs SET status = 'cancelled' WHERE payload->>'connectorId' = :id"),
            {"id": str(due)},
        )
    assert [r[0] for r in rows] == [str(due)]
