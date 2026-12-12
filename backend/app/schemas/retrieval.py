"""
Pydantic v2 schemas for Hybrid Retrieval and Reranking (Phase 2, M2.2).
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

RetrievalStrategy = Literal["dense", "keyword", "hybrid", "hybrid_rerank"]


class RetrievalSearchRequest(BaseModel):
    """Payload for POST /api/v1/retrieval/search."""

    query: str = Field(..., min_length=1, max_length=2000, description="User search query")
    strategy: RetrievalStrategy = Field(
        default="hybrid",
        description="Retrieval strategy: dense, keyword, hybrid, or hybrid_rerank",
    )
    top_k: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Maximum number of ranked chunks to return",
    )
    source_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Optional filter restricting results to a specific document source_id",
    )
    document_ids: Optional[List[UUID]] = Field(
        default=None,
        description="Optional filter restricting results to specific document UUIDs",
    )

    @field_validator("query")
    @classmethod
    def _strip_non_empty_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Query must not be empty or whitespace-only.")
        return cleaned


class RetrievedChunk(BaseModel):
    """A single retrieved chunk with dense, keyword, RRF, and optional rerank scores."""

    model_config = ConfigDict(from_attributes=True)

    chunk_id: UUID
    document_id: UUID
    source_id: str
    external_id: str
    title: str
    chunk_index: int = Field(..., ge=0)
    content: str
    metadata: Dict[str, Any] = Field(default_factory=dict)
    dense_score: float = 0.0
    keyword_score: float = 0.0
    rrf_score: float = 0.0
    rerank_score: Optional[float] = None


class RetrievalSearchResponse(BaseModel):
    """Response envelope for POST /api/v1/retrieval/search."""

    query: str
    strategy: RetrievalStrategy
    total_results: int = Field(..., ge=0)
    results: List[RetrievedChunk]
