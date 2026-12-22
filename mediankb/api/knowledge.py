"""Knowledge-base CRUD routes under ``/api/workspace/{ws}/knowledge``."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from ..core.embeddings import Embedder
from ..errors import ServiceError
from ..schemas import (
    KbWorkflowIn,
    KbWorkflowOut,
    KnowledgeCreate,
    KnowledgeList,
    KnowledgeOut,
    KnowledgeUpdate,
    ReembedIn,
    VectorizeIn,
)
from ..services import knowledge as service
from ..services import auth as auth_service
from ..services import model_configs as model_config_service
from ..services import resource_grants as resource_grant_service
from .deps import _check_workspace, acl_filter_ids, get_embedder, get_session, get_settings, resolve_kb_embedder

router = APIRouter(tags=["knowledge"])


@router.get("/workspace/{workspace_id}/knowledge", response_model=KnowledgeList)
def list_knowledge(workspace_id: str, request: Request, session: Session = Depends(get_session)):
    _check_workspace(workspace_id)
    items = service.list_knowledge(session)
    allowed = acl_filter_ids(request, session, "knowledge")
    if allowed is not None:
        items = [item for item in items if item.get("id") in allowed]
    return {"items": items, "total": len(items)}


@router.post(
    "/workspace/{workspace_id}/knowledge",
    response_model=KnowledgeOut,
    status_code=status.HTTP_201_CREATED,
)
def create_knowledge(
    workspace_id: str,
    payload: KnowledgeCreate,
    request: Request,
    session: Session = Depends(get_session),
    embedder: Embedder = Depends(get_embedder),
):
    _check_workspace(workspace_id)
    knowledge = service.create_knowledge(
        session,
        name=payload.name,
        desc=payload.desc,
        embedder_name=embedder.name,
        file_count_limit=payload.file_count_limit,
        max_files_per_upload=payload.max_files_per_upload,
        max_file_size_mb=payload.max_file_size_mb,
    )
    user_info = getattr(request.state, "user", None)
    settings = getattr(request.app.state, "settings", None)
    if (
        settings is not None
        and getattr(settings, "auth_enabled", False)
        and user_info
        and not auth_service.is_full_admin(getattr(request.state, "permissions", []) or [])
    ):
        # A restricted creator gets manage access to the KB they just created.
        resource_grant_service.create_grant(
            session,
            subject_type="user",
            subject_id=user_info["id"],
            resource_type="knowledge",
            resource_id=knowledge.id,
            level="manage",
        )
    return service.knowledge_summary(session, knowledge)


def _get(session: Session, knowledge_id: str):
    return service.get_knowledge(session, knowledge_id)


@router.get("/workspace/{workspace_id}/knowledge/{knowledge_id}", response_model=KnowledgeOut)
def get_knowledge(workspace_id: str, knowledge_id: str, session: Session = Depends(get_session)):
    _check_workspace(workspace_id)
    knowledge = _get(session, knowledge_id)
    return service.knowledge_summary(session, knowledge)


@router.put("/workspace/{workspace_id}/knowledge/{knowledge_id}", response_model=KnowledgeOut)
def update_knowledge(
    workspace_id: str,
    knowledge_id: str,
    payload: KnowledgeUpdate,
    session: Session = Depends(get_session),
):
    _check_workspace(workspace_id)
    knowledge = _get(session, knowledge_id)
    knowledge = service.update_knowledge(
        session,
        knowledge,
        name=payload.name,
        desc=payload.desc,
        max_files_per_upload=payload.max_files_per_upload,
        max_file_size_mb=payload.max_file_size_mb,
    )
    return service.knowledge_summary(session, knowledge)


@router.delete("/workspace/{workspace_id}/knowledge/{knowledge_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_knowledge(workspace_id: str, knowledge_id: str, session: Session = Depends(get_session)):
    _check_workspace(workspace_id)
    resource_grant_service.delete_resource_grants(session, resource_type="knowledge", resource_id=knowledge_id)
    service.delete_knowledge(session, knowledge_id)


@router.post("/workspace/{workspace_id}/knowledge/{knowledge_id}/reembed")
def reembed_knowledge(
    workspace_id: str,
    knowledge_id: str,
    payload: ReembedIn,
    request: Request,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    default_embedder: Embedder = Depends(get_embedder),
):
    """Switch the KB to another embedding model and re-vectorize all paragraphs.

    ``embedding_config_id`` must point at an enabled embedding model config;
    ``null`` uses the service-wide embedding model.
    """
    _check_workspace(workspace_id)
    knowledge = service.get_knowledge(session, knowledge_id)
    config_id = (payload.embedding_config_id or "").strip() or None
    if config_id:
        row = model_config_service.get_config(session, config_id)
        if row.category != "embedding":
            raise ServiceError(422, "所选配置不是向量模型", "model_config_category_mismatch")
        if not row.enabled:
            raise ServiceError(422, f"模型「{row.name}」已停用，请先在「模型配置」中启用", "model_config_disabled")
        embedder = model_config_service.runtime_embedder(
            settings, row, getattr(request.app.state, "credential_key_path", None)
        )
    else:
        embedder = default_embedder
    result = service.reembed_knowledge(session, knowledge, embedder=embedder, embedding_config_id=config_id)
    return {**result, "knowledge": service.knowledge_summary(session, knowledge)}


@router.post("/workspace/{workspace_id}/knowledge/{knowledge_id}/documents/vectorize")
def vectorize_documents(
    workspace_id: str,
    knowledge_id: str,
    payload: VectorizeIn,
    request: Request,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    default_embedder: Embedder = Depends(get_embedder),
):
    """向量化 uploaded documents on demand.

    Empty ``document_ids`` selects every document of this KB that still lacks
    complete embeddings. Already-vectorized selected documents are replaced.
    """
    _check_workspace(workspace_id)
    knowledge = service.get_knowledge(session, knowledge_id)
    embedder = resolve_kb_embedder(request, session, knowledge, default_embedder)
    return service.vectorize_documents(
        session, knowledge, document_ids=payload.document_ids, embedder=embedder
    )


@router.get("/workspace/{workspace_id}/knowledge/{knowledge_id}/workflow", response_model=KbWorkflowOut)
def get_kb_workflow(workspace_id: str, knowledge_id: str, session: Session = Depends(get_session)):
    _check_workspace(workspace_id)
    knowledge = service.get_knowledge(session, knowledge_id)
    return service.get_workflow(session, knowledge)


@router.put("/workspace/{workspace_id}/knowledge/{knowledge_id}/workflow", response_model=KbWorkflowOut)
def save_kb_workflow(
    workspace_id: str,
    knowledge_id: str,
    payload: KbWorkflowIn,
    session: Session = Depends(get_session),
):
    _check_workspace(workspace_id)
    knowledge = service.get_knowledge(session, knowledge_id)
    return service.save_workflow(
        session,
        knowledge,
        {"nodes": payload.nodes, "edges": payload.edges, "viewport": payload.viewport},
    )


@router.post("/workspace/{workspace_id}/knowledge/{knowledge_id}/convert-workflow", response_model=KbWorkflowOut)
def convert_kb_workflow(workspace_id: str, knowledge_id: str, session: Session = Depends(get_session)):
    """One-way conversion to a workflow knowledge base (MaxKB semantics)."""
    _check_workspace(workspace_id)
    knowledge = service.get_knowledge(session, knowledge_id)
    return service.convert_to_workflow(session, knowledge)
