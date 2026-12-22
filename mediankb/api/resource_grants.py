"""Resource-level permission grants: roles/users → agents/knowledge (view/manage)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from ..errors import ServiceError
from ..models import ResourceGrant
from ..schemas import (
    ResourceGrantIn,
    ResourceGrantList,
    ResourceGrantOut,
    ResourceGrantUpdate,
    ResourceOptionList,
)
from ..services import resource_grants as service
from ..services import audit as audit_service
from .deps import get_session

router = APIRouter(tags=["系统管理"])


@router.get("/resource-grants", response_model=ResourceGrantList)
def list_resource_grants(session: Session = Depends(get_session)):
    items = service.list_grants(session)
    return {"items": items, "total": len(items)}


@router.get("/resource-grants/options", response_model=ResourceOptionList)
def resource_grant_options(
    resource_type: str = Query(..., pattern="^(agent|knowledge)$"),
    session: Session = Depends(get_session),
):
    items = service.resource_options(session, resource_type)
    return {"items": items, "total": len(items)}


@router.post("/resource-grants", response_model=ResourceGrantOut, status_code=status.HTTP_201_CREATED)
def create_resource_grant(payload: ResourceGrantIn, request: Request, session: Session = Depends(get_session)):
    result = service.create_grant(
        session,
        subject_type=payload.subject_type,
        subject_id=payload.subject_id,
        resource_type=payload.resource_type,
        resource_id=payload.resource_id,
        level=payload.level,
        actions=payload.actions,
    )
    audit_service.record_request(
        session,
        request,
        action="grant_create",
        target_type="resource_grant",
        target_id=result["id"],
        summary=f"{result['subject_name']} → {result['resource_name']}（{len(result['actions'])} 项动作）",
    )
    return result


@router.patch("/resource-grants/{grant_id}", response_model=ResourceGrantOut)
def update_resource_grant(
    grant_id: str,
    payload: ResourceGrantUpdate,
    request: Request,
    session: Session = Depends(get_session),
):
    row = session.get(ResourceGrant, grant_id)
    if row is None:
        raise ServiceError(404, "授权记录不存在", "grant_not_found")
    result = service.update_grant(session, row, level=payload.level, actions=payload.actions)
    audit_service.record_request(
        session,
        request,
        action="grant_update",
        target_type="resource_grant",
        target_id=result["id"],
        summary=f"{result['subject_name']} → {result['resource_name']}（{len(result['actions'])} 项动作）",
    )
    return result


@router.delete("/resource-grants/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resource_grant(grant_id: str, request: Request, session: Session = Depends(get_session)):
    row = session.get(ResourceGrant, grant_id)
    if row is None:
        raise ServiceError(404, "授权记录不存在", "grant_not_found")
    snapshot = service.grant_out(session, row)
    service.delete_grant(session, row)
    audit_service.record_request(
        session,
        request,
        action="grant_delete",
        target_type="resource_grant",
        target_id=grant_id,
        summary=f"{snapshot['subject_name']} → {snapshot['resource_name']}（{len(snapshot['actions'])} 项动作）",
    )
    return None
