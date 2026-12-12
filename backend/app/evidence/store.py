"""
User-scoped immutable evidence snapshot & citation link store (Phase 2, M2.3).

All reads and writes execute through the caller's user-scoped Supabase Client
so PostgreSQL RLS (append-only SELECT + INSERT) is strictly enforced.
"""

from __future__ import annotations

from typing import Any, Optional
from uuid import UUID

from backend.app.rag.chunking import sha256_hash
from backend.app.schemas.evidence import MessageCitationResponse, RetrievedItemResponse
from backend.app.schemas.retrieval import RetrievedChunk
from supabase import Client


def persist_evidence_for_message(
    db: Client,
    *,
    user_id: UUID | str,
    run_id: Optional[UUID | str],
    message_id: UUID | str,
    cited_chunks: dict[int, RetrievedChunk],
) -> list[MessageCitationResponse]:
    """
    Persist immutable ``retrieved_items`` snapshots and ``evidence_links`` for a message.

    Returns ordered ``MessageCitationResponse`` objects sorted by ``citation_number``.
    """
    if not cited_chunks:
        return []

    user_id_str = str(user_id)
    run_id_str = str(run_id) if run_id is not None else None
    message_id_str = str(message_id)

    citations: list[MessageCitationResponse] = []
    for citation_number in sorted(cited_chunks.keys()):
        chunk = cited_chunks[citation_number]
        snapshot_metadata: dict[str, Any] = {
            **chunk.metadata,
            "source_id": chunk.source_id,
            "document_id": str(chunk.document_id),
            "chunk_index": chunk.chunk_index,
        }
        item_payload: dict[str, Any] = {
            "user_id": user_id_str,
            "run_id": run_id_str,
            "chunk_id": str(chunk.chunk_id),
            "source_type": "document",
            "external_id": chunk.external_id,
            "source_url": None,
            "title": chunk.title,
            "content": chunk.content,
            "content_hash": sha256_hash(chunk.content),
            "metadata": snapshot_metadata,
        }
        item_res = db.table("retrieved_items").insert(item_payload).execute()
        if not item_res.data:
            raise RuntimeError(
                f"Failed to persist retrieved_item snapshot for citation [{citation_number}]."
            )
        item_row = item_res.data[0]

        link_payload: dict[str, Any] = {
            "user_id": user_id_str,
            "message_id": message_id_str,
            "retrieved_item_id": item_row["id"],
            "citation_number": citation_number,
        }
        link_res = db.table("evidence_links").insert(link_payload).execute()
        if not link_res.data:
            raise RuntimeError(
                f"Failed to persist evidence_link for citation [{citation_number}]."
            )
        link_row = link_res.data[0]

        citations.append(
            MessageCitationResponse(
                id=link_row["id"],
                message_id=link_row["message_id"],
                retrieved_item_id=link_row["retrieved_item_id"],
                citation_number=link_row["citation_number"],
                claim_text=link_row.get("claim_text"),
                support_score=link_row.get("support_score"),
                created_at=link_row["created_at"],
                evidence=RetrievedItemResponse.model_validate(item_row),
            )
        )

    return citations


def get_message_citations(
    db: Client,
    *,
    message_id: UUID | str,
) -> list[MessageCitationResponse]:
    """Fetch ordered citations and their immutable evidence snapshots for a message."""
    link_res = (
        db.table("evidence_links")
        .select("*")
        .eq("message_id", str(message_id))
        .order("citation_number", desc=False)
        .execute()
    )
    links = link_res.data or []
    if not links:
        return []

    item_ids = [str(link["retrieved_item_id"]) for link in links]
    items_res = (
        db.table("retrieved_items")
        .select("*")
        .in_("id", item_ids)
        .execute()
    )
    items_by_id = {str(item["id"]): item for item in (items_res.data or [])}

    results: list[MessageCitationResponse] = []
    for link in links:
        item_row = items_by_id.get(str(link["retrieved_item_id"]))
        if item_row is None:
            continue
        results.append(
            MessageCitationResponse(
                id=link["id"],
                message_id=link["message_id"],
                retrieved_item_id=link["retrieved_item_id"],
                citation_number=link["citation_number"],
                claim_text=link.get("claim_text"),
                support_score=link.get("support_score"),
                created_at=link["created_at"],
                evidence=RetrievedItemResponse.model_validate(item_row),
            )
        )
    return results


def get_evidence_item(
    db: Client,
    *,
    evidence_id: UUID | str,
) -> Optional[RetrievedItemResponse]:
    """Fetch a single immutable retrieved_items snapshot by ID under RLS."""
    res = (
        db.table("retrieved_items")
        .select("*")
        .eq("id", str(evidence_id))
        .execute()
    )
    if not res.data:
        return None
    return RetrievedItemResponse.model_validate(res.data[0])
