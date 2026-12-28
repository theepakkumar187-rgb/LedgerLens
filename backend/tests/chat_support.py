"""Helpers for search, chat and long-document tests: departments, users and principals with
exact department access, sample uploads processed by the real worker, and a provider that
captures every model input."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from ledgerlens.ai.types import ProviderRequest, ProviderResponse, Usage
from ledgerlens.core.auth.principal import Department, Principal
from ledgerlens.core.config import Settings
from ledgerlens.core.db import Database, DbContext
from ledgerlens.core.ids import new_id
from ledgerlens.core.storage import build_object_store
from ledgerlens.modules.documents import service as documents
from tests.conftest import process_job, sample_bytes


def create_department(engine: Engine, name: str) -> Department:
    department_id = new_id()
    code = f"T{department_id.hex[-8:]}"
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO departments (id, code, name) VALUES (:id, :code, :name)"),
            {"id": department_id, "code": code, "name": name},
        )
    return Department(department_id, code, name)


def archive_departments(engine: Engine, departments: Iterable[Department]) -> None:
    with engine.begin() as conn:
        for department in departments:
            conn.execute(
                text("UPDATE departments SET archived_at = now() WHERE id = :id"),
                {"id": department.id},
            )


def ensure_user(engine: Engine, subject: str, name: str) -> uuid.UUID:
    with engine.begin() as conn:
        user_id = conn.execute(
            text(
                "INSERT INTO users (id, external_subject, email, display_name)"
                " VALUES (:id, :sub, :email, :name) ON CONFLICT (external_subject)"
                " DO UPDATE SET display_name = EXCLUDED.display_name RETURNING id"
            ),
            {"id": new_id(), "sub": subject, "email": f"{subject}@example.test", "name": name},
        ).scalar_one()
    return uuid.UUID(str(user_id))


def make_principal(
    user_id: uuid.UUID, subject: str, role: str, departments: Iterable[Department]
) -> Principal:
    return Principal(
        user_id=user_id,
        subject=subject,
        email=f"{subject}@example.test",
        display_name=subject,
        roles=frozenset({role}),
        departments=tuple(departments),
        all_departments=False,
    )


def upload(
    app_db: Database, settings: Settings, department_id: uuid.UUID, relative: str
) -> documents.UploadResult:
    with app_db.transaction(DbContext.system()) as conn:
        return documents.upload_document(
            conn,
            store=build_object_store(settings),
            settings=settings,
            principal=None,
            department_id=department_id,
            filename=Path(relative).name,
            data=sample_bytes(relative),
            source="seed",
        )


def upload_and_process(
    app_db: Database, settings: Settings, department_id: uuid.UUID, files: Iterable[str]
) -> list[uuid.UUID]:
    """Upload sample files and run their pipelines (and those of split-out agreements)."""
    ids = []
    for relative in files:
        result = upload(app_db, settings, department_id, relative)
        assert process_job(app_db, settings, result.job_id) == "succeeded", relative
        ids.append(result.document.id)
        with app_db.transaction(DbContext.system()) as conn:
            children = documents.children_of(conn, result.document.id)
        for child in children:
            assert child.job_id is not None
            assert process_job(app_db, settings, child.job_id) == "succeeded"
            ids.append(child.id)
    return ids


Responder = Callable[[ProviderRequest], dict[str, Any]]


@dataclass
class CapturingProvider:
    """Answers every prompt through `responder` and keeps each request (the full model
    input), so tests can check what the model would have seen."""

    responder: Responder
    name: str = "capture"
    billable: bool = False
    requests: list[ProviderRequest] = field(default_factory=list)

    def complete(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        return ProviderResponse(
            data=self.responder(request), usage=Usage(10, 10), model_id=request.model_id
        )

    def inputs(self, prompt_name: str) -> list[str]:
        return [r.user for r in self.requests if r.prompt_name == prompt_name]


def plan_retrieval(request: ProviderRequest) -> dict[str, Any]:
    question = request.user.split("\n", 1)[0].removeprefix("New question: ")
    return {
        "standalone_question": question,
        "route": "retrieval",
        "tool_name": None,
        "vendor": None,
        "days": None,
        "fiscal_year": None,
        "department_code": None,
        "clarifying_question": None,
    }


def not_found_answer(_request: ProviderRequest) -> dict[str, Any]:
    return {
        "answer_type": "not_found",
        "answer": "The documents you can see do not answer this question.",
        "citations": [],
        "clarifying_question": None,
    }
