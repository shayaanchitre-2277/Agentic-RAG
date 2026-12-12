"""
Hybrid retrieval API router implementing POST /api/v1/retrieval/search.

All queries run synchronously in FastAPI's AnyIO threadpool through the caller's
user-scoped Supabase Client (get_user_db) under PostgreSQL RLS.
"""

from fastapi import APIRouter, Depends, HTTPException, status

from backend.app.core.security import AuthenticatedUser, get_current_user
from backend.app.db.client import get_user_db
from backend.app.rag.embedding import EmbeddingClient, get_embedder
from backend.app.rag.rerank import Reranker, get_reranker
from backend.app.rag.retrieval import RetrievalService
from backend.app.schemas.retrieval import RetrievalSearchRequest, RetrievalSearchResponse
from supabase import Client

router = APIRouter(prefix="/retrieval", tags=["Retrieval"])


@router.post(
    "/search",
    response_model=RetrievalSearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Search ingested document chunks via dense, keyword, hybrid, or hybrid_rerank",
)
def search_retrieval(
    payload: RetrievalSearchRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
    embedder: EmbeddingClient = Depends(get_embedder),
    reranker: Reranker = Depends(get_reranker),
):
    service = RetrievalService(db=db, embedder=embedder, reranker=reranker)
    try:
        results = service.search(
            payload.query,
            strategy=payload.strategy,
            top_k=payload.top_k,
            source_id=payload.source_id,
            document_ids=payload.document_ids,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None

    return RetrievalSearchResponse(
        query=payload.query,
        strategy=payload.strategy,
        total_results=len(results),
        results=results,
    )
