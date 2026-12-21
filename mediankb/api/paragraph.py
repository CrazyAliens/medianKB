"""Paragraph listing, editing and AI question-generation routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.providers import LLMClient
from ..errors import ServiceError
from ..schemas import (
    ParagraphList,
    ParagraphOut,
    ParagraphUpdate,
    QuestionGenerateIn,
    QuestionGenerateOut,
)
from ..services import knowledge as service
from ..services import model_configs as model_config_service
from ..services import questions as questions_service
from .deps import _check_workspace, get_llm, get_session, get_settings

router = APIRouter(tags=["paragraphs"])


@router.get(
    "/workspace/{workspace_id}/knowledge/{knowledge_id}/document/{document_id}/paragraph",
    response_model=ParagraphList,
)
def list_paragraphs(
    workspace_id: str,
    knowledge_id: str,
    document_id: str,
    session: Session = Depends(get_session),
):
    _check_workspace(workspace_id)
    document = service.get_document_in_knowledge(session, knowledge_id, document_id)
    items = service.list_paragraphs(session, document.id)
    return {"items": items, "total": len(items)}


@router.get(
    "/workspace/{workspace_id}/knowledge/{knowledge_id}/document/{document_id}/paragraph/{paragraph_id}",
    response_model=ParagraphOut,
)
def get_paragraph(
    workspace_id: str,
    knowledge_id: str,
    document_id: str,
    paragraph_id: str,
    session: Session = Depends(get_session),
):
    _check_workspace(workspace_id)
    document, paragraph = service.get_paragraph_in_document(
        session, knowledge_id, document_id, paragraph_id
    )
    return service.paragraph_summary(document, paragraph)


@router.patch(
    "/workspace/{workspace_id}/knowledge/{knowledge_id}/document/{document_id}/paragraph/{paragraph_id}",
    response_model=ParagraphOut,
)
def update_paragraph(
    workspace_id: str,
    knowledge_id: str,
    document_id: str,
    paragraph_id: str,
    payload: ParagraphUpdate,
    session: Session = Depends(get_session),
):
    """Edit a paragraph's Markdown title/content/questions; invalidates old vectors."""
    _check_workspace(workspace_id)
    document, paragraph = service.get_paragraph_in_document(
        session, knowledge_id, document_id, paragraph_id
    )
    paragraph, _changed = service.update_paragraph(
        session,
        document,
        paragraph,
        title=payload.title,
        content=payload.content,
        questions=payload.questions,
    )
    return service.paragraph_summary(document, paragraph)


@router.post(
    "/workspace/{workspace_id}/knowledge/{knowledge_id}/generate-questions",
    response_model=QuestionGenerateOut,
)
def generate_questions(
    workspace_id: str,
    knowledge_id: str,
    payload: QuestionGenerateIn,
    request: Request,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    default_llm: LLMClient | None = Depends(get_llm),
):
    """Generate related questions for paragraphs of the selected documents."""
    _check_workspace(workspace_id)
    knowledge = service.get_knowledge(session, knowledge_id)
    llm = default_llm
    if payload.model_config_id:
        row = model_config_service.get_config(session, payload.model_config_id)
        if row.category != "llm":
            raise ServiceError(422, "所选配置不是大语言模型", "model_config_category_mismatch")
        if not row.enabled:
            raise ServiceError(422, f"模型「{row.name}」已停用，请先启用", "model_config_disabled")
        llm = model_config_service.runtime_llm(
            settings, row, getattr(request.app.state, "credential_key_path", None)
        )
    if llm is None:
        raise ServiceError(422, "未配置可用的大语言模型，请先在「模型配置」添加并启用", "llm_not_configured")
    return questions_service.generate_questions(
        session,
        knowledge,
        document_ids=payload.document_ids,
        llm=llm,
        prompt=payload.prompt,
        only_unprocessed=payload.only_unprocessed,
    )
