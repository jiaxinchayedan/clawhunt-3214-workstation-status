"""工位接口。

POST /api/space/units/{unit_id}/workstations/generate  按单元工位数批量生成工位（幂等）
PATCH /api/space/workstations/{workstation_id}        修改工位状态（维修 / 停用 / 恢复）
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from space.api.deps import get_current_user_id, get_org_id, get_site_id
from space.db import get_session
from space.services.audit import AuditClient, get_audit_client
from space.services.unit_capacity import UnitCapacityProvider, get_unit_capacity_provider
from space.services.workstation_generate import InvalidWorkstationCount, generate_workstations
from space.services.workstation_status import MANUAL_TARGET_STATUSES, change_workstation_status

router = APIRouter(prefix="/api/space", tags=["space-workstation"])


class GenerateResponse(BaseModel):
    unit_id: str
    requested: int
    created: int
    skipped: int


class StatusChangeRequest(BaseModel):
    status: str = Field(..., description="目标状态：maintenance / disabled / available")
    reason: str | None = Field(default=None, max_length=500)


class WorkstationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: str
    site_id: str
    unit_id: str
    code: str
    status: str


@router.post("/units/{unit_id}/workstations/generate", response_model=GenerateResponse)
def generate_unit_workstations(
    unit_id: str,
    session: Session = Depends(get_session),
    capacity: UnitCapacityProvider = Depends(get_unit_capacity_provider),
    user_id: str = Depends(get_current_user_id),
    org_id: str = Depends(get_org_id),
    site_id: str = Depends(get_site_id),
) -> GenerateResponse:
    try:
        result = generate_workstations(
            session,
            unit_id=unit_id,
            org_id=org_id,
            site_id=site_id,
            created_by=user_id,
            capacity=capacity,
        )
    except LookupError:
        raise HTTPException(status_code=404, detail={"code": "UNIT_NOT_FOUND"})
    except InvalidWorkstationCount:
        raise HTTPException(status_code=400, detail={"code": "INVALID_WORKSTATION_COUNT"})
    return GenerateResponse(
        unit_id=result.unit_id,
        requested=result.requested,
        created=result.created,
        skipped=result.skipped,
    )


@router.patch("/workstations/{workstation_id}", response_model=WorkstationOut)
def patch_workstation_status(
    workstation_id: uuid.UUID,
    body: StatusChangeRequest,
    session: Session = Depends(get_session),
    audit: AuditClient = Depends(get_audit_client),
    user_id: str = Depends(get_current_user_id),
    org_id: str = Depends(get_org_id),
    site_id: str = Depends(get_site_id),
) -> WorkstationOut:
    workstation = change_workstation_status(
        session,
        workstation_id=workstation_id,
        to_status=body.status,
        reason=body.reason,
        org_id=org_id,
        site_id=site_id,
        actor_id=user_id,
        audit=audit,
    )
    return WorkstationOut.model_validate(workstation)


__all__ = ["router", "MANUAL_TARGET_STATUSES"]
