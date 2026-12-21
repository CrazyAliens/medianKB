"""Grounded chat over one knowledge base, with a pluggable LLM provider.

Flow: retrieve -> build a numbered evidence prompt -> (optional) call the LLM
-> derive citations from the evidence actually shown -> persist a ChatRecord.
Without an LLM the endpoint still returns retrieval hits, citations and the
prompt, marked ``answer_status="no_llm"``; it never fabricates an answer.
"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.context import NO_EVIDENCE_ANSWER, build_evidence, build_prompt
from ..core.embeddings import Embedder
from ..core.models import SearchHit
from ..core.providers import LLMClient, LLMError, create_llm
from ..errors import ServiceError
from ..models import ChatRecord, utcnow
from ..schemas import normalize_mode
from .locking import WRITE_LOCK
from .retrieval import hit_to_dict, search

MAX_EXCERPT_CHARS = 160
SYSTEM_PROMPT = "你是严谨的知识库问答助手，只依据给定资料作答并标注引用编号。"


def _citations(hits: list[SearchHit], evidence: list[tuple[int, str]]) -> list[dict[str, Any]]:
    citations: list[dict[str, Any]] = []
    for number, (index, _block) in enumerate(evidence, 1):
        hit = hits[index]
        excerpt = hit.content.strip().replace("\n", " ")
        if len(excerpt) > MAX_EXCERPT_CHARS:
            excerpt = excerpt[: MAX_EXCERPT_CHARS - 1].rstrip() + "…"
        citations.append(
            {
                "index": number,
                "paragraph_id": hit.chunk_id,
                "document_id": hit.doc_id,
                "document_name": hit.doc_title,
                "heading": hit.heading,
                "excerpt": excerpt,
                "score": round(hit.score, 6),
            }
        )
    return citations


def _call_llm(prompt: str, settings: Settings, llm: LLMClient | None = None) -> str:
    """Call the configured provider once, mapping any failure to llm_error."""
    if llm is None:
        spec = settings.resolved_llm
        if spec is None:
            raise ServiceError(502, "LLM 未配置", "llm_error")
        llm = create_llm(
            spec["provider"],
            model=spec["model"],
            base_url=spec["base_url"],
            api_key_env=spec["api_key_env"],
            timeout=spec["timeout"],
        )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    try:
        return llm.chat(messages)
    except LLMError as exc:
        raise ServiceError(502, str(exc), "llm_error") from exc
    except Exception as exc:  # provider adapters only raise LLMError, stay defensive
        raise ServiceError(502, f"无法连接 LLM 服务：{exc}", "llm_error") from exc


def chat(
    session: Session,
    *,
    knowledge_id: str,
    question: str,
    mode: str,
    top_k: int,
    include_context: bool,
    settings: Settings,
    embedder: Embedder,
    llm: LLMClient | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    normalized_mode = normalize_mode(mode)
    hits, _counts = search(
        session,
        knowledge_id=knowledge_id,
        query=question,
        mode=normalized_mode,
        top_k=top_k,
        settings=settings,
        embedder=embedder,
    )

    evidence = build_evidence(
        hits, max_chars=settings.context_max_chars, max_chunks=settings.context_max_chunks
    )
    citations = _citations(hits, evidence)
    prompt = build_prompt(
        question, hits, max_chars=settings.context_max_chars, max_chunks=settings.context_max_chunks
    )
    answer: str | None = None
    answer_status: str
    llm_model: str | None = None
    error: str | None = None

    if not hits:
        answer = NO_EVIDENCE_ANSWER
        answer_status = "no_evidence"
    elif llm is None and not settings.llm_configured:
        answer_status = "no_llm"
    else:
        llm_model = getattr(llm, "model", None) or (settings.resolved_llm or {}).get("model")
        try:
            answer = _call_llm(prompt, settings, llm)
            answer_status = "answered"
        except ServiceError as exc:
            error = exc.message
            answer_status = "llm_error"

    elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
    record = ChatRecord(
        question=question,
        answer=answer,
        answer_status=answer_status,
        citations=citations,
        knowledge_ids=[knowledge_id],
        search_mode=normalized_mode,
        llm_model=llm_model,
        elapsed_ms=elapsed_ms,
        create_time=utcnow(),
    )
    with WRITE_LOCK:
        try:
            session.add(record)
            session.commit()
        except SQLAlchemyError:
            session.rollback()
            raise ServiceError(500, "问答已生成但记录写入失败", "database_error")

    return {
        "id": record.id,
        "question": question,
        "answer": answer,
        "answer_status": answer_status,
        "citations": citations,
        "hits": [hit_to_dict(hit) for hit in hits],
        "search_mode": normalized_mode,
        "llm_model": llm_model,
        "elapsed_ms": elapsed_ms,
        "create_time": record.create_time,
        "prompt": prompt if include_context else None,
        "error": error,
    }


def list_chat_records(session: Session, *, limit: int = 50) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ChatRecord).order_by(ChatRecord.create_time.desc(), ChatRecord.id.desc()).limit(limit)
    ).all()
    return [
        {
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
        for row in rows
    ]
