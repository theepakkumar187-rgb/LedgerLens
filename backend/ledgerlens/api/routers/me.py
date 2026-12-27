"""The signed-in user's profile, roles, departments and effective permissions."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter

from ledgerlens.core.auth.principal import Principal
from ledgerlens.core.authz import permissions_for_roles, require_permission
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


@router.get("/me", summary="Current user")
def get_me(principal: Annotated[Principal, require_permission("me:read")]) -> MeResponse:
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
        permissions=permissions_for_roles(principal.roles),
    )
