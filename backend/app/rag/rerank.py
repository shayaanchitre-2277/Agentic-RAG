"""
Reranker abstraction, deterministic offline FakeReranker, lazy CrossEncoderReranker,
and configuration-driven factory (Phase 2, M2.2).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from backend.app.core.config import settings
from backend.app.schemas.retrieval import RetrievedChunk

_TERM_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def _tokenize_terms(text: str) -> set[str]:
    return set(_TERM_RE.findall(text.lower()))


@runtime_checkable
class Reranker(Protocol):
    """Protocol for second-stage candidate rerankers."""

    model_name: str

    def rerank(
        self,
        query: str,
        candidates: list[RetrievedChunk],
        top_k: int,
    ) -> list[RetrievedChunk]:
        """Score and sort candidates for query, returning at most top_k items."""
        ...


class FakeReranker:
    """
    Deterministic zero-cost offline reranker using lexical term overlap + exact phrase/key
    boosts, breaking ties with prior hybrid/dense/keyword score.
    """

    def __init__(self, model_name: str = "fake-cross-encoder") -> None:
        self.model_name = model_name

    def rerank(
        self,
        query: str,
        candidates: list[RetrievedChunk],
        top_k: int,
    ) -> list[RetrievedChunk]:
        if not candidates or top_k <= 0:
            return []

        query_clean = query.strip().lower()
        query_terms = _tokenize_terms(query_clean)
        scored: list[tuple[float, float, RetrievedChunk]] = []

        for candidate in candidates:
            haystack = f"{candidate.title} {candidate.external_id} {candidate.content}".lower()
            doc_terms = _tokenize_terms(haystack)
            if query_terms:
                overlap_ratio = len(query_terms & doc_terms) / len(query_terms)
            else:
                overlap_ratio = 0.0

            phrase_bonus = 0.25 if query_clean and query_clean in haystack else 0.0
            prior_score = max(
                float(candidate.rrf_score),
                float(candidate.dense_score),
                float(candidate.keyword_score),
            )
            rerank_score = round(overlap_ratio + phrase_bonus + (0.1 * prior_score), 8)

            scored.append(
                (
                    rerank_score,
                    prior_score,
                    candidate.model_copy(update={"rerank_score": rerank_score}),
                )
            )

        scored.sort(
            key=lambda item: (item[0], item[1], -item[2].chunk_index),
            reverse=True,
        )
        return [item[2] for item in scored[:top_k]]


class CrossEncoderReranker:
    """
    Lazy-loaded SentenceTransformers CrossEncoder reranker
    (default: cross-encoder/ms-marco-MiniLM-L-6-v2).

    Routes Hugging Face, PyTorch, and SentenceTransformers cache directories to
    ``cache_dir`` (E:\\Agentic Rag\\.cache) before importing ``sentence_transformers``.
    """

    def __init__(
        self,
        model_name: str = settings.RERANKER_MODEL,
        cache_dir: str = settings.HF_CACHE_DIR,
    ) -> None:
        self.model_name = model_name
        self.cache_dir = cache_dir
        self._model: Any = None

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model

        cache_path = Path(self.cache_dir)
        cache_path.mkdir(parents=True, exist_ok=True)
        resolved_cache = str(cache_path)

        os.environ["HF_HOME"] = resolved_cache
        os.environ["TORCH_HOME"] = resolved_cache
        os.environ["SENTENCE_TRANSFORMERS_HOME"] = resolved_cache

        from sentence_transformers import CrossEncoder

        self._model = CrossEncoder(self.model_name)
        return self._model

    def rerank(
        self,
        query: str,
        candidates: list[RetrievedChunk],
        top_k: int,
    ) -> list[RetrievedChunk]:
        if not candidates or top_k <= 0:
            return []

        model = self._load_model()
        pairs = [(query, c.content) for c in candidates]
        raw_scores = model.predict(pairs)

        scored: list[tuple[float, RetrievedChunk]] = []
        for candidate, raw_score in zip(candidates, raw_scores):
            score_val = float(raw_score)
            scored.append(
                (score_val, candidate.model_copy(update={"rerank_score": score_val}))
            )

        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:top_k]]


def get_reranker() -> Reranker:
    """Factory returning the configured Reranker based on settings.RERANKER_PROVIDER."""
    provider = settings.RERANKER_PROVIDER.lower().strip()
    if provider == "fake":
        return FakeReranker()
    if provider in {"cross_encoder", "local"}:
        return CrossEncoderReranker(
            model_name=settings.RERANKER_MODEL,
            cache_dir=settings.HF_CACHE_DIR,
        )
    raise ValueError(
        f"Unsupported RERANKER_PROVIDER: '{provider}'. "
        "Supported: 'fake', 'cross_encoder'"
    )
