"""
System A: Conventional single-pass cited RAG pipeline (Phase 2, M2.3).

Flow:
  1. Retrieve top-k chunks via RetrievalService (default: hybrid_rerank).
  2. Assemble delimited untrusted-data context with 1-based [n] IDs.
  3. Generate answer via LLMClient.
  4. Validate all inline [n] citations strictly against retrieved IDs.
  5. Persist immutable retrieved_items snapshots and evidence_links (when message_id given).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
from uuid import UUID

from backend.app.evidence.citations import validate_citations
from backend.app.evidence.store import persist_evidence_for_message
from backend.app.llm.base import LLMClient, LLMMessage, LLMRequest, LLMResult
from backend.app.rag.context import assemble_delimited_context
from backend.app.rag.embedding import EmbeddingClient
from backend.app.rag.rerank import Reranker
from backend.app.rag.retrieval import RetrievalService
from backend.app.schemas.evidence import MessageCitationResponse
from backend.app.schemas.retrieval import RetrievalStrategy, RetrievedChunk
from supabase import Client


@dataclass
class SystemAResult:
    """Output envelope returned by SystemAPipeline.run."""

    answer: str
    llm_result: LLMResult
    retrieved_chunks: list[RetrievedChunk]
    cited_chunks: dict[int, RetrievedChunk] = field(default_factory=dict)
    citations: list[MessageCitationResponse] = field(default_factory=list)


class SystemAPipeline:
    """One-pass hybrid retrieval + delimited context + strict citation validation."""

    def __init__(
        self,
        db: Client,
        llm: LLMClient,
        embedder: EmbeddingClient,
        reranker: Reranker,
        *,
        top_k: int = 5,
        strategy: RetrievalStrategy = "hybrid_rerank",
    ) -> None:
        self.db = db
        self.llm = llm
        self.retrieval = RetrievalService(db=db, embedder=embedder, reranker=reranker)
        self.top_k = top_k
        self.strategy = strategy

    def persist_citations(
        self,
        *,
        user_id: UUID | str,
        run_id: Optional[UUID | str],
        message_id: UUID | str,
        cited_chunks: dict[int, RetrievedChunk],
    ) -> list[MessageCitationResponse]:
        """Persist immutable evidence snapshots and links for an assistant message."""
        return persist_evidence_for_message(
            self.db,
            user_id=user_id,
            run_id=run_id,
            message_id=message_id,
            cited_chunks=cited_chunks,
        )

    async def run(
        self,
        *,
        query: str,
        user_id: UUID | str,
        conversation_id: Optional[UUID | str] = None,
        history: Optional[list[LLMMessage]] = None,
        run_id: Optional[UUID | str] = None,
        assistant_message_id: Optional[UUID | str] = None,
        source_id: Optional[str] = None,
        document_ids: Optional[list[UUID]] = None,
    ) -> SystemAResult:
        chunks = self.retrieval.search(
            query,
            strategy=self.strategy,
            top_k=self.top_k,
            source_id=source_id,
            document_ids=document_ids,
        )

        context_text, id_map = assemble_delimited_context(chunks)

        prompt_messages: list[LLMMessage] = []
        if context_text:
            prompt_messages.append(LLMMessage(role="system", content=context_text))

        if history:
            prompt_messages.extend(history)
        else:
            prompt_messages.append(LLMMessage(role="user", content=query))

        llm_request = LLMRequest(
            messages=prompt_messages,
            role_name="assistant",
            user_id=str(user_id),
            session_id=str(conversation_id) if conversation_id is not None else None,
        )
        llm_result = await self.llm.generate(llm_request)

        validation = validate_citations(llm_result.content, id_map, strict=True)

        citations: list[MessageCitationResponse] = []
        if assistant_message_id is not None and validation.cited_chunks:
            citations = self.persist_citations(
                user_id=user_id,
                run_id=run_id,
                message_id=assistant_message_id,
                cited_chunks=validation.cited_chunks,
            )

        return SystemAResult(
            answer=llm_result.content,
            llm_result=llm_result,
            retrieved_chunks=chunks,
            cited_chunks=validation.cited_chunks,
            citations=citations,
        )
