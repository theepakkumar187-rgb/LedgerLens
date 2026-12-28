"""Search, chat (SSE) and summary endpoints: shapes, ownership, If-Match, rate limit and the
daily spend cap (429 with Retry-After)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ledgerlens.ai.model_client import ModelClient
from ledgerlens.ai.types import ProviderRequest, ProviderResponse, Usage
from ledgerlens.ai.usage import MemoryUsageSink
from ledgerlens.api.app import create_app
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.storage import build_object_store
from ledgerlens.devtools.mock_oidc import MockOidcProvider
from ledgerlens.modules.contracts import service as contracts
from ledgerlens.modules.documents import service as documents
from tests.chat_support import upload
from tests.conftest import make_settings, process_job, sample_bytes

pytestmark = pytest.mark.integration


def parse_sse(body: str) -> list[tuple[str, Any]]:
    events = []
    for block in body.strip().split("\n\n"):
        name, data = "message", None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
        if data is not None:
            events.append((name, data))
    return events


def _conversation(client: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    response = client.post("/api/v1/chat/conversations", json={}, headers=headers)
    assert response.status_code == 201, response.text
    assert response.headers["location"].endswith(response.json()["id"])
    data: dict[str, Any] = response.json()
    return data


# --------------------------------------------------------------------------- search


def test_search_returns_hits_with_snippets_facets_and_validates_input(
    client: TestClient,
    auth_headers: dict[str, dict[str, str]],
    app_db: Database,
    settings: Settings,
    department: uuid.UUID,
) -> None:
    result = upload(app_db, settings, department, "contracts/C10-sentinel-endpoint-security.pdf")
    assert process_job(app_db, settings, result.job_id) == "succeeded"
    admin = auth_headers["admin"]
    response = client.get(
        "/api/v1/search",
        params={"q": '"critical security alerts"', "departmentId": str(department), "limit": 5},
        headers=admin,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["filtersApplied"] == 1
    hit = body["items"][0]
    assert hit["documentId"] == str(result.document.id)
    assert hit["documentType"] == "contract"
    assert hit["vendorName"] == "Sentinel Shield Corp."
    assert hit["contractId"]
    assert hit["page"] == 1
    assert any(s["match"] for s in hit["snippet"])
    assert hit["highlight"]["page"] == 1
    assert hit["highlight"]["pageWidth"] > 0
    assert body["facets"]["documentTypes"]["contract"] >= 1
    # The test department is not one of viewer.it's departments.
    hidden = client.get(
        "/api/v1/search",
        params={"q": '"critical security alerts"', "departmentId": str(department)},
        headers=auth_headers["viewer.it"],
    )
    assert hidden.status_code == 200
    assert hidden.json()["items"] == []
    assert client.get("/api/v1/search", params={"q": "a"}, headers=admin).status_code == 422
    bad = client.get("/api/v1/search", params={"q": "fee", "cursor": "!!"}, headers=admin)
    assert bad.status_code == 400
    filtered = client.get(
        "/api/v1/search",
        params={"q": "fee", "documentType": "invoice", "chunkKind": "table", "sectionKind": "body"},
        headers=admin,
    )
    assert filtered.status_code == 200
    assert filtered.json()["filtersApplied"] == 3


def test_index_status_and_rebuild_are_admin_only(
    client: TestClient, auth_headers: dict[str, dict[str, str]]
) -> None:
    status = client.get("/api/v1/search-index", headers=auth_headers["admin"])
    assert status.status_code == 200
    assert status.json()["currentModel"] == "hash-v1-1024"
    rebuild = client.post(
        "/api/v1/search-index/rebuilds", json={"mode": "reembed"}, headers=auth_headers["admin"]
    )
    assert rebuild.status_code == 202
    assert rebuild.headers["location"].startswith("/api/v1/jobs/")
    assert (
        client.post(
            "/api/v1/search-index/rebuilds",
            json={"mode": "reembed"},
            headers=auth_headers["finance"],
        ).status_code
        == 403
    )


# --------------------------------------------------------------------------- chat


def test_chat_conversation_streams_an_answer_and_stores_both_messages(
    client: TestClient, auth_headers: dict[str, dict[str, str]]
) -> None:
    headers = auth_headers["viewer.it"]
    conversation = _conversation(client, headers)
    url = f"/api/v1/chat/conversations/{conversation['id']}/messages"
    response = client.post(
        url, json={"content": "Which contracts renew in the next 30 days?"}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert names[0] == "message"
    assert names[-1] == "done"
    assert "status" in names
    assert "delta" in names
    done = events[-1][1]
    assert done["role"] == "assistant"
    assert done["status"] == "complete"
    assert done["route"] == "tool"
    assert done["answerType"] == "tool"
    assert done["tool"]["name"] == "renewals_in_window"
    streamed = "".join(data["text"] for name, data in events if name == "delta")
    assert streamed == done["content"]

    detail = client.get(f"/api/v1/chat/conversations/{conversation['id']}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"]
    assert body["title"] == "Which contracts renew in the next 30 days?"
    listed = client.get("/api/v1/chat/conversations", headers=headers).json()["items"]
    assert conversation["id"] in [c["id"] for c in listed]

    # Conversations belong to their user.
    other = auth_headers["viewer.ops"]
    assert (
        client.get(f"/api/v1/chat/conversations/{conversation['id']}", headers=other).status_code
        == 404
    )
    assert client.post(url, json={"content": "hello"}, headers=other).status_code == 404
    assert client.post(url, json={"content": "   "}, headers=headers).status_code == 422


def test_rename_needs_if_match_and_delete_archives(
    client: TestClient, auth_headers: dict[str, dict[str, str]]
) -> None:
    headers = auth_headers["owner.it"]
    conversation = _conversation(client, headers)
    url = f"/api/v1/chat/conversations/{conversation['id']}"
    assert client.patch(url, json={"title": "Renewals"}, headers=headers).status_code == 428
    stale = client.patch(url, json={"title": "Renewals"}, headers={**headers, "If-Match": '"x.0"'})
    assert stale.status_code == 412
    renamed = client.patch(
        url, json={"title": "Renewals"}, headers={**headers, "If-Match": conversation["etag"]}
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Renewals"
    assert client.delete(url, headers=headers).status_code == 204
    assert client.get(url, headers=headers).status_code == 404


def test_chat_rate_limit_returns_429_with_retry_after(app_db: Database) -> None:
    app = create_app(make_settings(chat_rate_limit_per_min=1), db=app_db)
    provider: MockOidcProvider = app.state.mock_oidc
    headers = {"Authorization": f"Bearer {provider.mint_access_token('viewer.ops')}"}
    with TestClient(app) as client:
        conversation = _conversation(client, headers)
        url = f"/api/v1/chat/conversations/{conversation['id']}/messages"
        first = client.post(url, json={"content": "What about it?"}, headers=headers)
        assert first.status_code == 200
        limited = client.post(url, json={"content": "What about it?"}, headers=headers)
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1
    assert limited.json()["code"] == "rate_limited"


class _Billable:
    name = "billable-test"
    billable = True

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        raise AssertionError("the spend cap must stop the call first")


def test_daily_spend_cap_returns_429_before_streaming(app_db: Database) -> None:
    app = create_app(make_settings(), db=app_db)
    sink = MemoryUsageSink()
    app.state.chat_model_client = ModelClient(
        _Billable(),
        models={"fast": "m", "strong": "m"},
        usage_sink=sink,
        daily_spend_cap=Decimal(0),
    )
    provider: MockOidcProvider = app.state.mock_oidc
    headers = {"Authorization": f"Bearer {provider.mint_access_token('viewer.it')}"}
    with TestClient(app) as client:
        conversation = _conversation(client, headers)
        response = client.post(
            f"/api/v1/chat/conversations/{conversation['id']}/messages",
            json={"content": "What is the notice period?"},
            headers=headers,
        )
    assert response.status_code == 429
    assert response.json()["code"] == "ai.daily_spend_cap_reached"
    assert int(response.headers["retry-after"]) >= 1
    assert isinstance(Usage(), Usage)


# --------------------------------------------------------------------------- summaries


def _contract_id(app_db: Database, document_id: uuid.UUID) -> uuid.UUID:
    with app_db.transaction(DbContext.system()) as conn:
        contract_id = contracts.contract_for_document(conn, document_id)
    assert contract_id is not None
    return contract_id


def test_summary_is_page_cited_and_faithfulness_checked(
    client: TestClient,
    auth_headers: dict[str, dict[str, str]],
    app_db: Database,
    settings: Settings,
    department: uuid.UUID,
) -> None:
    result = upload(app_db, settings, department, "contracts/C07-quantix-analytics-licence.pdf")
    assert process_job(app_db, settings, result.job_id) == "succeeded"
    contract_id = _contract_id(app_db, result.document.id)
    admin = auth_headers["admin"]
    assert client.get(f"/api/v1/contracts/{contract_id}/summary", headers=admin).status_code == 404
    requested = client.post(f"/api/v1/contracts/{contract_id}/summaries", headers=admin)
    assert requested.status_code == 202, requested.text
    job_id = uuid.UUID(requested.json()["jobId"])
    assert process_job(app_db, settings, job_id) == "succeeded"
    summary = client.get(f"/api/v1/contracts/{contract_id}/summary", headers=admin).json()
    assert summary["source"] == "model"
    assert summary["promptVersion"] == "summarize_contract.v1"
    assert [s["key"] for s in summary["sections"]] == [
        "parties",
        "term_and_renewal",
        "money",
        "obligations",
        "risks",
        "notable_clauses",
    ]
    lines = [line for s in summary["sections"] for line in s["lines"]]
    assert all(line["page"] for line in lines if line["verified"])
    assert all(line["bbox"] for line in lines if line["verified"])
    # The paraphrased governing-law line fails the faithfulness check and is marked.
    unverified = [line for line in lines if not line["verified"]]
    assert [line["quote"] for line in unverified] == ["This Agreement is governed by German law"]
    assert summary["totalLines"] == len(lines)
    assert summary["verifiedLines"] == len(lines) - 1
    assert summary["faithfulness"] == pytest.approx((len(lines) - 1) / len(lines), abs=1e-4)
    assert summary["status"] == "ready"
    hidden = client.get(
        f"/api/v1/contracts/{contract_id}/summary", headers=auth_headers["viewer.it"]
    )
    assert hidden.status_code == 404


def test_offline_summary_is_built_from_verified_values(
    client: TestClient,
    auth_headers: dict[str, dict[str, str]],
    app_db: Database,
    settings: Settings,
    department: uuid.UUID,
) -> None:
    """No recording for this input (another file name) and no live model: the summary comes
    from the contract's verified values and clauses, every line still quoted and checked."""
    with app_db.transaction(DbContext.system()) as conn:
        uploaded = documents.upload_document(
            conn,
            store=build_object_store(settings),
            settings=settings,
            principal=None,
            department_id=department,
            filename="C08-atlas-hardware-maintenance.pdf",
            data=sample_bytes("contracts/C08-atlas-hardware-maintenance.pdf"),
        )
    assert process_job(app_db, settings, uploaded.job_id) == "succeeded"
    contract_id = _contract_id(app_db, uploaded.document.id)
    with app_db.transaction(DbContext.system()) as conn:
        conn.exec_driver_sql(
            "UPDATE documents SET filename = 'renamed-atlas.pdf' WHERE id = %s",
            (str(uploaded.document.id),),
        )
    admin = auth_headers["admin"]
    job_id = uuid.UUID(
        client.post(f"/api/v1/contracts/{contract_id}/summaries", headers=admin).json()["jobId"]
    )
    assert process_job(app_db, settings, job_id) == "succeeded"
    summary = client.get(f"/api/v1/contracts/{contract_id}/summary", headers=admin).json()
    assert summary["source"] == "offline"
    lines = [line for s in summary["sections"] for line in s["lines"]]
    assert lines
    assert all(line["verified"] for line in lines)
    assert summary["faithfulness"] == 1.0
    texts = " ".join(line["text"] for line in lines)
    assert "Atlas Data Systems Ltd" in texts
    assert "GBP 21,600.00" in texts
    assert isinstance(datetime.fromisoformat(summary["generatedAt"]), datetime)
