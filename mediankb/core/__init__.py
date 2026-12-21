"""Retrieval algorithms shared by indexing and search.

Everything here is pure standard library: the FastAPI layer depends on these
modules, never the other way round.
"""

from .context import NO_EVIDENCE_ANSWER, build_context, build_evidence, build_prompt
from .embeddings import (
    Embedder,
    EmbeddingError,
    GeminiEmbedder,
    OpenAIMultimodalEmbedder,
    create_embedder,
)
from .fusion import first_match_rank, reciprocal_rank_fusion
from .models import Chunk, SearchHit
from .providers import (
    MODEL_CATEGORIES,
    AnthropicChat,
    GeminiChat,
    LLMClient,
    LLMError,
    OpenAICompatibleChat,
    PROVIDERS,
    ProviderInfo,
    create_llm,
    embed_backend_for,
    embed_style_for,
    provider_info,
    public_provider,
)
from .retrieval import (
    bm25_idf,
    bm25_term_score,
    cosine_similarity,
    dot,
    l2_normalize,
    pack_vector,
    unpack_vector,
)
from .splitter import ChunkDraft, first_heading, normalize_markdown, split_markdown
from .tokenizer import tokenize

__all__ = [
    "Chunk",
    "ChunkDraft",
    "Embedder",
    "EmbeddingError",
    "GeminiEmbedder",
    "OpenAIMultimodalEmbedder",
    "NO_EVIDENCE_ANSWER",
    "AnthropicChat",
    "GeminiChat",
    "LLMClient",
    "LLMError",
    "MODEL_CATEGORIES",
    "OpenAICompatibleChat",
    "PROVIDERS",
    "ProviderInfo",
    "SearchHit",
    "bm25_idf",
    "bm25_term_score",
    "build_context",
    "build_evidence",
    "build_prompt",
    "cosine_similarity",
    "create_llm",
    "create_embedder",
    "dot",
    "embed_backend_for",
    "embed_style_for",
    "first_heading",
    "first_match_rank",
    "l2_normalize",
    "normalize_markdown",
    "pack_vector",
    "provider_info",
    "public_provider",
    "reciprocal_rank_fusion",
    "split_markdown",
    "tokenize",
    "unpack_vector",
]
