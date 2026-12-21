"""Studio / 智能体 routes: CRUD, folders, publish state, simple-agent chat and logs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..errors import ServiceError
from ..models import AgentFolder, Knowledge, ModelConfig, StudioApp, utcnow
from ..schemas import (
    AgentChatIn,
    AgentFolderIn,
    AgentFolderList,
    AgentFolderOut,
    AppIn,
    AppList,
    AppOut,
    AppUpdate,
    ChatRecordList,
    ChatResponse,
)
from ..services import agents as agent_service
from ..services import model_configs as model_config_service
from .deps import get_embedder, get_llm, get_session, get_settings, resolve_kb_embedder
from ..config import Settings
from ..core.embeddings import Embedder
from ..core.providers import LLMClient

router = APIRouter(tags=["studio"])

APP_TYPES = {"chat", "simple", "agent", "workflow", "chatflow", "text_generator"}


def _settings_view(row: StudioApp) -> dict:
    """Merged settings; legacy rows with only knowledge_id still look linked."""
    settings = agent_service.merge_agent_settings(row.settings)
    if not settings["knowledge_ids"] and row.knowledge_id:
        settings["knowledge_ids"] = [row.knowledge_id]
    return settings


def _out(
    session: Session,
    row: StudioApp,
    knowledge_names: dict[str, str] | None = None,
    folder_names: dict[str, str] | None = None,
) -> AppOut:
    knowledge_name = None
    if row.knowledge_id:
        if knowledge_names is not None:
            knowledge_name = knowledge_names.get(row.knowledge_id)
        else:
            knowledge_name = session.scalar(select(Knowledge.name).where(Knowledge.id == row.knowledge_id))
    folder_name = None
    if row.folder_id:
        if folder_names is not None:
            folder_name = folder_names.get(row.folder_id)
        else:
            folder = session.get(AgentFolder, row.folder_id)
            folder_name = folder.name if folder is not None else None
    return AppOut(
        id=row.id,
        name=row.name,
        description=row.description,
        icon=row.icon,
        app_type=row.app_type,
        knowledge_id=row.knowledge_id,
        knowledge_name=knowledge_name,
        mode=row.mode,
        top_k=row.top_k,
        prompt=row.prompt,
        enabled=row.enabled,
        folder_id=row.folder_id,
        folder_name=folder_name,
        settings=_settings_view(row),
        published=bool(row.published),
        publish_time=row.publish_time,
        create_time=row.create_time,
        update_time=row.update_time,
    )


def _get(session: Session, app_id: str) -> StudioApp:
    row = session.get(StudioApp, app_id)
    if row is None:
        raise ServiceError(404, f"应用不存在：{app_id}", "app_not_found")
    return row


def _validate(session: Session, payload: AppIn | AppUpdate) -> None:
    app_type = getattr(payload, "app_type", None)
    if app_type is not None and app_type not in APP_TYPES:
        raise ServiceError(422, f"不支持的应用类型：{app_type}", "app_type_invalid")
    knowledge_id = getattr(payload, "knowledge_id", None)
    if knowledge_id and session.get(Knowledge, knowledge_id) is None:
        raise ServiceError(404, f"知识库不存在：{knowledge_id}", "knowledge_not_found")


def _require_folder(session: Session, folder_id: str | None) -> str | None:
    if not folder_id:
        return None
    if session.get(AgentFolder, folder_id) is None:
        raise ServiceError(404, f"文件夹不存在：{folder_id}", "agent_folder_not_found")
    return folder_id


def _commit(session: Session) -> None:
    try:
        session.commit()
    except Exception as exc:  # pragma: no cover - defensive
        session.rollback()
        raise ServiceError(500, "智能体配置保存失败，请稍后重试", "database_error") from exc


@router.get("/apps", response_model=AppList)
def list_apps(session: Session = Depends(get_session)):
    rows = list(session.scalars(select(StudioApp).order_by(StudioApp.update_time.desc())).all())
    knowledge_names = dict(session.execute(select(Knowledge.id, Knowledge.name)).all())
    folder_names = dict(session.execute(select(AgentFolder.id, AgentFolder.name)).all())
    items = [_out(session, row, knowledge_names, folder_names) for row in rows]
    return {"items": items, "total": len(rows)}


@router.post("/apps", response_model=AppOut, status_code=status.HTTP_201_CREATED)
def create_app(payload: AppIn, session: Session = Depends(get_session)):
    _validate(session, payload)
    data = payload.model_dump()
    raw_settings = dict(data.pop("settings") or {})
    if not raw_settings.get("knowledge_ids") and data.get("knowledge_id"):
        raw_settings["knowledge_ids"] = [data["knowledge_id"]]
    norm = agent_service.normalize_agent_settings(session, raw_settings)
    data["settings"] = norm
    data["knowledge_id"] = norm["knowledge_ids"][0] if norm["knowledge_ids"] else None
    data["folder_id"] = _require_folder(session, data.get("folder_id"))
    data["published"] = bool(data.get("published", False))
    if data["published"]:
        data["publish_time"] = utcnow()
    row = StudioApp(**data)
    session.add(row)
    _commit(session)
    return _out(session, row)


@router.get("/apps/{app_id}", response_model=AppOut)
def get_app(app_id: str, session: Session = Depends(get_session)):
    return _out(session, _get(session, app_id))


@router.patch("/apps/{app_id}", response_model=AppOut)
def update_app(app_id: str, payload: AppUpdate, session: Session = Depends(get_session)):
    row = _get(session, app_id)
    _validate(session, payload)
    data = payload.model_dump(exclude_unset=True)
    if "settings" in data or "knowledge_id" in data:
        incoming = data.pop("settings", None)
        if incoming is not None and not isinstance(incoming, dict):
            raise ServiceError(422, "settings 必须是对象", "invalid_agent_settings")
        merged = _settings_view(row)
        if incoming is not None:
            merged.update(incoming)
            if "knowledge_id" in data and "knowledge_ids" not in incoming:
                merged["knowledge_ids"] = [data["knowledge_id"]] if data["knowledge_id"] else []
        elif "knowledge_id" in data:
            merged["knowledge_ids"] = [data["knowledge_id"]] if data["knowledge_id"] else []
        norm = agent_service.normalize_agent_settings(session, merged, app_id=row.id)
        data["settings"] = norm
        data["knowledge_id"] = norm["knowledge_ids"][0] if norm["knowledge_ids"] else None
    if "folder_id" in data:
        data["folder_id"] = _require_folder(session, data["folder_id"])
    if "published" in data:
        if data["published"] and not row.published:
            data["publish_time"] = utcnow()
        elif not data["published"]:
            data["publish_time"] = None
    for key, value in data.items():
        setattr(row, key, value)
    _commit(session)
    return _out(session, row)


@router.delete("/apps/{app_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_app(app_id: str, session: Session = Depends(get_session)):
    row = _get(session, app_id)
    agent_service.detach_agent_references(session, agent_id=row.id)
    session.delete(row)
    _commit(session)


# ------------------------------------------------------------------- agent folders
@router.get("/app-folders", response_model=AgentFolderList)
def list_agent_folders(session: Session = Depends(get_session)):
    counts = dict(
        session.execute(
            select(StudioApp.folder_id, func.count())
            .where(StudioApp.folder_id.is_not(None))
            .group_by(StudioApp.folder_id)
        ).all()
    )
    rows = session.scalars(select(AgentFolder).order_by(AgentFolder.create_time, AgentFolder.id)).all()
    items = [
        {
            "id": row.id,
            "name": row.name,
            "agent_count": int(counts.get(row.id, 0)),
            "create_time": row.create_time,
            "update_time": row.update_time,
        }
        for row in rows
    ]
    return {"items": items, "total": len(items)}


@router.post("/app-folders", response_model=AgentFolderOut, status_code=status.HTTP_201_CREATED)
def create_agent_folder(payload: AgentFolderIn, session: Session = Depends(get_session)):
    name = payload.name.strip()
    clash = session.scalar(select(AgentFolder.id).where(func.lower(AgentFolder.name) == name.lower()))
    if clash is not None:
        raise ServiceError(409, f"文件夹名称已存在：{name}", "agent_folder_name_conflict")
    row = AgentFolder(name=name)
    session.add(row)
    _commit(session)
    return {
        "id": row.id,
        "name": row.name,
        "agent_count": 0,
        "create_time": row.create_time,
        "update_time": row.update_time,
    }


@router.delete("/app-folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_agent_folder(folder_id: str, session: Session = Depends(get_session)):
    folder = session.get(AgentFolder, folder_id)
    if folder is None:
        raise ServiceError(404, f"文件夹不存在：{folder_id}", "agent_folder_not_found")
    session.execute(update(StudioApp).where(StudioApp.folder_id == folder.id).values(folder_id=None))
    session.delete(folder)
    _commit(session)


# ----------------------------------------------------------------------- agent chat
@router.post("/apps/{app_id}/chat", response_model=ChatResponse)
def agent_chat(
    app_id: str,
    payload: AgentChatIn,
    request: Request,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    default_embedder: Embedder = Depends(get_embedder),
    default_llm: LLMClient | None = Depends(get_llm),
):
    """Debug / chat with the simple agent using its saved settings."""
    row = _get(session, app_id)
    cfg = agent_service.merge_agent_settings(row.settings)
    llm = default_llm
    if cfg.get("model_config_id"):
        model = session.get(ModelConfig, cfg["model_config_id"])
        if model is None or model.category != "llm" or not model.enabled:
            raise ServiceError(422, "智能体选择的 AI 模型不可用，请到设置页重新选择", "agent_model_invalid")
        llm = model_config_service.runtime_llm(
            settings, model, getattr(request.app.state, "credential_key_path", None)
        )
    def embedder_for_kb(kid: str) -> Embedder:
        knowledge = session.get(Knowledge, kid)
        return resolve_kb_embedder(request, session, knowledge, default_embedder)

    return agent_service.agent_chat(
        session,
        app=row,
        question=payload.query,
        settings=settings,
        embedder=default_embedder,
        embedder_resolver=embedder_for_kb,
        llm=llm,
        include_context=payload.include_context,
    )


@router.get("/apps/{app_id}/chat/records", response_model=ChatRecordList)
def agent_chat_records(
    app_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
):
    _get(session, app_id)
    items = agent_service.list_agent_records(session, app_id, limit=limit)
    return {"items": items, "total": len(items)}
