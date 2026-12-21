"""Heading-aware Markdown splitter for retrieval.

MaxKB parses Markdown headings into a tree (``SplitModel``) and keeps the
parent heading chain in each paragraph's title. MiniKB implements that idea in
about a hundred lines: track the current heading stack, skip headings inside
fenced code blocks, then pack each section into bounded chunks.

This module returns text only. Stable ids, embedding and persistence belong to
``engine.py`` and ``store.py``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_SENTENCE_BREAK = re.compile(r"(?<=[。！？!?；;])")


@dataclass(frozen=True)
class ChunkDraft:
    heading_path: tuple[str, ...]
    content: str


def normalize_markdown(text: str) -> str:
    """Normalize line endings/BOM and drop NUL characters."""
    text = text.removeprefix("\ufeff")
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").strip()


def _closes_fence(line: str, fence: str) -> bool:
    marker = re.escape(fence[0])
    return re.match(rf"^ {{0,3}}{marker}{{{len(fence)},}}[ \t]*$", line) is not None


def _iter_sections(text: str):
    """Yield ``(heading_path, body)`` for each non-empty Markdown section."""
    heading_stack: list[tuple[int, str]] = []
    heading_path: tuple[str, ...] = ()
    buffer: list[str] = []
    active_fence: str | None = None

    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        if active_fence is not None:
            buffer.append(line)
            if _closes_fence(bare, active_fence):
                active_fence = None
            continue

        fence_match = _FENCE_OPEN.match(bare)
        if fence_match:
            active_fence = fence_match.group(1)
            buffer.append(line)
            continue

        heading_match = _ATX_HEADING.match(bare)
        if heading_match:
            body = "".join(buffer).strip()
            if body:
                yield heading_path, body
            buffer = []
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            heading_path = tuple(item for _, item in heading_stack)
            continue

        buffer.append(line)

    body = "".join(buffer).strip()
    if body:
        yield heading_path, body


def _split_block(block: str, max_chars: int) -> list[str]:
    """Split one paragraph/block into pieces no longer than ``max_chars``."""
    pieces: list[str] = []
    buffer = ""
    for raw_sentence in _SENTENCE_BREAK.split(block):
        sentence = raw_sentence.strip()
        if not sentence:
            continue
        if len(sentence) > max_chars:
            if buffer:
                pieces.append(buffer)
                buffer = ""
            pieces.extend(sentence[start : start + max_chars] for start in range(0, len(sentence), max_chars))
            continue
        if buffer and len(buffer) + len(sentence) > max_chars:
            pieces.append(buffer)
            buffer = sentence
        else:
            buffer += sentence
    if buffer:
        pieces.append(buffer)
    return pieces


def _chunk_body(body: str, max_chars: int) -> list[str]:
    """Greedily pack blocks, preferring paragraph and sentence boundaries."""
    chunks: list[str] = []
    current = ""
    blocks = [block.strip() for block in re.split(r"\n[ \t]*\n+", body) if block.strip()]
    for block in blocks:
        first_piece = True
        for piece in _split_block(block, max_chars):
            prefix = "\n\n" if first_piece and current else ""
            if current and len(current) + len(prefix) + len(piece) > max_chars:
                chunks.append(current)
                current = piece
            else:
                current += prefix + piece
            first_piece = False
    if current:
        chunks.append(current)
    return chunks


def split_markdown(text: str, *, max_chars: int = 360, min_chars: int = 4) -> list[ChunkDraft]:
    """Split Markdown into heading-aware chunks.

    - A chunk never crosses a heading boundary, so its heading path is exact.
    - A section longer than ``max_chars`` is packed by paragraph/sentence.
    - Chunks shorter than ``min_chars`` are ignored as non-substantive.
    """
    if max_chars < 32:
        raise ValueError("max_chars must be at least 32")
    if min_chars < 1:
        raise ValueError("min_chars must be positive")
    normalized = normalize_markdown(text)
    drafts: list[ChunkDraft] = []
    for heading_path, body in _iter_sections(normalized):
        for content in _chunk_body(body, max_chars):
            content = content.strip()
            if len(content) >= min_chars:
                drafts.append(ChunkDraft(heading_path=heading_path, content=content))
    return drafts


def first_heading(text: str) -> str | None:
    """Return the document's first ATX heading outside a fenced code block."""
    normalized = normalize_markdown(text)
    active_fence: str | None = None
    for line in normalized.splitlines():
        if active_fence is not None:
            if _closes_fence(line, active_fence):
                active_fence = None
            continue
        fence_match = _FENCE_OPEN.match(line)
        if fence_match:
            active_fence = fence_match.group(1)
            continue
        heading_match = _ATX_HEADING.match(line)
        if heading_match:
            return heading_match.group(2).strip()
    return None
