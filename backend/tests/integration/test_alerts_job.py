"""The daily alert job with frozen time: repeated runs, missed days and delivery.

A sample contract (C08, auto-renewing, term ends 14 February 2027) is processed into a fresh
department; a notification rule scoped to that department drives the alerts.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from freezegun import freeze_time
from sqlalchemy import text

from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.notify import FileMailSender, LogTeamsSender
from ledgerlens.core.storage import build_object_store
from ledgerlens.core.web import UnitOfWork
from ledgerlens.modules.alerts import service as alerts
from ledgerlens.modules.documents import service as documents
from ledgerlens.worker.consumer import JobContext
from ledgerlens.worker.finance_jobs import build_alerts_deliver_handler
from ledgerlens.worker.scheduler import Scheduler, ScheduleSpec
from tests.conftest import process_job, sample_bytes

pytestmark = pytest.mark.integration

RENEWAL = date(2027, 2, 14)


@pytest.fixture
def contract_department(app_db: Database, settings: Settings, department: uuid.UUID) -> uuid.UUID:
    with app_db.transaction(DbContext.system()) as conn:
        upload = documents.upload_document(
            conn,
            store=build_object_store(settings),
            settings=settings,
            principal=None,
            department_id=department,
            filename="C08.pdf",
            data=sample_bytes("contracts/C08-atlas-hardware-maintenance.pdf"),
            source="seed",
        )
    assert process_job(app_db, settings, upload.job_id) == "succeeded"
    return department


@pytest.fixture
def rule(
    app_db: Database, settings: Settings, contract_department: uuid.UUID
) -> Iterator[alerts.NotificationRule]:
    with app_db.transaction(DbContext.system()) as conn:
        created = alerts.create_rule(
            UnitOfWork.system(conn),
            alerts.RuleInput(
                name=f"Test rule {uuid.uuid4().hex[:6]}",
                enabled=True,
                event_types=["renewal"],
                contract_types=[],
                department_id=contract_department,
                min_value=None,
                max_value=None,
                value_currency=None,
                days_before=[76, 73],
                channels=["email", "teams"],
                recipients=["finance@ledgerlens.example"],
                notify_owners=False,
            ),
            max_rules=settings.alerts_max_rules,
        )
    yield created
    with app_db.transaction(DbContext.system()) as conn:
        alerts.archive_rule(UnitOfWork.system(conn), created.id, if_match=created.etag)


def _alerts(app_db: Database, rule_id: uuid.UUID) -> list[dict[str, object]]:
    with app_db.transaction(DbContext.system()) as conn:
        rows = conn.execute(
            text(
                "SELECT days_before, run_date, fire_on, event_date, caught_up FROM alerts"
                " WHERE rule_id = :r ORDER BY days_before DESC"
            ),
            {"r": rule_id},
        ).mappings()
        return [dict(r) for r in rows]


def test_running_twice_on_the_same_day_creates_no_duplicates(
    app_db: Database, settings: Settings, rule: alerts.NotificationRule
) -> None:
    day = RENEWAL - timedelta(days=74)  # the 76-day threshold is reached, 73 is not
    with freeze_time(datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=6)):
        first = alerts.run_daily(app_db, settings, day)
        second = alerts.run_daily(app_db, settings, day)
    assert first.created >= 1
    assert second.created == 0
    rows = _alerts(app_db, rule.id)
    assert [(r["days_before"], r["caught_up"]) for r in rows] == [(76, False)]
    assert rows[0]["event_date"] == RENEWAL
    assert rows[0]["fire_on"] == RENEWAL - timedelta(days=76)


def test_missed_days_are_caught_up_one_day_at_a_time(
    app_db: Database, settings: Settings, rule: alerts.NotificationRule
) -> None:
    start = RENEWAL - timedelta(days=75)  # 1 December 2026
    spec = ScheduleSpec(
        name=f"alerts-daily-test-{uuid.uuid4().hex[:8]}",
        job_type=alerts.DAILY_JOB_TYPE,
        interval=timedelta(days=1),
        catch_up=True,
        max_catch_up=31,
    )
    with freeze_time(
        datetime.combine(start, datetime.min.time(), UTC) + timedelta(hours=9)
    ) as clock:
        scheduler = Scheduler(app_db, [spec])
        scheduler.ensure()
        assert scheduler.tick() == 0
        # The worker is down for three days, then comes back.
        clock.move_to(
            datetime.combine(start + timedelta(days=3), datetime.min.time(), UTC)
            + timedelta(hours=9)
        )
        assert scheduler.tick() == 3
        assert scheduler.tick() == 0  # the windows are recorded; a second tick adds nothing
        with app_db.transaction(DbContext.system()) as conn:
            job_ids = [
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT job_id FROM scheduler_runs r"
                        " JOIN schedules s ON s.id = r.schedule_id"
                        " WHERE s.name = :n ORDER BY r.window_start"
                    ),
                    {"n": spec.name},
                ).all()
            ]
        for job_id in job_ids:
            assert process_job(app_db, settings, job_id) == "succeeded"
        # Running the last day again by hand changes nothing.
        assert alerts.run_daily(app_db, settings, start + timedelta(days=3)).created == 0
    rows = _alerts(app_db, rule.id)
    # Day 1 of the outage reached the 76-day threshold, day 2 the 73-day one; day 3 added none.
    assert [(r["days_before"], r["run_date"], r["caught_up"]) for r in rows] == [
        (76, start + timedelta(days=1), True),
        (73, start + timedelta(days=2), True),
    ]


def test_new_alerts_are_delivered_once_by_mail_and_teams(
    app_db: Database, settings: Settings, rule: alerts.NotificationRule, tmp_path: Path
) -> None:
    day = RENEWAL - timedelta(days=74)
    with freeze_time(datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=6)):
        alerts.run_daily(app_db, settings, day)
    with app_db.transaction(DbContext.system()) as conn:
        alert_id = conn.execute(
            text("SELECT id FROM alerts WHERE rule_id = :r"), {"r": rule.id}
        ).scalar_one()
    handler = build_alerts_deliver_handler(
        settings, mail=FileMailSender(tmp_path, "ledgerlens@example.com"), teams=LogTeamsSender()
    )
    with app_db.transaction(DbContext.system()) as conn:
        job_id = conn.execute(
            text("SELECT id FROM jobs WHERE idempotency_key = :k"),
            {"k": f"{alerts.DELIVER_JOB_TYPE}:{alert_id}"},
        ).scalar_one()
        job = (
            conn.execute(text("SELECT * FROM jobs WHERE id = :id"), {"id": job_id}).mappings().one()
        )
    from ledgerlens.core.jobs import Job
    from ledgerlens.core.time import system_clock

    ctx = JobContext(Job.from_row(job), app_db, system_clock, "test")
    first = handler(ctx)
    second = handler(ctx)
    assert {d["channel"] for d in first["deliveries"]} == {"email", "teams"}
    assert first == second
    messages = list(tmp_path.glob("*.eml"))
    assert len(messages) == 1
    body = messages[0].read_text()
    assert "Renewal in 76 days" in body
    assert "finance@ledgerlens.example" in body
