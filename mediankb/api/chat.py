"""Chat routes: grounded question-answering + recent chat records."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.embeddings import Embedder
from ..core.providers import LLMClient
from ..schemas import ChatRecordList, ChatRequest, ChatResponse
from ..services import chat as chat_service
from ..services import knowledge as service
from .deps import _check_workspace, get_embedder, get_llm, get_session, get_settings, resolve_kb_embedder

router = APIRouter(tags=["chat"])


@router.post("/workspace/{workspace_id}/knowledge/{knowledge_id}/chat", response_model=ChatResponse)
def chat(
    workspace_id: str,
    knowledge_id: str,
    payload: ChatRequest,
    request: Request,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: Embedder = Depends(get_embedder),
    llm: LLMClient | None = Depends(get_llm),
):
    _check_workspace(workspace_id)
    knowledge = service.get_knowledge(session, knowledge_id)
    embedder = resolve_kb_embedder(request, session, knowledge, embedder)
    return chat_service.chat(
        session,
        knowledge_id=knowledge.id,
        question=payload.query,
        mode=payload.mode,
        top_k=min(payload.top_k, settings.max_top_k),
        include_context=payload.include_context,
        settings=settings,
        embedder=embedder,
        llm=llm,
    )


@router.get("/workspace/{workspace_id}/chat/record", response_model=ChatRecordList)
def list_chat_records(
    workspace_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
):
    _check_workspace(workspace_id)
    items = chat_service.list_chat_records(session, limit=limit)
    return {"items": items, "total": len(items)}
