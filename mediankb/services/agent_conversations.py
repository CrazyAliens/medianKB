"""Agent chat conversations: list / create / read / delete and title bookkeeping.

A conversation belongs to one agent; its messages are ``ChatRecord`` rows that
carry the conversation's id. Titles come from the first question and are
truncated; ``update_time`` tracks the latest message.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..errors import ServiceError
from ..models import AgentConversation, ChatRecord, StudioApp, utcnow

TITLE_MAX = 60


def get_conversation_row(session: Session, app: StudioApp, conversation_id: str) -> AgentConversation:
    row = session.get(AgentConversation, conversation_id)
    if row is None or row.app_id != app.id:
        raise ServiceError(404, "对话不存在", "conversation_not_found")
    return row


def _out(row: AgentConversation, message_count: int = 0) -> dict[str, Any]:
    return {
        "id": row.id,
        "app_id": row.app_id,
        "title": row.title or "",
        "message_count": message_count,
        "create_time": row.create_time,
        "update_time": row.update_time,
    }


def _counts(session: Session, app_id: str) -> dict[str, int]:
    rows = session.execute(
        select(ChatRecord.conversation_id, func.count())
        .where(ChatRecord.app_id == app_id, ChatRecord.conversation_id.is_not(None))
        .group_by(ChatRecord.conversation_id)
    ).all()
    return {str(cid): int(count) for cid, count in rows}


def list_conversations(session: Session, app: StudioApp) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(AgentConversation)
        .where(AgentConversation.app_id == app.id)
        .order_by(AgentConversation.update_time.desc(), AgentConversation.id.desc())
    ).all()
    counts = _counts(session, app.id)
    return [_out(row, counts.get(row.id, 0)) for row in rows]


def create_conversation(session: Session, app: StudioApp) -> dict[str, Any]:
    row = AgentConversation(app_id=app.id, title="")
    session.add(row)
    try:
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise ServiceError(500, "创建对话失败，请稍后重试", "database_error")
    session.refresh(row)
    return _out(row, 0)


def _message_dict(row: ChatRecord) -> dict[str, Any]:
    return {
        "id": row.id,
        "question": row.question,
        "answer": row.answer,
        "answer_status": row.answer_status,
        "citations": row.citations or [],
        "knowledge_ids": row.knowledge_ids or [],
        "app_id": row.app_id,
        "search_mode": row.search_mode,
        "llm_model": row.llm_model,
        "elapsed_ms": row.elapsed_ms,
        "create_time": row.create_time,
    }


def get_conversation(session: Session, app: StudioApp, conversation_id: str) -> dict[str, Any]:
    row = get_conversation_row(session, app, conversation_id)
    records = session.scalars(
        select(ChatRecord)
        .where(ChatRecord.conversation_id == row.id)
        .order_by(ChatRecord.create_time.asc(), ChatRecord.id.asc())
    ).all()
    return {**_out(row, len(records)), "messages": [_message_dict(r) for r in records]}


def delete_conversation(session: Session, app: StudioApp, conversation_id: str) -> None:
    row = get_conversation_row(session, app, conversation_id)
    try:
        session.execute(delete(ChatRecord).where(ChatRecord.conversation_id == row.id))
        session.delete(row)
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise ServiceError(500, "删除对话失败，请稍后重试", "database_error")


def touch_conversation(session: Session, app: StudioApp, conversation_id: str, question: str) -> None:
    """Set the title from the first question and bump the conversation's time."""
    row = get_conversation_row(session, app, conversation_id)
    if not (row.title or "").strip():
        text = " ".join(str(question or "").split())
        row.title = (text[:TITLE_MAX] + "…") if len(text) > TITLE_MAX else text
    row.update_time = utcnow()
    try:
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise ServiceError(500, "更新对话失败，请稍后重试", "database_error")
