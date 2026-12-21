"""SQL-backed retrieval: BM25 over postings, dense over embeddings, RRF blend.

All scoring math lives in :mod:`mediankb.core.retrieval` and
:mod:`mediankb.core.fusion`; this module only loads rows, applies the
active filters and assembles :class:`~mediankb.core.models.SearchHit`.

Differences from MaxKB 2.0's ``blend_search.sql``: MaxKB adds cosine
similarity (``1 - distance``) and ``ts_rank_cd`` directly, although the two
live on incomparable scales. Here the lexical and dense rankings are fused by
reciprocal rank (``sum(1 / (k + rank))``), which needs no score calibration.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.embeddings import Embedder, EmbeddingError
from ..core.fusion import reciprocal_rank_fusion
from ..core.models import SearchHit
from ..core.retrieval import bm25_idf, bm25_term_score, dot, l2_normalize, unpack_vector
from ..core.tokenizer import tokenize
from ..errors import ServiceError
from ..models import Document, Embedding, Knowledge, Paragraph, Posting

Ranked = list[tuple[str, float]]  # (paragraph_id, score) in final order


# ------------------------------------------------------------------ corpus reads
def _active_paragraph_filter(stmt: Any, knowledge_id: str) -> Any:
    """Restrict a statement over Paragraph to active paragraphs of active docs."""
    return (
        stmt.join(Document, Document.id == Paragraph.document_id)
        .where(
            Paragraph.knowledge_id == knowledge_id,
            Paragraph.is_active.is_(True),
            Document.is_active.is_(True),
            Document.knowledge_id == knowledge_id,
        )
    )


def _corpus_stats(session: Session, knowledge_id: str) -> tuple[int, float]:
    stmt = _active_paragraph_filter(
        select(func.count(Paragraph.id), func.avg(Paragraph.token_count)).select_from(Paragraph),
        knowledge_id,
    )
    count, average = session.execute(stmt).one()
    total = int(count or 0)
    if total == 0:
        return 0, 0.0
    # A corpus whose paragraphs are all empty still needs a positive length
    # for the length-normalisation denominator.
    return total, float(average) if average and average > 0 else 1.0


def _load_hits(session: Session, paragraph_ids: Sequence[str]) -> dict[str, SearchHit]:
    if not paragraph_ids:
        return {}
    rows = session.execute(
        select(
            Paragraph.id,
            Paragraph.document_id,
            Document.name,
            Paragraph.ordinal,
            Paragraph.heading_path,
            Paragraph.content,
        )
        .join(Document, Document.id == Paragraph.document_id)
        .where(Paragraph.id.in_(list(paragraph_ids)))
    ).all()
    return {
        row.id: SearchHit(
            chunk_id=row.id,
            doc_id=row.document_id,
            doc_title=row.name,
            ordinal=int(row.ordinal),
            heading_path=tuple(row.heading_path or []),
            content=row.content,
            score=0.0,
        )
        for row in rows
    }


# ------------------------------------------------------------------- lexical BM25
def keyword_ranking(
    session: Session,
    *,
    knowledge_id: str,
    query: str,
    limit: int,
    settings: Settings,
) -> Ranked:
    """BM25 over active paragraph postings inside one knowledge base."""
    if limit <= 0:
        return []
    terms = list(dict.fromkeys(tokenize(query)))
    if not terms:
        return []
    total, average_length = _corpus_stats(session, knowledge_id)
    if total == 0:
        return []

    rows = session.execute(
        _active_paragraph_filter(
            select(Posting.term, Posting.paragraph_id, Posting.tf, Paragraph.token_count)
            .select_from(Posting)
            .join(Paragraph, Paragraph.id == Posting.paragraph_id),
            knowledge_id,
        ).where(Posting.term.in_(terms))
    ).all()

    by_term: dict[str, list[Any]] = {}
    for row in rows:
        by_term.setdefault(row.term, []).append(row)

    scores: dict[str, float] = {}
    for term in terms:
        postings = by_term.get(term)
        if not postings:
            continue
        document_frequency = len(postings)
        idf = bm25_idf(total, document_frequency)
        if idf <= 0.0:
            continue
        for row in postings:
            contribution = bm25_term_score(
                int(row.tf),
                int(row.token_count),
                average_length,
                idf,
                k1=settings.bm25_k1,
                b=settings.bm25_b,
            )
            scores[row.paragraph_id] = scores.get(row.paragraph_id, 0.0) + contribution

    ranked = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
    return [(paragraph_id, score) for paragraph_id, score in ranked[:limit] if score > 0.0]


def embed_query(embedder: Embedder, query: str) -> list[float]:
    try:
        vector = embedder.embed_query(query)
    except EmbeddingError as exc:
        raise ServiceError(502, f"查询向量化失败：{exc}", "embedding_error") from exc
    except (TypeError, ValueError) as exc:
        raise ServiceError(502, f"向量化返回了无法解析的结果：{exc}", "embedding_error") from exc
    if not vector or not all(math.isfinite(float(value)) for value in vector):
        raise ServiceError(502, "向量化服务返回了空向量或非有限值", "embedding_error")
    try:
        # Stored vectors are L2-normalised at ingest time; normalize the query
        # too so dot(query, stored) is a true cosine similarity for every
        # provider (some embedders do not return unit-length vectors).
        return l2_normalize([float(value) for value in vector])
    except ValueError as exc:
        raise ServiceError(502, f"查询向量无效：{exc}", "embedding_error") from exc


# --------------------------------------------------------------------- dense KNN
def dense_ranking(
    session: Session,
    *,
    knowledge_id: str,
    query_vector: Sequence[float],
    model: str,
    limit: int,
) -> Ranked:
    """Exact cosine ranking (dot product of unit vectors) by brute-force scan."""
    if limit <= 0:
        return []
    rows = session.execute(
        _active_paragraph_filter(
            select(Embedding.paragraph_id, Embedding.model, Embedding.dim, Embedding.vector)
            .select_from(Embedding)
            .join(Paragraph, Paragraph.id == Embedding.paragraph_id),
            knowledge_id,
        ).where(
            Embedding.knowledge_id == knowledge_id,
            Embedding.model == model,
            Embedding.is_active.is_(True),
        )
    ).all()

    scores: list[tuple[str, float]] = []
    for row in rows:
        dimension = int(row.dim)
        if dimension != len(query_vector):
            raise ServiceError(
                409,
                f"向量维度不一致（{model}）：查询 {len(query_vector)} 维，索引 {dimension} 维",
                "embedding_dimension_mismatch",
            )
        try:
            stored = unpack_vector(row.vector, dimension)
        except ValueError as exc:
            raise ServiceError(500, "索引中的向量数据已损坏，请重新上传文档", "corrupted_embedding") from exc
        scores.append((row.paragraph_id, dot(query_vector, stored)))

    scores.sort(key=lambda pair: (-pair[1], pair[0]))
    return scores[:limit]


# ------------------------------------------------------------------------- search
def search(
    session: Session,
    *,
    knowledge_id: str,
    query: str,
    mode: str,
    top_k: int,
    settings: Settings,
    embedder: Embedder,
) -> tuple[list[SearchHit], dict[str, int]]:
    """Run ``keywords`` / ``embedding`` / ``blend`` retrieval for one KB.

    Returns ``(hits, candidate_counts)`` where ``hits`` carry ``scores`` and
    ``ranks`` diagnostics (``final`` is the returned 1-based rank).
    """
    knowledge = session.get(Knowledge, knowledge_id)
    if knowledge is None:
        raise ServiceError(404, f"知识库不存在：{knowledge_id}", "knowledge_not_found")
    if mode not in {"keywords", "embedding", "blend"}:
        raise ServiceError(422, f"不支持的检索模式：{mode}", "invalid_search_mode")

    if mode == "keywords":
        lexical = keyword_ranking(session, knowledge_id=knowledge_id, query=query, limit=top_k, settings=settings)
        hits = _assemble_single(session, lexical, lane="bm25", score_key="bm25")
        return hits, {"keywords": len(lexical)}

    # Both dense modes need stored vectors written by the same embedder name;
    # otherwise cosine scores across two different models would be meaningless.
    if knowledge.embedding_model != embedder.name:
        raise ServiceError(
            409,
            f"知识库「{knowledge.name}」的向量模型为 {knowledge.embedding_model}，"
            f"当前服务配置为 {embedder.name}；请使用相同模型或重新上传文档",
            "embedding_model_mismatch",
        )
    query_vector = embed_query(embedder, query)

    if mode == "embedding":
        dense = dense_ranking(
            session,
            knowledge_id=knowledge_id,
            query_vector=query_vector,
            model=embedder.name,
            limit=top_k,
        )
        hits = _assemble_single(session, dense, lane="dense", score_key="dense")
        return hits, {"embedding": len(dense)}

    pool = max(1, min(top_k * settings.candidate_factor, settings.candidate_cap))
    lexical = keyword_ranking(session, knowledge_id=knowledge_id, query=query, limit=pool, settings=settings)
    dense = dense_ranking(
        session, knowledge_id=knowledge_id, query_vector=query_vector, model=embedder.name, limit=pool
    )
    fused = reciprocal_rank_fusion(
        [[paragraph_id for paragraph_id, _ in lexical], [paragraph_id for paragraph_id, _ in dense]],
        k=settings.rrf_k,
    )
    counts = {"keywords": len(lexical), "embedding": len(dense), "fused": len(fused)}

    lexical_by_id = {paragraph_id: (rank, score) for rank, (paragraph_id, score) in enumerate(lexical, 1)}
    dense_by_id = {paragraph_id: (rank, score) for rank, (paragraph_id, score) in enumerate(dense, 1)}
    selected = list(fused.items())[:top_k]
    loaded = _load_hits(session, [paragraph_id for paragraph_id, _ in selected])
    hits: list[SearchHit] = []
    for paragraph_id, rrf_score in selected:
        hit = loaded.get(paragraph_id)
        if hit is None:  # deleted between ranking and loading (should not happen in one snapshot)
            continue
        hit.score = rrf_score
        hit.scores = {"rrf": rrf_score}
        hit.ranks = {}
        if paragraph_id in lexical_by_id:
            rank, score = lexical_by_id[paragraph_id]
            hit.scores["bm25"] = score
            hit.ranks["bm25"] = rank
        if paragraph_id in dense_by_id:
            rank, score = dense_by_id[paragraph_id]
            hit.scores["dense"] = score
            hit.ranks["dense"] = rank
        hit.ranks["final"] = len(hits) + 1
        hits.append(hit)
    return hits, counts


def hit_to_dict(hit: SearchHit) -> dict[str, Any]:
    """Serialise one ranked hit into the API's ``HitOut`` shape."""
    return {
        "paragraph_id": hit.chunk_id,
        "document_id": hit.doc_id,
        "document_name": hit.doc_title,
        "ordinal": hit.ordinal,
        "heading_path": list(hit.heading_path),
        "heading": hit.heading,
        "content": hit.content,
        "score": round(hit.score, 6),
        "scores": {key: round(value, 6) for key, value in hit.scores.items()},
        "ranks": dict(hit.ranks),
    }


def _assemble_single(session: Session, ranking: Ranked, *, lane: str, score_key: str) -> list[SearchHit]:
    loaded = _load_hits(session, [paragraph_id for paragraph_id, _ in ranking])
    hits: list[SearchHit] = []
    for rank, (paragraph_id, score) in enumerate(ranking, 1):
        hit = loaded.get(paragraph_id)
        if hit is None:
            continue
        hit.score = score
        hit.scores = {score_key: score}
        hit.ranks = {lane: rank, "final": len(hits) + 1}
        hits.append(hit)
    return hits
