"""Data objects shared by the splitter, store and retrieval engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Chunk:
    """A citation-sized unit inside one Markdown section."""

    id: str
    doc_id: str
    ordinal: int
    heading_path: tuple[str, ...]
    content: str

    @property
    def heading(self) -> str:
        return " > ".join(self.heading_path)

    def embedding_text(self) -> str:
        """Prefix the local heading trail so short chunks remain retrievable."""
        if not self.heading_path:
            return self.content
        return f"{' / '.join(self.heading_path)}\n{self.content}"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["heading"] = self.heading
        return data


@dataclass
class SearchHit:
    """A ranked chunk plus score details. ``scores`` and ``ranks`` are diagnostic."""

    chunk_id: str
    doc_id: str
    doc_title: str
    ordinal: int
    heading_path: tuple[str, ...]
    content: str
    score: float
    scores: dict[str, float] = field(default_factory=dict)
    ranks: dict[str, int] = field(default_factory=dict)

    @property
    def heading(self) -> str:
        return " > ".join(self.heading_path)

    @property
    def display_heading(self) -> str:
        """Heading trail without repeating the document title in UI output."""
        if self.heading_path and self.heading_path[0] == self.doc_title:
            return " > ".join(self.heading_path[1:])
        return self.heading

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.ranks.get("final"),
            "chunk_id": self.chunk_id,
            "doc_id": self.doc_id,
            "doc_title": self.doc_title,
            "ordinal": self.ordinal,
            "heading_path": list(self.heading_path),
            "heading": self.heading,
            "content": self.content,
            "score": round(self.score, 6),
            "scores": {key: round(value, 6) for key, value in self.scores.items()},
            "ranks": dict(self.ranks),
        }
