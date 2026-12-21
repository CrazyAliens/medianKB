"""Document ingestion: Markdown text in, paragraphs + embeddings + postings out.

Re-uploading a document with the same name inside one knowledge base replaces
the previous version atomically: the old document row is deleted (its
paragraphs, embeddings and postings cascade) and the new derived rows are
committed in the same transaction. Embeddings are computed and validated
*before* the write lock is taken, so a provider failure never destroys the
indexed old version.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.embeddings import Embedder, EmbeddingError
from ..core.retrieval import l2_normalize, pack_vector
from ..core.splitter import ChunkDraft, normalize_markdown, split_markdown
from ..core.tokenizer import tokenize
from ..errors import ServiceError
from ..models import Document, Embedding, Knowledge, Paragraph, Posting, utcnow
from .locking import WRITE_LOCK
from .knowledge import get_knowledge

ALLOWED_SUFFIXES = frozenset({".md", ".markdown", ".txt"})


def clean_text(text: str) -> str:
    """Normalize line endings and BOM the same way the splitter does."""
    return normalize_markdown(text)


def _embedding_text(draft: ChunkDraft) -> str:
    if draft.heading_path:
        return f"{' / '.join(draft.heading_path)}\n{draft.content}"
    return draft.content


def _embed_and_validate(embedder: Embedder, texts: Sequence[str]) -> tuple[list[bytes], int]:
    """Embed every chunk, L2-normalize and pack each vector as float32 bytes.

    Returns ``(packed_vectors, dim)``. Any provider or shape failure becomes a
    502 ``ServiceError`` before the database is touched.
    """
    try:
        vectors = embedder.embed_documents(list(texts))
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
    if len(dims) != 1:
        raise ServiceError(502, "向量化服务返回的向量维度不一致", "embedding_error")
    return packed, next(iter(dims))


def _ensure_embedding_model(session: Session, knowledge: Knowledge, embedder: Embedder) -> None:
    """Keep automatic vectorization consistent with the KB's indexed model.

    If vectors from another model already exist, refuse to mix models; on a
    still-unvectorized KB, adopt the embedder that is about to write vectors.
    """
    existing_vectors = session.scalar(
        select(func.count()).select_from(Embedding).where(Embedding.knowledge_id == knowledge.id)
    ) or 0
    if int(existing_vectors) > 0:
        if knowledge.embedding_model != embedder.name:
            raise ServiceError(
                409,
                f"知识库「{knowledge.name}」当前向量模型为 {knowledge.embedding_model}，"
                f"本次入库使用 {embedder.name}；请先切换向量模型并重新向量化",
                "embedding_model_mismatch",
            )
    elif knowledge.embedding_model != embedder.name:
        knowledge.embedding_model = embedder.name


def ingest_text(
    session: Session,
    *,
    knowledge_id: str,
    name: str,
    text: str,
    settings: Settings,
    embedder: Embedder,
    replace: bool = True,
    vectorize: bool = True,
) -> dict[str, Any]:
    """Index ``text`` as document ``name`` inside ``knowledge_id``.

    ``replace=True`` (default, MaxKB upload semantics) replaces an existing
    document with the same name; ``replace=False`` raises 409 instead.
    Returns a summary dict for the API layer.
    """
    title = name.strip()
    if not title:
        raise ServiceError(422, "文档名称不能为空", "invalid_document_name")
    if len(title) > 200:
        raise ServiceError(422, "文档名称不能超过 200 个字符", "invalid_document_name")
    normalized = clean_text(text)
    if not normalized:
        raise ServiceError(422, "文档内容为空，无法建立索引", "empty_document")

    # Cheap pre-checks BEFORE any paid embedding call: unknown KB / name
    # conflict / document count limit must not burn provider quota. The same
    # checks run again under WRITE_LOCK below to stay race-safe.
    knowledge = get_knowledge(session, knowledge_id)
    existing = session.scalar(
        select(Document.id).where(Document.knowledge_id == knowledge.id, Document.name == title)
    )
    if existing is not None and not replace:
        raise ServiceError(409, f"已存在同名文档：{title}", "document_name_conflict")
    if existing is None:
        current = session.scalar(
            select(func.count()).select_from(Document).where(Document.knowledge_id == knowledge.id)
        ) or 0
        if int(current) >= knowledge.file_count_limit:
            raise ServiceError(
                409,
                f"知识库文档数量已达上限 {knowledge.file_count_limit}，请先删除旧文档或调高上限",
                "file_count_limit_exceeded",
            )
    if vectorize:
        _ensure_embedding_model(session, knowledge, embedder)

    drafts = split_markdown(normalized, max_chars=settings.max_chars, min_chars=settings.min_chars)
    if not drafts:
        raise ServiceError(422, "文档切分后没有可索引的段落（内容过短）", "empty_document")
    texts = [_embedding_text(draft) for draft in drafts]
    terms_list = [tokenize(embedding_text) for embedding_text in texts]

    # Network / provider work happens outside the write lock and before any
    # database mutation. With vectorize=False (the console's upload step) the
    # document is only split + indexed for BM25; embeddings are created later
    # by ``POST .../documents/vectorize``.
    packed_vectors: list[bytes] = []
    dimension = 0
    if vectorize:
        packed_vectors, dimension = _embed_and_validate(embedder, texts)

    with WRITE_LOCK:
        knowledge = get_knowledge(session, knowledge_id)
        existing = session.scalar(
            select(Document).where(Document.knowledge_id == knowledge.id, Document.name == title)
        )
        if existing is not None and not replace:
            raise ServiceError(409, f"已存在同名文档：{title}", "document_name_conflict")
        if existing is None:
            current = session.scalar(
                select(func.count()).select_from(Document).where(Document.knowledge_id == knowledge.id)
            ) or 0
            if int(current) >= knowledge.file_count_limit:
                raise ServiceError(
                    409,
                    f"知识库文档数量已达上限 {knowledge.file_count_limit}，请先删除旧文档或调高上限",
                    "file_count_limit_exceeded",
                )
        if vectorize:
            _ensure_embedding_model(session, knowledge, embedder)

        now = utcnow()
        try:
            if existing is not None:
                # ORM cascades remove paragraphs, embeddings and postings; the
                # database also enforces ON DELETE CASCADE for anything the
                # session does not have loaded.
                session.delete(existing)
                session.flush()

            document = Document(
                knowledge_id=knowledge.id,
                name=title,
                char_length=len(normalized),
                status="success",
                is_active=True,
                meta={
                    "format": "markdown",
                    "chunk_count": len(drafts),
                    "max_chars": settings.max_chars,
                    "min_chars": settings.min_chars,
                    "embedding_model": embedder.name if vectorize else "",
                    "content_sha256": hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
                },
                create_time=now,
                update_time=now,
            )
            session.add(document)
            session.flush()

            for ordinal, (draft, terms) in enumerate(zip(drafts, terms_list), 1):
                paragraph = Paragraph(
                    knowledge_id=knowledge.id,
                    document_id=document.id,
                    ordinal=ordinal,
                    title=draft.heading_path[-1] if draft.heading_path else "",
                    heading_path=list(draft.heading_path),
                    content=draft.content,
                    token_count=len(terms),
                    is_active=True,
                    hit_num=0,
                    source_type="paragraph",
                    status="success",
                    create_time=now,
                    update_time=now,
                )
                session.add(paragraph)
                session.flush()
                if vectorize:
                    session.add(
                        Embedding(
                            knowledge_id=knowledge.id,
                            document_id=document.id,
                            paragraph_id=paragraph.id,
                            source_type="paragraph",
                            model=embedder.name,
                            dim=dimension,
                            vector=packed_vectors[ordinal - 1],
                            is_active=True,
                            create_time=now,
                        )
                    )
                counts = Counter(terms)
                if counts:
                    session.add_all(
                        Posting(paragraph_id=paragraph.id, term=term, tf=int(tf)) for term, tf in counts.items()
                    )
            knowledge.update_time = now
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            raise ServiceError(500, "数据库写入失败，文档未被修改", "database_error") from exc

    return {
        "document": document,
        "paragraph_count": len(drafts),
        "embedded": len(packed_vectors),
        "embedding_model": embedder.name if vectorize else "",
        "dimension": dimension,
        "replaced": existing is not None,
    }


def ingest_upload(
    session: Session,
    *,
    knowledge_id: str,
    filename: str | None,
    raw: bytes,
    settings: Settings,
    embedder: Embedder,
    replace: bool = True,
    max_file_size_mb: float | None = None,
    vectorize: bool = True,
) -> dict[str, Any]:
    """Validate one uploaded file (extension + size + UTF-8) and ingest it.

    ``replace`` follows the same contract as :func:`ingest_text`: a file whose
    derived title matches an existing document replaces it when true and is
    rejected with 409 when false.

    Only the basename of the client-supplied filename is used, and only as a
    display title -- it never becomes a filesystem path.
    """
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name:
        raise ServiceError(422, "缺少文件名", "invalid_filename")
    suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if suffix not in ALLOWED_SUFFIXES:
        raise ServiceError(422, "仅支持上传 .md / .markdown / .txt 文本文件", "unsupported_file_type")
    limit_mb = max_file_size_mb if max_file_size_mb is not None else settings.max_upload_mb
    limit = int(limit_mb * 1024 * 1024)
    if len(raw) > limit:
        raise ServiceError(413, f"文件超过大小上限 {limit_mb:g} MB", "file_too_large")
    if not raw:
        raise ServiceError(422, "上传的文件为空", "empty_document")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ServiceError(422, "文件必须是 UTF-8 编码的纯文本 / Markdown", "invalid_encoding") from exc
    stem = name.rsplit(".", 1)[0] if suffix else name
    title = stem.strip() or name
    return ingest_text(
        session,
        knowledge_id=knowledge_id,
        name=title,
        text=text,
        settings=settings,
        embedder=embedder,
        replace=replace,
        vectorize=vectorize,
    )
