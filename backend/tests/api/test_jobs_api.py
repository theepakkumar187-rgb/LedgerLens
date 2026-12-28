"""Jobs API: visibility, dead-letter retry with audit in the same transaction, SSE, idempotency."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from ledgerlens.core import jobs
from ledgerlens.core.db import Database
from ledgerlens.core.ids import new_id

pytestmark = pytest.mark.integration


def _user_id(client: TestClient, headers: dict[str, str]) -> uuid.UUID:
    return uuid.UUID(client.get("/api/v1/me", headers=headers).json()["id"])


def _job(app_db: Database, requested_by: uuid.UUID | None, *, dead: bool = False) -> uuid.UUID:
    with app_db.system_transaction() as conn:
        job_id = jobs.enqueue(
            conn,
            "test.api",
            payload={},
            idempotency_key=f"api:{new_id()}",
            requested_by=requested_by,
        )
        if dead:
            conn.execute(
                text(
                    "UPDATE jobs SET status = 'dead', attempts = 5, dead_letter_reason = 'x'"
                    " WHERE id = :id"
                ),
                {"id": job_id},
            )
    return job_id


def test_users_see_their_own_jobs_and_admin_sees_all(
    client: TestClient, app_db: Database, auth_headers: dict[str, dict[str, str]]
) -> None:
    owner = _user_id(client, auth_headers["owner.it"])
    job_id = _job(app_db, owner)
    mine = client.get(f"/api/v1/jobs/{job_id}", headers=auth_headers["owner.it"])
    assert mine.status_code == 200
    body = mine.json()
    assert body["jobType"] == "test.api"
    assert body["status"] == "queued"
    assert body["progress"] == {"current": 0, "total": 0, "message": ""}
    assert mine.headers["etag"]
    assert (
        client.get(f"/api/v1/jobs/{job_id}", headers=auth_headers["viewer.it"]).status_code == 404
    )
    assert client.get(f"/api/v1/jobs/{job_id}", headers=auth_headers["admin"]).status_code == 200


def test_retry_dead_job_writes_audit_in_same_transaction(
    client: TestClient,
    app_db: Database,
    migrated: Engine,
    auth_headers: dict[str, dict[str, str]],
) -> None:
    job_id = _job(app_db, None, dead=True)
    response = client.post(
        f"/api/v1/jobs/{job_id}/retries",
        headers={**auth_headers["admin"], "X-Request-Id": "rq-retry-1"},
    )
    assert response.status_code == 202, response.text
    assert response.headers["location"] == f"/api/v1/jobs/{job_id}"
    assert response.json()["status"] == "queued"
    with migrated.connect() as conn:
        audit = (
            conn.execute(
                text(
                    "SELECT action, entity_type, request_id, before, after FROM audit_log"
                    " WHERE entity_id = :id"
                ),
                {"id": str(job_id)},
            )
            .mappings()
            .all()
        )
    assert len(audit) == 1
    assert audit[0]["action"] == "job.retried"
    assert audit[0]["request_id"] == "rq-retry-1"
    assert audit[0]["before"]["status"] == "dead"


def test_failed_mutation_rolls_back_without_audit(
    client: TestClient, app_db: Database, migrated: Engine, auth_headers: dict[str, dict[str, str]]
) -> None:
    job_id = _job(app_db, None)  # queued, not dead
    request_id = f"rq-no-{job_id}"
    response = client.post(
        f"/api/v1/jobs/{job_id}/retries",
        headers={**auth_headers["admin"], "X-Request-Id": request_id},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "job.not_dead"
    with migrated.connect() as conn:
        count = conn.execute(
            text("SELECT count(*) FROM audit_log WHERE request_id = :r"), {"r": request_id}
        ).scalar_one()
    assert count == 0


def test_non_admin_cannot_retry(
    client: TestClient, app_db: Database, auth_headers: dict[str, dict[str, str]]
) -> None:
    job_id = _job(app_db, None, dead=True)
    response = client.post(f"/api/v1/jobs/{job_id}/retries", headers=auth_headers["finance"])
    assert response.status_code == 403
    assert response.json()["code"] == "auth.forbidden"


def test_job_events_stream_ends_for_terminal_jobs(
    client: TestClient, app_db: Database, auth_headers: dict[str, dict[str, str]]
) -> None:
    owner = _user_id(client, auth_headers["owner.it"])
    job_id = _job(app_db, owner)
    with app_db.system_transaction() as conn:
        jobs.update_progress(conn, job_id, current=2, total=2, message="done")
        jobs.complete(conn, job_id, {"pages": 2})
    with client.stream(
        "GET", f"/api/v1/jobs/{job_id}/events", headers=auth_headers["owner.it"]
    ) as stream:
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        body = "".join(stream.iter_text())
    events = [block for block in body.strip().split("\n\n") if block]
    assert events[0].splitlines()[1] == "event: job"
    payload = json.loads(events[0].splitlines()[2].removeprefix("data: "))
    assert payload["status"] == "succeeded"
    assert payload["result"] == {"pages": 2}
    assert events[-1].startswith("event: end")
    other = client.get(f"/api/v1/jobs/{job_id}/events", headers=auth_headers["viewer.ops"])
    assert other.status_code == 404


def test_idempotency_key_replays_and_detects_reuse(
    client: TestClient, app_db: Database, migrated: Engine, auth_headers: dict[str, dict[str, str]]
) -> None:
    job_id = _job(app_db, None, dead=True)
    headers = {**auth_headers["admin"], "Idempotency-Key": f"retry-{job_id}"}
    first = client.post(f"/api/v1/jobs/{job_id}/retries", headers=headers)
    second = client.post(f"/api/v1/jobs/{job_id}/retries", headers=headers)
    assert first.status_code == second.status_code == 202
    assert second.json() == first.json()
    assert second.headers["idempotent-replayed"] == "true"
    assert second.headers["location"] == first.headers["location"]
    with migrated.connect() as conn:
        audits = conn.execute(
            text("SELECT count(*) FROM audit_log WHERE entity_id = :id"), {"id": str(job_id)}
        ).scalar_one()
    assert audits == 1  # the replay did not run the handler again

    other_job = _job(app_db, None, dead=True)
    reused = client.post(f"/api/v1/jobs/{other_job}/retries", headers=headers)
    assert reused.status_code == 422
    assert reused.json()["code"] == "idempotency.key_reused"

    bad_key = client.post(
        f"/api/v1/jobs/{other_job}/retries",
        headers={**auth_headers["admin"], "Idempotency-Key": "a b"},
    )
    assert bad_key.status_code == 400
