"""Document routes: list, upload text/upload file, update, delete, paragraphs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile, status
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.embeddings import Embedder
from ..errors import ServiceError
from ..schemas import DocumentList, DocumentOut, DocumentTextIn, DocumentUpdate, IngestOut
from ..services import ingest as ingest_service
from ..services import knowledge as service
from .deps import _check_workspace, get_embedder, get_session, get_settings, resolve_kb_embedder

router = APIRouter(tags=["documents"])


@router.get("/workspace/{workspace_id}/knowledge/{knowledge_id}/document", response_model=DocumentList)
def list_documents(workspace_id: str, knowledge_id: str, session: Session = Depends(get_session)):
    _check_workspace(workspace_id)
    items = service.list_documents(session, knowledge_id)
    return {"items": items, "total": len(items)}


@router.post(
    "/workspace/{workspace_id}/knowledge/{knowledge_id}/document",
    response_model=IngestOut,
    status_code=status.HTTP_201_CREATED,
)
def create_document(
    workspace_id: str,
    knowledge_id: str,
    payload: DocumentTextIn,
    request: Request,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: Embedder = Depends(get_embedder),
):
    """Create (or replace, when ``replace`` is true) a document from JSON text."""
    _check_workspace(workspace_id)
    knowledge = service.get_knowledge(session, knowledge_id)
    embedder = resolve_kb_embedder(request, session, knowledge, embedder)
    limit_mb = knowledge.max_file_size_mb if knowledge.max_file_size_mb is not None else settings.max_upload_mb
    if len(payload.content.encode("utf-8")) > int(limit_mb * 1024 * 1024):
        raise ServiceError(413, f"文本超过大小上限 {limit_mb:g} MB", "file_too_large")
    result = ingest_service.ingest_text(
        session,
        knowledge_id=knowledge_id,
        name=payload.name,
        text=payload.content,
        settings=settings,
        embedder=embedder,
        replace=payload.replace,
        vectorize=payload.vectorize,
    )
    return {
        "document": service.document_summary(session, result["document"]),
        "paragraph_count": result["paragraph_count"],
        "embedded": result["embedded"],
        "embedding_model": result["embedding_model"],
        "dimension": result["dimension"],
        "replaced": result["replaced"],
    }


@router.post(
    "/workspace/{workspace_id}/knowledge/{knowledge_id}/document/upload",
    response_model=IngestOut,
    status_code=status.HTTP_201_CREATED,
)
def upload_document(
    workspace_id: str,
    knowledge_id: str,
    request: Request,
    file: UploadFile = File(...),
    replace: bool = Form(default=True),
    vectorize: bool = Form(default=True),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: Embedder = Depends(get_embedder),
):
    """Upload a UTF-8 ``.md`` / ``.markdown`` / ``.txt`` file."""
    _check_workspace(workspace_id)
    knowledge = service.get_knowledge(session, knowledge_id)
    embedder = resolve_kb_embedder(request, session, knowledge, embedder)
    limit_mb = knowledge.max_file_size_mb if knowledge.max_file_size_mb is not None else settings.max_upload_mb
    # Read at most limit + 1 bytes so a huge upload never lands in memory in full.
    raw = file.file.read(int(limit_mb * 1024 * 1024) + 1)
    result = ingest_service.ingest_upload(
        session,
        knowledge_id=knowledge_id,
        filename=file.filename,
        raw=raw,
        settings=settings,
        embedder=embedder,
        replace=replace,
        max_file_size_mb=knowledge.max_file_size_mb,
        vectorize=vectorize,
    )
    return {
        "document": service.document_summary(session, result["document"]),
        "paragraph_count": result["paragraph_count"],
        "embedded": result["embedded"],
        "embedding_model": result["embedding_model"],
        "dimension": result["dimension"],
        "replaced": result["replaced"],
    }


def _scoped(session: Session, knowledge_id: str, document_id: str):
    return service.get_document_in_knowledge(session, knowledge_id, document_id)


@router.get("/workspace/{workspace_id}/knowledge/{knowledge_id}/document/{document_id}", response_model=DocumentOut)
def get_document(
    workspace_id: str,
    knowledge_id: str,
    document_id: str,
    session: Session = Depends(get_session),
):
    _check_workspace(workspace_id)
    document = _scoped(session, knowledge_id, document_id)
    return service.document_summary(session, document)


@router.patch("/workspace/{workspace_id}/knowledge/{knowledge_id}/document/{document_id}", response_model=DocumentOut)
def update_document(
    workspace_id: str,
    knowledge_id: str,
    document_id: str,
    payload: DocumentUpdate,
    session: Session = Depends(get_session),
):
    """Rename and/or toggle ``is_active``; omitted fields stay unchanged."""
    _check_workspace(workspace_id)
    document = _scoped(session, knowledge_id, document_id)
    document = service.update_document(session, document, name=payload.name, is_active=payload.is_active)
    return service.document_summary(session, document)


@router.delete(
    "/workspace/{workspace_id}/knowledge/{knowledge_id}/document/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_document(
    workspace_id: str,
    knowledge_id: str,
    document_id: str,
    session: Session = Depends(get_session),
):
    _check_workspace(workspace_id)
    document = _scoped(session, knowledge_id, document_id)
    service.delete_document(session, document.id)
