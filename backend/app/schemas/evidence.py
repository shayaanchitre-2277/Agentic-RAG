"""
Pydantic v2 schemas for immutable retrieved evidence snapshots and message citations.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RetrievedItemResponse(BaseModel):
    """Immutable snapshot row from public.retrieved_items."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    run_id: Optional[UUID] = None
    chunk_id: Optional[UUID] = None
    source_type: str
    external_id: str
    source_url: Optional[str] = None
    title: str
    content: str
    content_hash: str
    fetched_at: datetime
    source_updated_at: Optional[datetime] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    deleted_at: Optional[datetime] = None


class MessageCitationResponse(BaseModel):
    """Citation link joined with its immutable retrieved_items snapshot."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    message_id: UUID
    retrieved_item_id: UUID
    citation_number: int = Field(..., ge=1)
    claim_text: Optional[str] = None
    support_score: Optional[float] = None
    created_at: datetime
    evidence: RetrievedItemResponse
