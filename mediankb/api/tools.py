"""Tool registry routes: tool types, CRUD, JSON import and Skills ZIP import."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from ..core.tools import TOOL_TYPES
from ..models import ToolFolder
from ..schemas import (
    ToolFolderIn,
    ToolFolderList,
    ToolFolderOut,
    ToolImportIn,
    ToolIn,
    ToolList,
    ToolOut,
    ToolTypeList,
    ToolUpdate,
)
from ..services import tools as service
from .deps import get_session

router = APIRouter(tags=["tools"])


def _key_path(request: Request):
    return getattr(request.app.state, "credential_key_path", None)


def _out(session: Session, row):
    folder_name = None
    if row.folder_id:
        folder = session.get(ToolFolder, row.folder_id)
        folder_name = folder.name if folder is not None else None
    return service.to_dict(row, folder_name)


@router.get("/tool-types", response_model=ToolTypeList)
def list_tool_types():
    items = [
        {"key": key, "label": meta["label"], "description": meta["description"], "hint": meta["hint"]}
        for key, meta in TOOL_TYPES.items()
    ]
    return {"items": items, "total": len(items)}


@router.get("/tools", response_model=ToolList)
def list_tools(
    tool_type: str | None = Query(default=None, alias="type"),
    folder_id: str | None = Query(default=None),
    root: bool = Query(default=False),
    session: Session = Depends(get_session),
):
    rows = service.list_tools(session, tool_type, folder_id=folder_id, root=root)
    return {"items": [_out(session, row) for row in rows], "total": len(rows)}


@router.post("/tools", response_model=ToolOut, status_code=status.HTTP_201_CREATED)
def create_tool(payload: ToolIn, request: Request, session: Session = Depends(get_session)):
    row = service.create_tool(session, payload, key_path=_key_path(request))
    return _out(session, row)


@router.post("/tools/import", response_model=ToolOut, status_code=status.HTTP_201_CREATED)
def import_tool(payload: ToolImportIn, request: Request, session: Session = Depends(get_session)):
    row = service.import_tool(session, payload, key_path=_key_path(request))
    return _out(session, row)


@router.post("/tools/import-skills-zip", response_model=ToolOut, status_code=status.HTTP_201_CREATED)
def import_skills_zip(
    request: Request,
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
    description: str | None = Form(default=None),
    folder_id: str | None = Form(default=None),
    session: Session = Depends(get_session),
):
    """Create a Skills entry from a ``.zip`` whose ``SKILL.md`` holds the prompt."""
    try:
        raw = file.file.read(service.MAX_SKILL_ZIP_BYTES + 1)
    finally:
        file.file.close()
    row = service.import_skills_zip(
        session,
        filename=file.filename,
        raw=raw,
        name=name,
        description=description,
        folder_id=folder_id or None,
        key_path=_key_path(request),
    )
    return _out(session, row)


@router.get("/tools/{tool_id}", response_model=ToolOut)
def get_tool(tool_id: str, session: Session = Depends(get_session)):
    return _out(session, service.get_tool(session, tool_id))


@router.patch("/tools/{tool_id}", response_model=ToolOut)
def update_tool(
    tool_id: str,
    payload: ToolUpdate,
    request: Request,
    session: Session = Depends(get_session),
):
    row = service.update_tool(session, service.get_tool(session, tool_id), payload, key_path=_key_path(request))
    return _out(session, row)


@router.delete("/tools/{tool_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tool(tool_id: str, session: Session = Depends(get_session)):
    service.delete_tool(session, service.get_tool(session, tool_id))


@router.get("/tool-folders", response_model=ToolFolderList)
def list_tool_folders(session: Session = Depends(get_session)):
    items = service.list_folders(session)
    return {"items": items, "total": len(items)}


@router.post("/tool-folders", response_model=ToolFolderOut, status_code=status.HTTP_201_CREATED)
def create_tool_folder(payload: ToolFolderIn, session: Session = Depends(get_session)):
    row = service.create_folder(session, payload)
    return {
        "id": row.id,
        "name": row.name,
        "tool_count": 0,
        "create_time": row.create_time,
        "update_time": row.update_time,
    }


@router.delete("/tool-folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tool_folder(folder_id: str, session: Session = Depends(get_session)):
    service.delete_folder(session, folder_id)
