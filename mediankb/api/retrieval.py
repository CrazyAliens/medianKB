"""Retrieval routes: ``/hit_test`` with modes keywords / embedding / blend."""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.context import build_context
from ..core.embeddings import Embedder
from ..schemas import SearchRequest, SearchResponse, normalize_mode
from ..services import knowledge as service
from ..services import retrieval as retrieval_service
from ..services.retrieval import hit_to_dict
from .deps import _check_workspace, get_embedder, get_session, get_settings, resolve_kb_embedder

router = APIRouter(tags=["retrieval"])


@router.post("/workspace/{workspace_id}/knowledge/{knowledge_id}/hit_test", response_model=SearchResponse)
def hit_test(
    workspace_id: str,
    knowledge_id: str,
    payload: SearchRequest,
    request: Request,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: Embedder = Depends(get_embedder),
):
    """Retrieve evidence for a query without generating an answer."""
    _check_workspace(workspace_id)
    knowledge = service.get_knowledge(session, knowledge_id)
    embedder = resolve_kb_embedder(request, session, knowledge, embedder)
    mode = normalize_mode(payload.mode)
    top_k = min(payload.top_k, settings.max_top_k)
    started = time.perf_counter()
    hits, counts = retrieval_service.search(
        session,
        knowledge_id=knowledge.id,
        query=payload.query,
        mode=mode,
        top_k=top_k,
        settings=settings,
        embedder=embedder,
    )
    elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
    context = (
        build_context(hits, max_chars=settings.context_max_chars, max_chunks=settings.context_max_chunks)
        if payload.include_context
        else None
    )
    return SearchResponse(
        query=payload.query,
        mode=mode,
        top_k=top_k,
        elapsed_ms=elapsed_ms,
        candidate_counts=counts,
        hits=[hit_to_dict(hit) for hit in hits],
        context=context,
    )
