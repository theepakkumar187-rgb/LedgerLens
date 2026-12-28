"""The signed-in user's profile, roles, departments and effective permissions."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import Field

from ledgerlens.core.auth.principal import Principal
from ledgerlens.core.authz import (
    permissions_for_roles,
    principal_for_permission,
    require_permission,
)
from ledgerlens.core.web import ApiModel

router = APIRouter(prefix="/api/v1", tags=["identity"])


class DepartmentOut(ApiModel):
    id: uuid.UUID
    code: str
    name: str


class MeResponse(ApiModel):
    id: uuid.UUID
    subject: str
    email: str
    display_name: str
    roles: list[str]
    departments: list[DepartmentOut]
    all_departments: bool
    permissions: list[str]
    departments_by_permission: dict[str, list[uuid.UUID]] = Field(
        description="For each permission, the departments where the caller may use it. Roles are"
        " granted per department, so Owner in IT and Viewer in OPS may edit only in IT."
    )
    ai_provider: Literal["anthropic", "recorded", "fake"] = Field(
        description="The AI provider the server uses. With recorded or fake, only documents that"
        " have recorded model responses (the bundled samples) can be extracted."
    )


@router.get("/me", summary="Current user")
def get_me(
    request: Request, principal: Annotated[Principal, require_permission("me:read")]
) -> MeResponse:
    permissions = permissions_for_roles(principal.roles)
    return MeResponse(
        id=principal.user_id,
        subject=principal.subject,
        email=principal.email,
        display_name=principal.display_name,
        roles=sorted(principal.roles),
        departments=[
            DepartmentOut(id=d.id, code=d.code, name=d.name) for d in principal.departments
        ],
        all_departments=principal.all_departments,
        permissions=permissions,
        departments_by_permission={
            name: list(principal_for_permission(principal, name).department_ids)
            for name in permissions
        },
        ai_provider=request.app.state.settings.effective_model_provider,
    )
