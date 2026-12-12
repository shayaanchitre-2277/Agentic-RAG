"""
Hybrid retrieval service and pure-Python Reciprocal Rank Fusion (RRF) helper.

All database calls execute through the caller's user-scoped Supabase Client under
PostgreSQL RLS (SECURITY INVOKER RPCs). Zero service-role keys are ever used.
"""

from __future__ import annotations

from typing import Any, Optional
from uuid import UUID

from backend.app.rag.embedding import EmbeddingClient
from backend.app.rag.ingestion import format_vector
from backend.app.rag.rerank import Reranker
from backend.app.schemas.retrieval import RetrievalStrategy, RetrievedChunk
from supabase import Client


def compute_rrf_scores(
    dense_ids: list[str],
    keyword_ids: list[str],
    rrf_k: int = 60,
) -> dict[str, float]:
    """
    Compute Reciprocal Rank Fusion (RRF) scores matching SQL ``search_chunks_hybrid``.

    For each list, 1-based rank ``r`` contributes ``1.0 / (rrf_k + r)``.
    Duplicate IDs within a single ranked list keep their highest (earliest) rank.
    """
    if rrf_k <= 0:
        raise ValueError(f"rrf_k must be positive, got {rrf_k}")

    scores: dict[str, float] = {}
    seen_dense: set[str] = set()
    for rank, item_id in enumerate(dense_ids, start=1):
        if item_id in seen_dense:
            continue
        seen_dense.add(item_id)
        scores[item_id] = scores.get(item_id, 0.0) + (1.0 / (rrf_k + rank))

    seen_keyword: set[str] = set()
    for rank, item_id in enumerate(keyword_ids, start=1):
        if item_id in seen_keyword:
            continue
        seen_keyword.add(item_id)
        scores[item_id] = scores.get(item_id, 0.0) + (1.0 / (rrf_k + rank))

    return scores


class RetrievalService:
    """User-scoped retrieval orchestrator supporting dense, keyword, hybrid, and hybrid_rerank."""

    def __init__(
        self,
        db: Client,
        embedder: EmbeddingClient,
        reranker: Reranker,
        *,
        rrf_k: int = 60,
    ) -> None:
        self.db = db
        self.embedder = embedder
        self.reranker = reranker
        self.rrf_k = rrf_k

    def _embed_query(self, query: str) -> str:
        vectors = self.embedder.embed_texts([query])
        if not vectors:
            raise RuntimeError("Embedder returned no vectors for query.")
        return format_vector(vectors[0])

    @staticmethod
    def _normalize_doc_ids(document_ids: Optional[list[UUID]]) -> Optional[list[str]]:
        if not document_ids:
            return None
        return [str(doc_id) for doc_id in document_ids]

    @staticmethod
    def _rows_to_chunks(rows: list[dict[str, Any]]) -> list[RetrievedChunk]:
        chunks: list[RetrievedChunk] = []
        for row in rows:
            chunks.append(
                RetrievedChunk(
                    chunk_id=row["chunk_id"],
                    document_id=row["document_id"],
                    source_id=row["source_id"],
                    external_id=row["external_id"],
                    title=row["title"],
                    chunk_index=row["chunk_index"],
                    content=row["content"],
                    metadata=row.get("metadata") or {},
                    dense_score=float(row.get("dense_score") or 0.0),
                    keyword_score=float(row.get("keyword_score") or 0.0),
                    rrf_score=float(row.get("rrf_score") or 0.0),
                    rerank_score=row.get("rerank_score"),
                )
            )
        return chunks

    def search(
        self,
        query: str,
        *,
        strategy: RetrievalStrategy = "hybrid",
        top_k: int = 10,
        source_id: Optional[str] = None,
        document_ids: Optional[list[UUID]] = None,
    ) -> list[RetrievedChunk]:
        clean_query = query.strip()
        if not clean_query:
            raise ValueError("Query must not be empty or whitespace-only.")
        if top_k <= 0:
            raise ValueError("top_k must be positive.")

        doc_id_strs = self._normalize_doc_ids(document_ids)

        if strategy == "dense":
            query_vec = self._embed_query(clean_query)
            res = self.db.rpc(
                "search_chunks_dense",
                {
                    "query_embedding": query_vec,
                    "match_count": top_k,
                    "filter_source_id": source_id,
                    "filter_document_ids": doc_id_strs,
                },
            ).execute()
            return self._rows_to_chunks(res.data or [])

        if strategy == "keyword":
            res = self.db.rpc(
                "search_chunks_keyword",
                {
                    "query_text": clean_query,
                    "match_count": top_k,
                    "filter_source_id": source_id,
                    "filter_document_ids": doc_id_strs,
                },
            ).execute()
            return self._rows_to_chunks(res.data or [])

        if strategy == "hybrid":
            query_vec = self._embed_query(clean_query)
            res = self.db.rpc(
                "search_chunks_hybrid",
                {
                    "query_text": clean_query,
                    "query_embedding": query_vec,
                    "match_count": top_k,
                    "rrf_k": self.rrf_k,
                    "filter_source_id": source_id,
                    "filter_document_ids": doc_id_strs,
                },
            ).execute()
            return self._rows_to_chunks(res.data or [])

        if strategy == "hybrid_rerank":
            query_vec = self._embed_query(clean_query)
            candidate_count = max(top_k * 3, 20)
            res = self.db.rpc(
                "search_chunks_hybrid",
                {
                    "query_text": clean_query,
                    "query_embedding": query_vec,
                    "match_count": candidate_count,
                    "rrf_k": self.rrf_k,
                    "filter_source_id": source_id,
                    "filter_document_ids": doc_id_strs,
                },
            ).execute()
            candidates = self._rows_to_chunks(res.data or [])
            return self.reranker.rerank(clean_query, candidates, top_k=top_k)

        raise ValueError(f"Unsupported retrieval strategy: '{strategy}'")
