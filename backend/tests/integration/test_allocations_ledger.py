"""Invoices to allocations to the ledger, end to end through the API.

One department gets the sample vendor master and budget (import wizard), then sample invoices
run through the real pipeline in recorded mode. Covers: automatic posting, idempotent confirm
(one ledger row however often it is confirmed), concurrent confirms, over-budget reasons,
balances computed only from the ledger, reversal rows, reassign, split, learned rules, bulk
confirm, row-level security and the append-only ledger.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.errors import AppError
from ledgerlens.core.ids import new_id
from ledgerlens.core.web import UnitOfWork
from ledgerlens.devtools.mock_oidc import MockOidcProvider
from ledgerlens.modules.allocations import repository as allocations_repo
from ledgerlens.modules.allocations import service as allocations
from ledgerlens.modules.allocations.repository import find_rule
from ledgerlens.modules.invoices import service as invoices
from tests.finance import import_budget, seed_vendor_master, upload_invoice

pytestmark = pytest.mark.integration


def _headers(oidc: MockOidcProvider, username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {oidc.mint_access_token(username)}"}


@pytest.fixture(scope="module")
def env(
    migrated: Engine,
    app_db: Database,
    settings: Settings,
    client: TestClient,
    oidc: MockOidcProvider,
) -> Iterator[dict[str, Any]]:
    department_id = new_id()
    code = f"T{department_id.hex[-8:]}"
    with migrated.begin() as conn:
        conn.execute(
            text("INSERT INTO departments (id, code, name) VALUES (:id, :code, 'Finance test')"),
            {"id": department_id, "code": code},
        )
    seed_vendor_master(app_db)
    finance = _headers(oidc, "finance")
    versions = import_budget(client, finance, code)
    documents = {
        sample: upload_invoice(app_db, settings, department_id, sample)
        for sample in ("I01", "I05", "I17", "I18", "I15", "I13", "I16")
    }
    with app_db.transaction(DbContext.system()) as conn:
        ids = {s: invoices.invoice_for_document(conn, d) for s, d in documents.items()}
        allocs = allocations.allocations_for_invoices(conn, [i for i in ids.values() if i])
    yield {
        "department_id": department_id,
        "code": code,
        "versions": versions,
        "invoices": ids,
        "allocations": {s: allocs[i].id for s, i in ids.items() if i in allocs},
        "finance": finance,
    }
    with migrated.begin() as conn:
        conn.execute(
            text("UPDATE departments SET archived_at = now() WHERE id = :id"), {"id": department_id}
        )


def _get(client: TestClient, headers: dict[str, str], allocation_id: uuid.UUID) -> Any:
    response = client.get(f"/api/v1/allocations/{allocation_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response


def _ledger(client: TestClient, headers: dict[str, str], allocation_id: uuid.UUID) -> list[Any]:
    response = client.get(f"/api/v1/allocations/{allocation_id}/ledger-entries", headers=headers)
    assert response.status_code == 200
    items: list[Any] = response.json()["items"]
    return items


def _confirm(
    client: TestClient,
    headers: dict[str, str],
    allocation_id: uuid.UUID,
    etag: str,
    *,
    key: str | None = None,
    body: dict[str, Any] | None = None,
) -> Any:
    return client.post(
        f"/api/v1/allocations/{allocation_id}/confirmations",
        headers={**headers, "If-Match": etag, "Idempotency-Key": key or str(uuid.uuid4())},
        json=body or {},
    )


def test_budget_import_commits_a_version_with_valid_lines(env: dict[str, Any]) -> None:
    [version] = env["versions"]["versions"]
    assert version["fiscalYear"] == "FY2027"
    assert version["status"] == "active"
    assert version["lineCount"] == 30  # the pasted-twice row and the hidden row are left out


def test_clean_invoice_is_posted_automatically(client: TestClient, env: dict[str, Any]) -> None:
    allocation = _get(client, env["finance"], env["allocations"]["I01"]).json()
    assert allocation["status"] == "confirmed"
    assert allocation["decision"] == "auto"
    assert allocation["method"] == "model"
    assert allocation["confidence"] >= 0.9
    assert allocation["amount"] == {"amount": "13650.0000", "currency": "EUR"}
    [entry] = _ledger(client, env["finance"], env["allocations"]["I01"])
    assert entry["entryType"] == "posting"
    assert entry["lineKey"].endswith("|FY2027|CC-IT-100|PRJ-CRM-01|EUR")


def test_missing_project_code_goes_to_exceptions_with_top_candidates(
    client: TestClient, env: dict[str, Any]
) -> None:
    allocation = _get(client, env["finance"], env["allocations"]["I17"]).json()
    assert allocation["status"] == "open"
    assert "missing_project_code" in allocation["exceptionReasons"]
    assert allocation["candidates"][0]["projectCode"] == "PRJ-CRM-01"
    queue = client.get("/api/v1/allocation-exceptions", headers=env["finance"]).json()
    assert env["allocations"]["I17"] in {uuid.UUID(i["id"]) for i in queue["items"]}
    assert queue["reasons"].get("missing_project_code", 0) >= 1


def test_double_confirm_creates_one_ledger_row(
    client: TestClient, env: dict[str, Any], migrated: Engine
) -> None:
    allocation_id = env["allocations"]["I17"]
    etag = _get(client, env["finance"], allocation_id).headers["ETag"]
    key = str(uuid.uuid4())
    first = _confirm(client, env["finance"], allocation_id, etag, key=key)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "confirmed"
    # The same request again (network retry): replayed, nothing posted.
    replay = _confirm(client, env["finance"], allocation_id, etag, key=key)
    assert replay.status_code == 200
    assert replay.headers.get("Idempotent-Replayed") == "true"
    # A new confirm with the current ETag: already confirmed, nothing posted.
    again = _confirm(client, env["finance"], allocation_id, first.headers["ETag"])
    assert again.status_code == 200
    # A stale ETag is refused.
    stale = _confirm(client, env["finance"], allocation_id, etag)
    assert stale.status_code == 412
    entries = _ledger(client, env["finance"], allocation_id)
    assert [e["entryType"] for e in entries] == ["posting"]
    with migrated.connect() as conn:
        rows = conn.execute(
            text("SELECT count(*) FROM allocation_ledger WHERE allocation_id = :id"),
            {"id": allocation_id},
        ).scalar_one()
    assert rows == 1


def test_confirmation_teaches_a_rule_for_the_vendor(app_db: Database, env: dict[str, Any]) -> None:
    with app_db.transaction(DbContext.system()) as conn:
        allocation = allocations.get_allocation(conn, env["allocations"]["I17"])
        assert allocation.vendor_id is not None
        rule = find_rule(conn, env["department_id"], allocation.vendor_id, "")
    assert rule is not None
    assert (rule["target_cost_centre"], rule["target_project_code"]) == ("CC-IT-100", "PRJ-CRM-01")


def test_concurrent_confirms_post_once(
    client: TestClient, app_db: Database, env: dict[str, Any], oidc: MockOidcProvider
) -> None:
    allocation_id = env["allocations"]["I15"]
    etag = _get(client, env["finance"], allocation_id).headers["ETag"]
    principal = client.app.state.authenticator.authenticate(  # type: ignore[attr-defined]
        oidc.mint_access_token("finance")
    )
    results: list[str] = []
    barrier = threading.Barrier(2)

    def run() -> None:
        barrier.wait()
        try:
            with app_db.transaction(principal.db_context()) as conn:
                allocations.confirm(
                    UnitOfWork(conn, principal, None, None), allocation_id, if_match=etag
                )
            results.append("ok")
        except AppError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["ok", "precondition_failed"]
    assert len(_ledger(client, env["finance"], allocation_id)) == 1


def test_over_budget_confirm_needs_a_reason(client: TestClient, env: dict[str, Any]) -> None:
    allocation_id = env["allocations"]["I18"]
    response = _get(client, env["finance"], allocation_id)
    assert "over_budget" in response.json()["exceptionReasons"]
    refused = _confirm(client, env["finance"], allocation_id, response.headers["ETag"])
    assert refused.status_code == 422
    assert refused.json()["code"] == "allocation.over_budget_reason_required"
    assert _ledger(client, env["finance"], allocation_id) == []
    accepted = _confirm(
        client,
        env["finance"],
        allocation_id,
        response.headers["ETag"],
        body={"reason": "Approved by the CFO as an unplanned licence purchase."},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["reason"].startswith("Approved by the CFO")


def _balance(
    client: TestClient, env: dict[str, Any], project: str, cost_centre: str | None = None
) -> dict[str, Any]:
    response = client.get(
        "/api/v1/budget-balances",
        headers=env["finance"],
        params={"departmentId": str(env["department_id"]), "q": project, "fiscalYear": "FY2027"},
    )
    assert response.status_code == 200
    [line] = [
        i
        for i in response.json()["items"]
        if i["projectCode"] == project and cost_centre in (None, i["costCentre"])
    ]
    return dict(line)


def test_balances_come_only_from_the_ledger(
    client: TestClient, env: dict[str, Any], migrated: Engine
) -> None:
    line = _balance(client, env, "PRJ-BI-03")
    with migrated.connect() as conn:
        ledger_sum = conn.execute(
            text("SELECT coalesce(sum(amount), 0) FROM allocation_ledger WHERE line_key = :k"),
            {"k": line["lineKey"]},
        ).scalar_one()
    assert Decimal(line["spent"]["amount"]) == Decimal(ledger_sum)
    # I05 (75,000) auto-posted and I18 (75,000) confirmed over budget with a reason.
    assert Decimal(line["spent"]["amount"]) == Decimal("150000")
    assert Decimal(line["remaining"]["amount"]) == Decimal("90000") - Decimal("150000")


def test_reverse_posts_reversal_rows_and_reopens(client: TestClient, env: dict[str, Any]) -> None:
    allocation_id = env["allocations"]["I18"]
    before = _balance(client, env, "PRJ-BI-03")
    etag = _get(client, env["finance"], allocation_id).headers["ETag"]
    missing_reason = client.post(
        f"/api/v1/allocations/{allocation_id}/reversals",
        headers={**env["finance"], "If-Match": etag},
        json={"reason": " "},
    )
    assert missing_reason.status_code == 422
    reversed_ = client.post(
        f"/api/v1/allocations/{allocation_id}/reversals",
        headers={**env["finance"], "If-Match": etag},
        json={"reason": "Charged to the wrong year"},
    )
    assert reversed_.status_code == 200, reversed_.text
    assert reversed_.json()["status"] == "open"
    assert "reversed" in reversed_.json()["exceptionReasons"]
    entries = _ledger(client, env["finance"], allocation_id)
    assert [e["entryType"] for e in entries] == ["posting", "reversal"]
    assert entries[1]["reversesEntryId"] == entries[0]["id"]
    assert Decimal(entries[1]["amount"]["amount"]) == -Decimal(entries[0]["amount"]["amount"])
    after = _balance(client, env, "PRJ-BI-03")
    assert Decimal(before["spent"]["amount"]) - Decimal(after["spent"]["amount"]) == Decimal(
        "75000"
    )


def test_split_across_lines_then_reassign(client: TestClient, env: dict[str, Any]) -> None:
    allocation_id = env["allocations"]["I18"]
    current = _get(client, env["finance"], allocation_id)
    lines = client.get(
        f"/api/v1/allocations/{allocation_id}/candidate-lines", headers=env["finance"]
    ).json()["items"]
    erp = next(i for i in lines if i["projectCode"] == "PRJ-ERP-05")
    data = next(i for i in lines if i["projectCode"] == "PRJ-DAT-15")
    bad = client.post(
        f"/api/v1/allocations/{allocation_id}/splits",
        headers={**env["finance"], "If-Match": current.headers["ETag"]},
        json={
            "parts": [
                {"budgetLineId": erp["budgetLineId"], "amount": "40000.00"},
                {"budgetLineId": data["budgetLineId"], "amount": "1.00"},
            ]
        },
    )
    assert bad.status_code == 422
    split = client.post(
        f"/api/v1/allocations/{allocation_id}/splits",
        headers={**env["finance"], "If-Match": current.headers["ETag"]},
        json={
            "parts": [
                {"budgetLineId": erp["budgetLineId"], "amount": "40000.00"},
                {"budgetLineId": data["budgetLineId"], "amount": "35000.00"},
            ],
            "reason": "Licence shared by the ERP and data platform projects",
        },
    )
    assert split.status_code == 200, split.text
    assert len(split.json()["postings"]) == 2
    moved = client.post(
        f"/api/v1/allocations/{allocation_id}/reassignments",
        headers={**env["finance"], "If-Match": split.headers["ETag"]},
        json={"budgetLineId": erp["budgetLineId"], "reason": "All on the ERP upgrade"},
    )
    assert moved.status_code == 200, moved.text
    [posting] = moved.json()["postings"]
    assert posting["lineKey"] == erp["lineKey"]
    entries = _ledger(client, env["finance"], allocation_id)
    # posting, reversal, two split postings, two reversals, final posting
    assert [e["entryType"] for e in entries].count("reversal") == 3
    assert sum(Decimal(e["amount"]["amount"]) for e in entries) == Decimal("75000")


def test_reject_needs_a_reason_and_blocks_confirm(client: TestClient, env: dict[str, Any]) -> None:
    allocation_id = env["allocations"]["I16"]
    etag = _get(client, env["finance"], allocation_id).headers["ETag"]
    rejected = client.post(
        f"/api/v1/allocations/{allocation_id}/rejections",
        headers={**env["finance"], "If-Match": etag},
        json={"reason": "Charged to the vendor's warranty"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    blocked = _confirm(client, env["finance"], allocation_id, rejected.headers["ETag"])
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "allocation.rejected"


def test_bulk_confirm_reports_each_item(client: TestClient, env: dict[str, Any]) -> None:
    good = _get(client, env["finance"], env["allocations"]["I01"])  # already confirmed
    response = client.post(
        "/api/v1/allocations/bulk-confirmations",
        headers={**env["finance"], "Idempotency-Key": str(uuid.uuid4())},
        json={
            "items": [
                {"allocationId": str(env["allocations"]["I01"]), "etag": good.headers["ETag"]},
                {"allocationId": str(uuid.uuid4()), "etag": '"x.1"'},
            ]
        },
    )
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [r["status"] for r in results] == [200, 404]
    assert results[1]["problem"]["code"] == "allocation.not_found"
    assert len(_ledger(client, env["finance"], env["allocations"]["I01"])) == 1


def test_owner_of_another_department_sees_nothing(
    client: TestClient, env: dict[str, Any], oidc: MockOidcProvider
) -> None:
    owner = _headers(oidc, "owner.it")
    listed = client.get("/api/v1/invoices", headers=owner, params={"limit": 200}).json()
    assert str(env["invoices"]["I01"]) not in {i["id"] for i in listed["items"]}
    assert (
        client.get(f"/api/v1/invoices/{env['invoices']['I01']}", headers=owner).status_code == 404
    )
    hidden = client.get(f"/api/v1/allocations/{env['allocations']['I01']}", headers=owner)
    assert hidden.status_code == 404
    lines = client.get(
        "/api/v1/budget-balances",
        headers=owner,
        params={"departmentId": str(env["department_id"])},
    ).json()
    assert lines["items"] == []


def test_rls_hides_ledger_rows_of_other_departments(app_db: Database, env: dict[str, Any]) -> None:
    other = DbContext(user_id=None, roles=("Owner",), department_ids=(new_id(),))
    with app_db.transaction(other) as conn:
        count = conn.execute(
            text("SELECT count(*) FROM allocation_ledger WHERE department_id = :d"),
            {"d": env["department_id"]},
        ).scalar_one()
        balances = conn.execute(
            text("SELECT count(*) FROM allocation_balances WHERE department_id = :d"),
            {"d": env["department_id"]},
        ).scalar_one()
    assert count == 0
    assert balances == 0


def test_ledger_is_append_only_for_the_app_role(app_db: Database, env: dict[str, Any]) -> None:
    for statement in (
        "UPDATE allocation_ledger SET amount = 0 WHERE department_id = :d",
        "DELETE FROM allocation_ledger WHERE department_id = :d",
    ):
        with pytest.raises(DBAPIError), app_db.transaction(DbContext.system()) as conn:
            conn.execute(text(statement), {"d": env["department_id"]})


def test_reimport_keeps_spend_and_diff_shows_no_changes(
    client: TestClient, env: dict[str, Any]
) -> None:
    before = _balance(client, env, "PRJ-CRM-01")
    versions = import_budget(client, env["finance"], env["code"])["versions"]
    [version] = versions
    diff = client.get(f"/api/v1/budget-versions/{version['id']}/diff", headers=env["finance"])
    assert diff.status_code == 200
    body = diff.json()
    assert body["base"] is not None
    assert (body["added"], body["removed"], body["changed"]) == (0, 0, 0)
    after = _balance(client, env, "PRJ-CRM-01")
    assert after["versionNo"] == before["versionNo"] + 1
    assert after["spent"] == before["spent"]


def test_confirm_after_reimport_uses_the_active_line(
    client: TestClient, env: dict[str, Any]
) -> None:
    allocation_id = env["allocations"]["I13"]
    current = _get(client, env["finance"], allocation_id).json()
    assert current["status"] == "open"
    assert "vendor_unconfirmed" in current["exceptionReasons"]
    response = _confirm(client, env["finance"], allocation_id, current["etag"])
    assert response.status_code == 200
    [posting] = response.json()["postings"]
    balance = _balance(client, env, "PRJ-DC-02", "CC-IT-110")
    assert posting["budgetLineId"] == balance["budgetLineId"]


def test_reassign_takes_the_line_locks_in_sorted_order(
    client: TestClient,
    app_db: Database,
    env: dict[str, Any],
    oidc: MockOidcProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reversal and re-posting lock every affected line in one sorted pass, so two opposite
    reassignments cannot deadlock (review finding)."""
    allocation_id = env["allocations"]["I01"]
    current = _get(client, env["finance"], allocation_id)
    [posting] = current.json()["postings"]
    old_key = posting["lineKey"]
    lines = client.get(
        f"/api/v1/allocations/{allocation_id}/candidate-lines", headers=env["finance"]
    ).json()["items"]
    target = next(i for i in lines if i["lineKey"] != old_key)
    principal = client.app.state.authenticator.authenticate(  # type: ignore[attr-defined]
        oidc.mint_access_token("finance")
    )
    seen: list[str] = []
    original = allocations_repo.lock_line

    def recording_lock(conn: Any, key: str) -> None:
        seen.append(key)
        original(conn, key)

    monkeypatch.setattr(allocations_repo, "lock_line", recording_lock)
    with app_db.transaction(principal.db_context()) as conn:
        allocations.reassign(
            UnitOfWork(conn, principal, None, None),
            allocation_id,
            if_match=current.headers["ETag"],
            budget_line_id=uuid.UUID(target["budgetLineId"]),
            reason="Lock order check",
        )
    first_pass = seen[:2]
    assert sorted(first_pass) == sorted({old_key, target["lineKey"]})
    assert first_pass == sorted(first_pass)
