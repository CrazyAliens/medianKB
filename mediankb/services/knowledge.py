"""Knowledge-base and document bookkeeping."""

from __future__ import annotations

import copy
from collections import Counter
from typing import Any

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..errors import ServiceError
from ..core.embeddings import EmbeddingError
from ..core.retrieval import l2_normalize, pack_vector
from ..core.tokenizer import tokenize
from ..models import Document, Embedding, KbWorkflow, Knowledge, Paragraph, Posting, utcnow
from .locking import WRITE_LOCK


def get_document_in_knowledge(session: Session, knowledge_id: str, document_id: str) -> Document:
    """Resolve a document scoped to one knowledge base (404 otherwise)."""
    document = get_document(session, document_id)
    if document.knowledge_id != knowledge_id:
        raise ServiceError(404, f"文档不存在：{document_id}", "document_not_found")
    return document


def _commit(session: Session) -> None:
    try:
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise ServiceError(500, "数据库写入失败，请稍后重试", "database_error") from exc


def create_knowledge(
    session: Session,
    *,
    name: str,
    desc: str,
    embedder_name: str,
    file_count_limit: int = 50,
    max_files_per_upload: int = 50,
    max_file_size_mb: float | None = None,
) -> Knowledge:
    knowledge = Knowledge(
        name=name,
        desc=desc,
        embedding_model=embedder_name,
        file_count_limit=file_count_limit,
        max_files_per_upload=max_files_per_upload,
        max_file_size_mb=max_file_size_mb,
        meta={"source": "api"},
    )
    session.add(knowledge)
    _commit(session)
    session.refresh(knowledge)
    return knowledge


def get_knowledge(session: Session, knowledge_id: str) -> Knowledge:
    knowledge = session.get(Knowledge, knowledge_id)
    if knowledge is None:
        raise ServiceError(404, f"知识库不存在：{knowledge_id}", "knowledge_not_found")
    return knowledge


def update_knowledge(
    session: Session,
    knowledge: Knowledge,
    *,
    name: str | None,
    desc: str | None,
    max_files_per_upload: int | None = None,
    max_file_size_mb: float | None = None,
) -> Knowledge:
    if name is not None:
        knowledge.name = name
    if desc is not None:
        knowledge.desc = desc
    if max_files_per_upload is not None:
        knowledge.max_files_per_upload = max_files_per_upload
    if max_file_size_mb is not None:
        knowledge.max_file_size_mb = max_file_size_mb
    knowledge.update_time = utcnow()
    _commit(session)
    session.refresh(knowledge)
    return knowledge


def delete_knowledge(session: Session, knowledge_id: str) -> None:
    from .agents import detach_agent_references

    with WRITE_LOCK:
        knowledge = get_knowledge(session, knowledge_id)
        detach_agent_references(session, knowledge_id=knowledge.id)
        session.delete(knowledge)
        _commit(session)


# -------------------------------------------------------- workflow knowledge base
WORKFLOW_TEMPLATE: dict[str, Any] = {
    "nodes": [
        {"id": "start", "type": "start", "position": {"x": 60, "y": 200}, "data": {}, "collapsed": False},
        {"id": "extract-1", "type": "extract", "position": {"x": 380, "y": 180}, "data": {"source": "upload"}, "collapsed": False},
        {
            "id": "segment-1",
            "type": "segment",
            "position": {"x": 700, "y": 150},
            "data": {
                "source": "extract-1:document_list",
                "strategy": "smart",
                "chunk_length": 256,
                "assoc_question": True,
                "assoc_title": True,
            },
            "collapsed": False,
        },
        {"id": "kb-write-1", "type": "kb_write", "position": {"x": 1020, "y": 180}, "data": {"input": "segment-1:paragraph_list"}, "collapsed": False},
    ],
    "edges": [
        {"id": "edge-start-extract", "source": "start", "target": "extract-1"},
        {"id": "edge-extract-segment", "source": "extract-1", "target": "segment-1"},
        {"id": "edge-segment-write", "source": "segment-1", "target": "kb-write-1"},
    ],
    "viewport": {"x": 0, "y": 0, "zoom": 1},
}


def get_workflow(session: Session, knowledge: Knowledge) -> dict[str, Any]:
    row = session.get(KbWorkflow, knowledge.id)
    return {
        "knowledge_id": knowledge.id,
        "converted": knowledge.type == "workflow",
        "definition": row.definition if row is not None else None,
        "update_time": row.update_time if row is not None else None,
    }


def _validate_workflow_definition(definition: Any) -> dict[str, Any]:
    if not isinstance(definition, dict):
        raise ServiceError(422, "工作流定义必须是对象", "invalid_workflow_definition")
    nodes = definition.get("nodes")
    edges = definition.get("edges", [])
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ServiceError(422, "nodes 与 edges 必须是列表", "invalid_workflow_definition")
    if len(nodes) > 100 or len(edges) > 200:
        raise ServiceError(422, "节点或连线数量超出上限（100 / 200）", "invalid_workflow_definition")
    node_ids: set[str] = set()
    has_start = False
    clean_nodes: list[dict[str, Any]] = []
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not node["id"].strip():
            raise ServiceError(422, "节点缺少合法 id", "invalid_workflow_definition")
        node_id = node["id"].strip()
        if node_id in node_ids:
            raise ServiceError(422, f"节点 id 重复：{node_id}", "invalid_workflow_definition")
        node_ids.add(node_id)
        if node.get("type") == "start":
            has_start = True
        position = node.get("position")
        if not isinstance(position, dict) or not isinstance(position.get("x"), (int, float)) or not isinstance(position.get("y"), (int, float)):
            raise ServiceError(422, f"节点 {node_id} 缺少合法坐标", "invalid_workflow_definition")
        data = node.get("data")
        if data is not None and not isinstance(data, dict):
            raise ServiceError(422, f"节点 {node_id} 的 data 必须是对象", "invalid_workflow_definition")
        clean_nodes.append(
            {
                "id": node_id,
                "type": str(node.get("type") or "custom"),
                "position": {"x": float(position["x"]), "y": float(position["y"])},
                "data": dict(data) if isinstance(data, dict) else {},
                "collapsed": bool(node.get("collapsed", False)),
            }
        )
    if not has_start:
        raise ServiceError(422, "工作流缺少开始节点（基本信息）", "invalid_workflow_definition")
    clean_edges: list[dict[str, Any]] = []
    edge_ids: set[str] = set()
    for edge in edges:
        if not isinstance(edge, dict):
            raise ServiceError(422, "连线必须是对象", "invalid_workflow_definition")
        source, target = edge.get("source"), edge.get("target")
        if not isinstance(source, str) or not isinstance(target, str) or source not in node_ids or target not in node_ids:
            raise ServiceError(422, "连线引用了不存在的节点", "invalid_workflow_definition")
        if source == target:
            raise ServiceError(422, "连线不能连接节点自身", "invalid_workflow_definition")
        edge_id = str(edge.get("id") or f"edge-{len(clean_edges) + 1}").strip()
        if edge_id in edge_ids:
            raise ServiceError(422, f"连线 id 重复：{edge_id}", "invalid_workflow_definition")
        edge_ids.add(edge_id)
        clean_edges.append({"id": edge_id, "source": source, "target": target})
    viewport = definition.get("viewport")
    clean_viewport: dict[str, float] | None = None
    if isinstance(viewport, dict):
        try:
            clean_viewport = {
                "x": float(viewport.get("x", 0)),
                "y": float(viewport.get("y", 0)),
                "zoom": float(viewport.get("zoom", 1)),
            }
        except (TypeError, ValueError):
            clean_viewport = None
    return {"nodes": clean_nodes, "edges": clean_edges, "viewport": clean_viewport}


def save_workflow(session: Session, knowledge: Knowledge, definition: Any) -> dict[str, Any]:
    """Persist the canvas definition; only workflow knowledge bases allow it."""
    if knowledge.type != "workflow":
        raise ServiceError(409, "请先转换为工作流知识库", "kb_not_converted")
    clean = _validate_workflow_definition(definition)
    row = session.get(KbWorkflow, knowledge.id)
    if row is None:
        row = KbWorkflow(knowledge_id=knowledge.id, definition=clean)
        session.add(row)
    else:
        row.definition = clean
    knowledge.update_time = utcnow()
    _commit(session)
    session.refresh(row)
    return {
        "knowledge_id": knowledge.id,
        "converted": True,
        "definition": row.definition,
        "update_time": row.update_time,
    }


def convert_to_workflow(session: Session, knowledge: Knowledge) -> dict[str, Any]:
    """One-way conversion to a workflow knowledge base (MaxKB semantics)."""
    row = session.get(KbWorkflow, knowledge.id)
    if knowledge.type != "workflow":
        knowledge.type = "workflow"
        knowledge.update_time = utcnow()
    if row is None:
        row = KbWorkflow(knowledge_id=knowledge.id, definition=copy.deepcopy(WORKFLOW_TEMPLATE))
        session.add(row)
    _commit(session)
    session.refresh(row)
    return {
        "knowledge_id": knowledge.id,
        "converted": True,
        "definition": row.definition,
        "update_time": row.update_time,
    }


def knowledge_summary(session: Session, knowledge: Knowledge) -> dict[str, Any]:
    document_count = session.scalar(select(func.count()).select_from(Document).where(Document.knowledge_id == knowledge.id)) or 0
    paragraph_count = session.scalar(select(func.count()).select_from(Paragraph).where(Paragraph.knowledge_id == knowledge.id)) or 0
    return {
        "id": knowledge.id,
        "name": knowledge.name,
        "desc": knowledge.desc,
        "type": knowledge.type,
        "scope": knowledge.scope,
        "embedding_model": knowledge.embedding_model,
        "file_count_limit": knowledge.file_count_limit,
        "max_files_per_upload": int(knowledge.max_files_per_upload or 50),
        "max_file_size_mb": knowledge.max_file_size_mb,
        "document_count": int(document_count),
        "paragraph_count": int(paragraph_count),
        "meta": knowledge.meta or {},
        "create_time": knowledge.create_time,
        "update_time": knowledge.update_time,
    }


def list_knowledge(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(select(Knowledge).order_by(Knowledge.create_time, Knowledge.id)).all()
    return [knowledge_summary(session, knowledge) for knowledge in rows]


# --------------------------------------------------------------------- documents
def get_document(session: Session, document_id: str) -> Document:
    document = session.get(Document, document_id)
    if document is None:
        raise ServiceError(404, f"文档不存在：{document_id}", "document_not_found")
    return document


def _paragraph_counts(session: Session, document_ids: list[str]) -> dict[str, int]:
    if not document_ids:
        return {}
    rows = session.execute(
        select(Paragraph.document_id, func.count()).where(Paragraph.document_id.in_(document_ids)).group_by(Paragraph.document_id)
    ).all()
    return {document_id: int(count) for document_id, count in rows}


def _vectorized_counts(session: Session, document_ids: list[str]) -> dict[str, int]:
    """Number of active embedding rows per document (for the 待向量化 flag)."""
    if not document_ids:
        return {}
    rows = session.execute(
        select(Embedding.document_id, func.count())
        .where(Embedding.document_id.in_(document_ids), Embedding.is_active.is_(True))
        .group_by(Embedding.document_id)
    ).all()
    return {document_id: int(count) for document_id, count in rows}


def document_summary(session: Session, document: Document) -> dict[str, Any]:
    count = session.scalar(select(func.count()).select_from(Paragraph).where(Paragraph.document_id == document.id)) or 0
    vector_count = (
        session.scalar(
            select(func.count())
            .select_from(Embedding)
            .where(Embedding.document_id == document.id, Embedding.is_active.is_(True))
        )
        or 0
    )
    return {
        "id": document.id,
        "knowledge_id": document.knowledge_id,
        "name": document.name,
        "char_length": document.char_length,
        "status": document.status,
        "is_active": document.is_active,
        "paragraph_count": int(count),
        "hit_handling_method": document.hit_handling_method,
        "directly_return_similarity": document.directly_return_similarity,
        "meta": document.meta or {},
        "vectorized": int(count) > 0 and int(vector_count) >= int(count),
        "create_time": document.create_time,
        "update_time": document.update_time,
    }


def list_documents(session: Session, knowledge_id: str) -> list[dict[str, Any]]:
    get_knowledge(session, knowledge_id)
    documents = session.scalars(
        select(Document).where(Document.knowledge_id == knowledge_id).order_by(Document.create_time, Document.id)
    ).all()
    counts = _paragraph_counts(session, [document.id for document in documents])
    vector_counts = _vectorized_counts(session, [document.id for document in documents])
    summaries: list[dict[str, Any]] = []
    for document in documents:
        summaries.append(
            {
                "id": document.id,
                "knowledge_id": document.knowledge_id,
                "name": document.name,
                "char_length": document.char_length,
                "status": document.status,
                "is_active": document.is_active,
                "paragraph_count": counts.get(document.id, 0),
                "hit_handling_method": document.hit_handling_method,
                "directly_return_similarity": document.directly_return_similarity,
                "meta": document.meta or {},
                "vectorized": counts.get(document.id, 0) > 0
                and vector_counts.get(document.id, 0) >= counts.get(document.id, 0),
                "create_time": document.create_time,
                "update_time": document.update_time,
            }
        )
    return summaries


def delete_document(session: Session, document_id: str) -> None:
    with WRITE_LOCK:
        document = get_document(session, document_id)
        session.delete(document)
        _commit(session)


def list_paragraphs(session: Session, document_id: str) -> list[dict[str, Any]]:
    document = get_document(session, document_id)
    rows = session.scalars(
        select(Paragraph).where(Paragraph.document_id == document.id).order_by(Paragraph.ordinal, Paragraph.id)
    ).all()
    return [paragraph_summary(document, paragraph) for paragraph in rows]


def paragraph_summary(document: Document, paragraph: Paragraph) -> dict[str, Any]:
    return {
        "id": paragraph.id,
        "knowledge_id": paragraph.knowledge_id,
        "document_id": paragraph.document_id,
        "document_name": document.name,
        "ordinal": paragraph.ordinal,
        "title": paragraph.title,
        "heading_path": list(paragraph.heading_path or []),
        "heading": paragraph.heading,
        "content": paragraph.content,
        "char_length": len(paragraph.content),
        "token_count": paragraph.token_count,
        "is_active": paragraph.is_active,
        "hit_num": paragraph.hit_num,
        "status": paragraph.status,
        "questions": list(paragraph.questions or []),
        "create_time": paragraph.create_time,
    }


def get_paragraph_in_document(session: Session, knowledge_id: str, document_id: str, paragraph_id: str):
    """Resolve a paragraph scoped to its knowledge base / document (404 otherwise)."""
    document = get_document_in_knowledge(session, knowledge_id, document_id)
    paragraph = session.get(Paragraph, paragraph_id)
    if paragraph is None or paragraph.document_id != document.id:
        raise ServiceError(404, f"分段不存在：{paragraph_id}", "paragraph_not_found")
    return document, paragraph


def update_paragraph(
    session: Session,
    document: Document,
    paragraph: Paragraph,
    *,
    title: str | None = None,
    content: str | None = None,
    questions: list[str] | None = None,
) -> tuple[Paragraph, bool]:
    """Edit a paragraph's Markdown and/or heading path.

    Rebuilds its BM25 postings and invalidates its embeddings when text or the
    heading changes (heading path is part of the embedding text). The
    document then shows「待向量化」until the user runs 向量化 again.
    """
    knowledge = session.get(Knowledge, paragraph.knowledge_id)
    new_content = paragraph.content if content is None else content.strip()
    if not new_content:
        raise ServiceError(422, "分段内容不能为空", "invalid_paragraph_content")
    new_path = list(paragraph.heading_path or [])
    if title is not None:
        parts = [part.strip() for part in title.split(" > ") if part.strip()]
        new_path = parts or [title.strip()]
    heading_changed = new_path != list(paragraph.heading_path or [])
    content_changed = new_content != paragraph.content
    new_questions = list(paragraph.questions or []) if questions is None else questions
    questions_changed = new_questions != list(paragraph.questions or [])
    if not heading_changed and not content_changed and not questions_changed:
        return paragraph, False

    now = utcnow()
    with WRITE_LOCK:
        try:
            paragraph.content = new_content
            paragraph.heading_path = new_path
            paragraph.title = new_path[-1] if new_path else ""
            paragraph.questions = new_questions
            embed_text = f"{' / '.join(new_path)}\n{new_content}" if new_path else new_content
            terms = tokenize(embed_text)
            paragraph.token_count = len(terms)
            paragraph.update_time = now
            if heading_changed or content_changed:
                session.execute(sa_delete(Posting).where(Posting.paragraph_id == paragraph.id))
                counts = Counter(terms)
                if counts:
                    session.add_all(
                        Posting(paragraph_id=paragraph.id, term=term, tf=int(tf)) for term, tf in counts.items()
                    )
                # Heading path + content both feed the embedding text, so any edit
                # invalidates the old vector (never keep a stale embedding).
                session.execute(sa_delete(Embedding).where(Embedding.paragraph_id == paragraph.id))
                # session uses autoflush=False; flush first so SUM(length(...))
                # sees the new content (otherwise char_length stays stale).
                session.flush()
                total_chars = session.scalar(
                    select(func.coalesce(func.sum(func.length(Paragraph.content)), 0)).where(
                        Paragraph.document_id == document.id
                    )
                )
                document.char_length = int(total_chars or 0)
            document.update_time = now
            if knowledge is not None:
                knowledge.update_time = now
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            raise ServiceError(500, "分段保存失败，请稍后重试", "database_error") from exc
    return paragraph, True


def update_document(
    session: Session,
    document: Document,
    *,
    name: str | None = None,
    is_active: bool | None = None,
) -> Document:
    """Rename and/or toggle a document. Names stay unique inside one KB."""
    if name is not None and name != document.name:
        clash = session.scalar(
            select(Document.id).where(
                Document.knowledge_id == document.knowledge_id,
                Document.name == name,
                Document.id != document.id,
            )
        )
        if clash is not None:
            raise ServiceError(409, f"已存在同名文档：{name}", "document_name_conflict")
        document.name = name
    if is_active is not None:
        document.is_active = is_active
    document.update_time = utcnow()
    _commit(session)
    session.refresh(document)
    return document


def database_stats(session: Session) -> dict[str, Any]:
    return {
        "knowledge": int(session.scalar(select(func.count()).select_from(Knowledge)) or 0),
        "documents": int(session.scalar(select(func.count()).select_from(Document)) or 0),
        "paragraphs": int(session.scalar(select(func.count()).select_from(Paragraph)) or 0),
        "embeddings": int(session.scalar(select(func.count()).select_from(Embedding)) or 0),
    }


REEMBED_BATCH = 64


def _reembed_text(heading_path: list[str] | None, content: str) -> str:
    """Rebuild the ingestion-time embedding text (heading path prefix + body)."""
    path = list(heading_path or [])
    prefix = f"{' / '.join(path)}\n" if path else ""
    return f"{prefix}{content}"


def reembed_knowledge(
    session: Session,
    knowledge: Knowledge,
    *,
    embedder,
    embedding_config_id: str | None = None,
) -> dict[str, Any]:
    """Switch a knowledge base to ``embedder`` and re-vectorize all paragraphs.

    Paragraph text is rebuilt exactly the way ingest builds it (heading path
    prefix + content), so query-time embeddings stay comparable. Every
    embedding row of the KB is replaced in one transaction; BM25 postings are
    kept unchanged (they do not depend on the vector model).
    """
    rows = session.execute(
        select(Paragraph.id, Paragraph.document_id, Paragraph.heading_path, Paragraph.content, Paragraph.update_time)
        .where(Paragraph.knowledge_id == knowledge.id)
        .order_by(Paragraph.ordinal, Paragraph.id)
    ).all()
    snapshot = {row.id: (row.heading_path, row.content, row.update_time) for row in rows}
    texts = [_reembed_text(row.heading_path, row.content) for row in rows]

    vectors: list[list[float]] = []
    try:
        for start in range(0, len(texts), REEMBED_BATCH):
            vectors.extend(embedder.embed_documents(texts[start : start + REEMBED_BATCH]))
    except EmbeddingError as exc:
        raise ServiceError(502, f"重新向量化失败：{exc}", "embedding_error") from exc
    except (TypeError, ValueError) as exc:
        raise ServiceError(502, f"向量化返回了无法解析的结果：{exc}", "embedding_error") from exc
    if len(vectors) != len(texts):
        raise ServiceError(
            502,
            f"向量化服务返回 {len(vectors)} 个向量，但段落数为 {len(texts)}",
            "embedding_error",
        )

    packed: list[bytes] = []
    dims: set[int] = set()
    for vector in vectors:
        try:
            normalized = l2_normalize(vector)
        except (TypeError, ValueError) as exc:
            raise ServiceError(502, f"向量化返回了无效向量：{exc}", "embedding_error") from exc
        dims.add(len(normalized))
        packed.append(pack_vector(normalized))
    if len(dims) > 1:
        raise ServiceError(502, "向量化服务返回的向量维度不一致", "embedding_error")
    dimension = next(iter(dims)) if dims else 0

    now = utcnow()
    try:
        with WRITE_LOCK:
            # Embedding ran outside the lock. If any paragraph changed or was
            # deleted in the meantime, never write vectors derived from stale
            # text: abort and leave the existing embeddings untouched.
            current_rows = session.execute(
                select(Paragraph.id, Paragraph.heading_path, Paragraph.content, Paragraph.update_time)
                .where(Paragraph.knowledge_id == knowledge.id)
            ).all()
            current_snapshot = {
                row.id: (row.heading_path, row.content, row.update_time) for row in current_rows
            }
            if current_snapshot != snapshot:
                raise ServiceError(409, "分段内容在重嵌入期间发生变化，请重试", "embedding_index_conflict")
            fresh_knowledge = session.get(Knowledge, knowledge.id, populate_existing=True)
            if fresh_knowledge is None:
                raise ServiceError(404, "知识库已被删除", "knowledge_not_found")
            knowledge = fresh_knowledge
            session.execute(
                sa_delete(Embedding).where(Embedding.knowledge_id == knowledge.id)
            )
            for row, packed_vector in zip(rows, packed):
                session.add(
                    Embedding(
                        knowledge_id=knowledge.id,
                        document_id=row.document_id,
                        paragraph_id=row.id,
                        source_type="paragraph",
                        model=embedder.name,
                        dim=dimension,
                        vector=packed_vector,
                        is_active=True,
                        create_time=now,
                    )
                )
            meta = dict(knowledge.meta or {})
            if embedding_config_id:
                meta["embedding_config_id"] = embedding_config_id
            else:
                meta.pop("embedding_config_id", None)
            knowledge.meta = meta
            knowledge.embedding_model = embedder.name
            knowledge.update_time = now
            session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise ServiceError(500, "重新向量化写入失败，旧向量未变更", "database_error") from exc

    return {
        "embedded": len(rows),
        "embedding_model": embedder.name,
        "dimension": dimension,
    }


def vectorize_documents(
    session: Session,
    knowledge: Knowledge,
    *,
    document_ids: list[str] | None = None,
    embedder,
) -> dict[str, Any]:
    """Vectorize uploaded documents on demand (upload → 向量化).

    ``document_ids`` empty means every document of the KB that does not have
    complete embeddings yet. Paragraphs/postings already exist from upload;
    this only creates (or replaces, for explicitly selected docs) their
    embedding rows. On provider failure nothing is written.
    """
    all_docs = list(session.scalars(select(Document).where(Document.knowledge_id == knowledge.id)).all())
    by_id = {doc.id: doc for doc in all_docs}
    requested = [str(item) for item in (document_ids or [])]
    if requested:
        docs = []
        for item in requested:
            doc = by_id.get(item)
            if doc is None:
                raise ServiceError(404, f"文档不存在：{item}", "document_not_found")
            if doc not in docs:
                docs.append(doc)
    else:
        para_counts = _paragraph_counts(session, [doc.id for doc in all_docs])
        vector_counts = _vectorized_counts(session, [doc.id for doc in all_docs])
        docs = [
            doc
            for doc in all_docs
            if para_counts.get(doc.id, 0) > 0 and vector_counts.get(doc.id, 0) < para_counts.get(doc.id, 0)
        ]
    if not docs:
        return {"documents": 0, "embedded": 0, "embedding_model": embedder.name, "dimension": 0}

    existing = session.scalar(
        select(func.count()).select_from(Embedding).where(Embedding.knowledge_id == knowledge.id)
    ) or 0
    if int(existing) > 0 and knowledge.embedding_model != embedder.name:
        raise ServiceError(
            409,
            f"知识库「{knowledge.name}」当前向量模型为 {knowledge.embedding_model}，"
            f"与本次向量化使用的模型 {embedder.name} 不一致；请先在设置中切换向量模型并重新向量化",
            "embedding_model_mismatch",
        )

    doc_ids = [doc.id for doc in docs]
    rows = session.execute(
        select(Paragraph.id, Paragraph.document_id, Paragraph.heading_path, Paragraph.content, Paragraph.update_time)
        .where(Paragraph.document_id.in_(doc_ids))
        .order_by(Paragraph.document_id, Paragraph.ordinal, Paragraph.id)
    ).all()
    if not rows:
        return {"documents": 0, "embedded": 0, "embedding_model": embedder.name, "dimension": 0}
    snapshot = {row.id: (row.heading_path, row.content, row.update_time) for row in rows}
    texts = [_reembed_text(row.heading_path, row.content) for row in rows]
    vectors: list[list[float]] = []
    try:
        for start in range(0, len(texts), REEMBED_BATCH):
            vectors.extend(embedder.embed_documents(texts[start : start + REEMBED_BATCH]))
    except EmbeddingError as exc:
        raise ServiceError(502, f"向量化失败：{exc}", "embedding_error") from exc
    except (TypeError, ValueError) as exc:
        raise ServiceError(502, f"向量化返回了无法解析的结果：{exc}", "embedding_error") from exc
    if len(vectors) != len(texts):
        raise ServiceError(
            502,
            f"向量化服务返回 {len(vectors)} 个向量，但段落数为 {len(texts)}",
            "embedding_error",
        )
    packed: list[bytes] = []
    dims: set[int] = set()
    for vector in vectors:
        try:
            normalized = l2_normalize(vector)
        except (TypeError, ValueError) as exc:
            raise ServiceError(502, f"向量化返回了无效向量：{exc}", "embedding_error") from exc
        dims.add(len(normalized))
        packed.append(pack_vector(normalized))
    if len(dims) > 1:
        raise ServiceError(502, "向量化服务返回的向量维度不一致", "embedding_error")
    dimension = next(iter(dims)) if dims else 0

    now = utcnow()
    try:
        with WRITE_LOCK:
            # Re-read the snapshot under the write lock. An editor may have
            # changed / deleted paragraphs while the embedding call was in
            # flight; writing the old vectors would mark stale data as indexed.
            current_rows = session.execute(
                select(Paragraph.id, Paragraph.heading_path, Paragraph.content, Paragraph.update_time)
                .where(Paragraph.id.in_(list(snapshot)))
            ).all()
            current_snapshot = {
                row.id: (row.heading_path, row.content, row.update_time) for row in current_rows
            }
            if current_snapshot != snapshot:
                raise ServiceError(409, "分段内容在向量化期间发生变化，请重试", "embedding_index_conflict")
            fresh_knowledge = session.get(Knowledge, knowledge.id, populate_existing=True)
            if fresh_knowledge is None:
                raise ServiceError(404, "知识库已被删除", "knowledge_not_found")
            existing_now = session.scalar(
                select(func.count()).select_from(Embedding).where(Embedding.knowledge_id == knowledge.id)
            ) or 0
            if int(existing_now) > 0 and fresh_knowledge.embedding_model != embedder.name:
                raise ServiceError(
                    409,
                    f"知识库「{fresh_knowledge.name}」当前向量模型为 {fresh_knowledge.embedding_model}，"
                    f"与本次向量化使用的模型 {embedder.name} 不一致；请先在设置中切换向量模型并重新向量化",
                    "embedding_model_mismatch",
                )
            knowledge = fresh_knowledge
            session.execute(sa_delete(Embedding).where(Embedding.document_id.in_(doc_ids)))
            for row, packed_vector in zip(rows, packed):
                session.add(
                    Embedding(
                        knowledge_id=knowledge.id,
                        document_id=row.document_id,
                        paragraph_id=row.id,
                        source_type="paragraph",
                        model=embedder.name,
                        dim=dimension,
                        vector=packed_vector,
                        is_active=True,
                        create_time=now,
                    )
                )
            for doc in docs:
                meta = dict(doc.meta or {})
                meta["embedding_model"] = embedder.name
                doc.meta = meta
                doc.update_time = now
            knowledge.embedding_model = embedder.name
            knowledge.update_time = now
            session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise ServiceError(500, "向量化写入失败，旧向量未变更", "database_error") from exc

    return {
        "documents": len(docs),
        "embedded": len(rows),
        "embedding_model": embedder.name,
        "dimension": dimension,
    }
