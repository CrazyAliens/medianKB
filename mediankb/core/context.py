"""Turn ranked hits into numbered, traceable evidence blocks and a prompt."""

from __future__ import annotations

from collections.abc import Sequence

from .models import SearchHit

NO_EVIDENCE_ANSWER = "知识库中没有检索到足以回答该问题的依据。"


def build_evidence(
    hits: Sequence[SearchHit],
    *,
    max_chars: int = 3000,
    max_chunks: int = 5,
) -> list[tuple[int, str]]:
    """Render numbered evidence blocks within a hard character budget.

    Returns ``(hit_index, block)`` pairs. Each block starts with
    ``[n] doc title > heading`` followed by the paragraph body. When the next
    block would not fit, rendering stops; a trailing block is cut with an
    ellipsis so the budget is never exceeded. ``hit_index`` points back into
    ``hits`` so callers can cite exactly what the model was shown.
    """
    if max_chars <= 0 or max_chunks <= 0:
        return []
    blocks: list[tuple[int, str]] = []
    remaining = max_chars
    for index, hit in enumerate(list(hits)[:max_chunks]):
        number = len(blocks) + 1
        display_heading = hit.display_heading
        if display_heading and display_heading != hit.doc_title:
            header = f"[{number}] {hit.doc_title} > {display_heading}"
        else:
            header = f"[{number}] {hit.doc_title}"
        separator = 2 if blocks else 0
        available = remaining - separator - len(header) - 1
        if available <= 0:
            break
        body = hit.content
        if len(body) > available:
            body = body[: max(0, available - 1)].rstrip() + "…"
        block = f"{header}\n{body}"
        blocks.append((index, block))
        remaining -= separator + len(block)
    return blocks


def build_context(
    hits: Sequence[SearchHit],
    *,
    max_chars: int = 3000,
    max_chunks: int = 5,
) -> str:
    """Join :func:`build_evidence` blocks into one prompt-ready string."""
    return "\n\n".join(block for _, block in build_evidence(hits, max_chars=max_chars, max_chunks=max_chunks))


def build_prompt(
    question: str,
    hits: Sequence[SearchHit],
    *,
    max_chars: int = 3000,
    max_chunks: int = 5,
) -> str:
    """Return a grounded prompt; answer generation is left to the LLM client."""
    evidence = build_context(hits, max_chars=max_chars, max_chunks=max_chunks)
    if not evidence:
        return f"没有检索到可用资料。请直接说明当前知识库中没有依据，不要猜测。\n\n问题：{question}"
    return (
        "你是知识库问答助手。只依据下面的资料回答，并在相应句子后标注引用编号，例如 [1]。"
        "如果资料不足，明确说明“知识库中没有足够依据”，不要使用外部知识补全。\n\n"
        f"【资料】\n{evidence}\n\n"
        f"【问题】\n{question}"
    )
