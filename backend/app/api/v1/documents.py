"""
Document ingestion and listing router implementing Phase 2 /api/v1/documents endpoints.

All database access executes synchronously in FastAPI's AnyIO threadpool via
user-scoped Supabase Client (get_user_db), enforcing PostgreSQL RLS isolation.
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from backend.app.core.security import AuthenticatedUser, get_current_user
from backend.app.db.client import get_user_db
from backend.app.rag.embedding import EmbeddingClient, get_embedder
from backend.app.rag.ingestion import ingest_document
from backend.app.schemas.documents import (
    DocumentIngestRequest,
    DocumentIngestResponse,
    DocumentResponse,
)
from supabase import Client

router = APIRouter(prefix="/documents", tags=["Documents"])


@router.post(
    "",
    response_model=DocumentIngestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest document",
)
def ingest_document_endpoint(
    payload: DocumentIngestRequest,
    response: Response,
    current_user: AuthenticatedUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
    embedder: EmbeddingClient = Depends(get_embedder),
):
    try:
        result = ingest_document(
            db=db,
            user_id=current_user.user_id,
            embedder=embedder,
            title=payload.title,
            content=payload.content,
            external_id=payload.external_id,
            source_id=payload.source_id,
            mime_type=payload.mime_type,
            storage_path=payload.storage_path,
            metadata=payload.metadata,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None

    doc_res = (
        db.table("documents")
        .select("*")
        .eq("id", result.document_id)
        .execute()
    )
    if not doc_res.data:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch stored document record",
        )

    response.status_code = (
        status.HTTP_201_CREATED
        if result.status == "created"
        else status.HTTP_200_OK
    )

    return DocumentIngestResponse(
        document=doc_res.data[0],
        status=result.status,
        chunks_created=result.chunks_created,
        chunks_total=result.chunks_total,
        embedding_model=result.embedding_model,
    )


@router.get(
    "",
    response_model=List[DocumentResponse],
    summary="List user documents",
)
def list_documents(
    source_id: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: AuthenticatedUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
):
    query = db.table("documents").select("*")
    if source_id is not None:
        query = query.eq("source_id", source_id)
    res = (
        query.order("updated_at", desc=True)
        .range(offset, offset + limit - 1)
        .execute()
    )
    return res.data or []
