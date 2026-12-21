"""Rank fusion helpers kept independent from storage and embedding providers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[str]],
    *,
    k: int = 60,
    weights: Sequence[float] | None = None,
) -> dict[str, float]:
    """Fuse ranked id lists with ``sum(weight / (k + rank))``.

    Rank is 1-based. Duplicate ids inside one ranking are counted once, at
    their first occurrence. Ties are deterministic by chunk id.
    """
    if k < 0:
        raise ValueError("k must be non-negative")
    if weights is not None and len(weights) != len(rankings):
        raise ValueError("weights must have one value per ranking")
    fused: dict[str, float] = {}
    for index, ranking in enumerate(rankings):
        weight = 1.0 if weights is None else float(weights[index])
        if weight < 0:
            raise ValueError("weights must be non-negative")
        seen: set[str] = set()
        rank = 0
        for item in ranking:
            if item in seen:
                continue
            seen.add(item)
            rank += 1
            fused[item] = fused.get(item, 0.0) + weight / (k + rank)
    return dict(sorted(fused.items(), key=lambda pair: (-pair[1], pair[0])))


def first_match_rank(ranking: Sequence[str], relevant: Mapping[str, bool]) -> int | None:
    """Return the 1-based rank of the first relevant id."""
    for rank, item in enumerate(ranking, 1):
        if relevant.get(item, False):
            return rank
    return None
