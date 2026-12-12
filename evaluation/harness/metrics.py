"""
Pure, hand-verifiable retrieval metrics and span/key-phrase gold matching (Phase 2, M2.4).
"""

from __future__ import annotations

import math
from typing import Any, Sequence


def _normalize_text(text: str) -> str:
    return " ".join(text.lower().split())


def chunk_matches_gold(
    chunk_external_id: str,
    chunk_content: str,
    gold_items: Sequence[dict[str, Any]],
) -> set[int]:
    """
    Return the 0-based indices of ``gold_items`` satisfied by a retrieved chunk.

    Matches by ``external_id`` equality and case-insensitive normalized ``key_phrase``
    containment so re-chunking never breaks evaluation.
    """
    if not gold_items:
        return set()

    norm_content = _normalize_text(chunk_content)
    matched: set[int] = set()

    for idx, item in enumerate(gold_items):
        if chunk_external_id != item.get("external_id"):
            continue
        phrase = _normalize_text(str(item.get("key_phrase", "")))
        if phrase and phrase in norm_content:
            matched.add(idx)

    return matched


def _chunk_match_sets(
    retrieved_chunks: Sequence[tuple[str, str]],
    gold_items: Sequence[dict[str, Any]],
) -> list[set[int]]:
    return [
        chunk_matches_gold(ext_id, content, gold_items)
        for ext_id, content in retrieved_chunks
    ]


def precision_at_k(
    retrieved_chunks: Sequence[tuple[str, str]],
    gold_items: Sequence[dict[str, Any]],
    k: int,
) -> float:
    """Fraction of top-k retrieved chunks that match at least one gold evidence item."""
    if k <= 0 or not gold_items:
        return 0.0

    top_k = retrieved_chunks[:k]
    if not top_k:
        return 0.0

    relevant = sum(
        1 for match_set in _chunk_match_sets(top_k, gold_items) if match_set
    )
    return relevant / float(k)


def recall_at_k(
    retrieved_chunks: Sequence[tuple[str, str]],
    gold_items: Sequence[dict[str, Any]],
    k: int,
) -> float:
    """Fraction of unique gold evidence items covered within the top-k retrieved chunks."""
    if k <= 0 or not gold_items:
        return 0.0

    covered: set[int] = set()
    for match_set in _chunk_match_sets(retrieved_chunks[:k], gold_items):
        covered.update(match_set)
    return len(covered) / float(len(gold_items))


def reciprocal_rank(
    retrieved_chunks: Sequence[tuple[str, str]],
    gold_items: Sequence[dict[str, Any]],
) -> float:
    """Reciprocal rank (1 / rank) of the first relevant chunk, or 0.0 if none match."""
    if not gold_items or not retrieved_chunks:
        return 0.0

    for rank, match_set in enumerate(_chunk_match_sets(retrieved_chunks, gold_items), start=1):
        if match_set:
            return 1.0 / float(rank)
    return 0.0


def ndcg_at_k(
    retrieved_chunks: Sequence[tuple[str, str]],
    gold_items: Sequence[dict[str, Any]],
    k: int,
) -> float:
    """Normalized Discounted Cumulative Gain (binary relevance) at cutoff k."""
    if k <= 0 or not gold_items or not retrieved_chunks:
        return 0.0

    top_k = retrieved_chunks[:k]
    dcg = 0.0
    for rank, match_set in enumerate(_chunk_match_sets(top_k, gold_items), start=1):
        if match_set:
            dcg += 1.0 / math.log2(rank + 1)

    ideal_hits = min(k, len(gold_items))
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    if idcg <= 0.0:
        return 0.0
    return dcg / idcg
