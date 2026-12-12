"""
Evidence & citation read endpoints (Phase 2, M2.3):
  - GET /api/v1/messages/{message_id}/citations
  - GET /api/v1/evidence/{evidence_id}
"""

from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from backend.app.core.security import AuthenticatedUser, get_current_user
from backend.app.db.client import get_user_db
from backend.app.evidence.store import get_evidence_item, get_message_citations
from backend.app.schemas.evidence import MessageCitationResponse, RetrievedItemResponse
from supabase import Client

router = APIRouter(tags=["Evidence"])


@router.get(
    "/messages/{message_id}/citations",
    response_model=List[MessageCitationResponse],
    summary="List ordered citations and evidence snapshots for a message",
)
def read_message_citations(
    message_id: UUID,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
):
    return get_message_citations(db, message_id=message_id)


@router.get(
    "/evidence/{evidence_id}",
    response_model=RetrievedItemResponse,
    summary="Get an immutable evidence snapshot by ID",
)
def read_evidence_item(
    evidence_id: UUID,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    db: Client = Depends(get_user_db),
):
    item = get_evidence_item(db, evidence_id=evidence_id)
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evidence item not found",
        )
    return item
