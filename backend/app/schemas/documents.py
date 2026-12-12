"""
Pydantic v2 schemas for Documents and Document Ingestion.
"""

from datetime import datetime
from typing import Any, Dict, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DocumentIngestRequest(BaseModel):
    """Payload for POST /api/v1/documents."""

    title: str = Field(..., min_length=1, max_length=500, description="Document title")
    content: str = Field(
        ..., min_length=1, description="Plaintext or Markdown document content"
    )
    external_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=500,
        description="Stable source identifier for idempotent updates",
    )
    source_id: str = Field(
        default="local_upload",
        min_length=1,
        max_length=100,
        description="Ingestion source identifier",
    )
    mime_type: str = Field(
        default="text/plain",
        min_length=1,
        max_length=255,
        description="Document MIME type",
    )
    storage_path: Optional[str] = Field(
        default=None, max_length=1000, description="Optional storage object path"
    )
    metadata: Dict[str, Any] = Field(
        default_factory=dict, description="Arbitrary document metadata"
    )


class DocumentResponse(BaseModel):
    """Metadata representation of a stored document matching public.documents."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    source_id: str
    external_id: str
    title: str
    mime_type: str
    content_hash: str
    storage_path: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class DocumentIngestResponse(BaseModel):
    """Result envelope returned by POST /api/v1/documents."""

    document: DocumentResponse
    status: Literal["created", "updated", "unchanged"]
    chunks_created: int = Field(..., ge=0)
    chunks_total: int = Field(..., ge=0)
    embedding_model: str
