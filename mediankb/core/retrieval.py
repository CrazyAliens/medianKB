"""Pure scoring math shared by keyword and dense retrieval.

Nothing here touches a database or the network, so the formulas can be tested
in isolation. SQL-backed ranking lives in ``mediankb.services.retrieval``.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Sequence


def l2_normalize(vector: Sequence[float]) -> list[float]:
    """Return a unit-length copy; rejects empty, non-finite and zero vectors."""
    values = [float(value) for value in vector]
    if not values:
        raise ValueError("vector must not be empty")
    if not all(math.isfinite(value) for value in values):
        raise ValueError("vector contains a non-finite value")
    norm = math.sqrt(math.fsum(value * value for value in values))
    if norm == 0.0:
        raise ValueError("vector must have a non-zero norm")
    return [value / norm for value in values]


def pack_vector(vector: Sequence[float]) -> bytes:
    """Pack a vector as little-endian float32 (what gets stored in SQLite)."""
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack_vector(blob: bytes, dim: int) -> tuple[float, ...]:
    if len(blob) != dim * 4:
        raise ValueError(f"expected {dim * 4} bytes for a {dim}-dim vector, got {len(blob)}")
    return struct.unpack(f"<{dim}f", blob)


def dot(left: Sequence[float], right: Sequence[float]) -> float:
    """Dot product of two unit vectors equals their cosine similarity."""
    if len(left) != len(right):
        raise ValueError(f"dimension mismatch: query={len(left)}, stored={len(right)}")
    return math.fsum(a * b for a, b in zip(left, right))


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right):
        raise ValueError(f"dimension mismatch: query={len(left)}, stored={len(right)}")
    left_norm = math.sqrt(math.fsum(value * value for value in left))
    right_norm = math.sqrt(math.fsum(value * value for value in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return math.fsum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)


def bm25_idf(document_count: int, document_frequency: int) -> float:
    """Lucene-style BM25 IDF, always positive so common terms still contribute."""
    if document_count <= 0 or document_frequency < 0:
        return 0.0
    return math.log(1.0 + (document_count - document_frequency + 0.5) / (document_frequency + 0.5))


def bm25_term_score(
    tf: int,
    doc_length: int,
    avg_doc_length: float,
    idf: float,
    *,
    k1: float = 1.5,
    b: float = 0.75,
) -> float:
    """Robertson/Okatani BM25 term contribution with length normalization."""
    if tf <= 0 or idf == 0.0 or avg_doc_length <= 0.0:
        return 0.0
    denominator = tf + k1 * (1.0 - b + b * doc_length / avg_doc_length)
    if denominator <= 0.0:
        return 0.0
    return idf * tf * (k1 + 1.0) / denominator
