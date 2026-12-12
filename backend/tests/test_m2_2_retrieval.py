"""
Offline unit tests for Phase 2 Milestone M2.2:
  - Hand-computed Reciprocal Rank Fusion (RRF) math & tie-breaking
  - FakeReranker reordering & CrossEncoderReranker lazy cache routing
  - RetrievalService across dense, keyword, hybrid, and hybrid_rerank (with SCRUM-5)
  - POST /api/v1/retrieval/search JWT auth, validation, and response contract
"""

from __future__ import annotations

import os
import sys
import types
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import settings
from backend.app.db.client import get_user_db
from backend.app.main import app
from backend.app.rag.embedding import FakeEmbedder, get_embedder
from backend.app.rag.rerank import (
    CrossEncoderReranker,
    FakeReranker,
    Reranker,
    get_reranker,
)
from backend.app.rag.retrieval import RetrievalService, compute_rrf_scores
from backend.app.schemas.retrieval import RetrievedChunk


class _FakeRpcClient:
    """Offline Supabase RPC double recording calls and returning deterministic rows."""

    def __init__(self, rows_by_rpc: dict[str, list[dict[str, Any]]]) -> None:
        self.rows_by_rpc = rows_by_rpc
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def rpc(self, fn_name: str, params: dict[str, Any]) -> _FakeRpcExecutor:
        self.calls.append((fn_name, params))
        return _FakeRpcExecutor(self.rows_by_rpc.get(fn_name, []))


class _FakeRpcExecutor:
    def __init__(self, data: list[dict[str, Any]]) -> None:
        self._data = data

    def execute(self) -> SimpleNamespace:
        return SimpleNamespace(data=self._data)


def _sign_test_jwt(user_id: str, email: str = "user@test.local") -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "role": "authenticated",
        "exp": datetime.now(timezone.utc) + timedelta(hours=1),
    }
    return jwt.encode(
        payload,
        settings.SUPABASE_JWT_SECRET,
        algorithm=settings.SUPABASE_JWT_ALGORITHM,
    )


def _sample_row(
    *,
    chunk_id: str,
    document_id: str,
    source_id: str = "jira",
    external_id: str = "SCRUM-5",
    title: str = "SCRUM-5: Payment Gateway Webhook Timeout",
    chunk_index: int = 0,
    content: str = "SCRUM-5 active blocker in staging.",
    dense_score: float = 0.0,
    keyword_score: float = 0.0,
    rrf_score: float = 0.0,
) -> dict[str, Any]:
    return {
        "chunk_id": chunk_id,
        "document_id": document_id,
        "source_id": source_id,
        "external_id": external_id,
        "title": title,
        "chunk_index": chunk_index,
        "content": content,
        "metadata": {},
        "dense_score": dense_score,
        "keyword_score": keyword_score,
        "rrf_score": rrf_score,
    }


# ---------------------------------------------------------------------------
# 1. Hand-Computed RRF Unit Tests
# ---------------------------------------------------------------------------


def test_compute_rrf_scores_exact_math_and_ranking():
    # Hand-computed with k = 60:
    # - "c1": dense rank 1 (1/61), keyword rank 2 (1/62) -> 1/61 + 1/62
    # - "c2": dense rank 2 (1/62), keyword rank 1 (1/61) -> 1/62 + 1/61 (exact tie with c1)
    # - "c3": dense rank 3 (1/63), absent in keyword     -> 1/63
    # - "c4": absent in dense, keyword rank 3 (1/63)     -> 1/63
    scores = compute_rrf_scores(
        dense_ids=["c1", "c2", "c3", "c1"],  # duplicate c1 ignored
        keyword_ids=["c2", "c1", "c4"],
        rrf_k=60,
    )

    expected_c1 = (1.0 / 61.0) + (1.0 / 62.0)
    expected_c2 = (1.0 / 62.0) + (1.0 / 61.0)
    expected_c3 = 1.0 / 63.0
    expected_c4 = 1.0 / 63.0

    assert scores["c1"] == pytest.approx(expected_c1, rel=1e-12)
    assert scores["c2"] == pytest.approx(expected_c2, rel=1e-12)
    assert scores["c3"] == pytest.approx(expected_c3, rel=1e-12)
    assert scores["c4"] == pytest.approx(expected_c4, rel=1e-12)
    assert scores["c1"] > scores["c3"]

    with pytest.raises(ValueError, match="rrf_k must be positive"):
        compute_rrf_scores(["c1"], ["c2"], rrf_k=0)


# ---------------------------------------------------------------------------
# 2. Reranker Tests (FakeReranker + Lazy CrossEncoderReranker)
# ---------------------------------------------------------------------------


def test_fake_reranker_reorders_by_lexical_relevance_and_prior():
    reranker = FakeReranker()
    assert isinstance(reranker, Reranker)
    assert reranker.rerank("SCRUM-5", [], top_k=5) == []

    doc_id = UUID("a0000000-0000-0000-0000-000000000301")
    low_rel = RetrievedChunk(
        chunk_id=UUID("a0000000-0000-0000-0000-000000000311"),
        document_id=doc_id,
        source_id="notion",
        external_id="plan",
        title="Weekly Update",
        chunk_index=0,
        content="General status update with no ticket identifiers.",
        rrf_score=0.032,
    )
    high_rel = RetrievedChunk(
        chunk_id=UUID("a0000000-0000-0000-0000-000000000312"),
        document_id=doc_id,
        source_id="jira",
        external_id="SCRUM-5",
        title="SCRUM-5 Webhook Timeout",
        chunk_index=1,
        content="SCRUM-5 payment gateway webhook timeout is the active blocker.",
        rrf_score=0.016,
    )

    reranked = reranker.rerank("SCRUM-5 webhook timeout", [low_rel, high_rel], top_k=2)
    assert len(reranked) == 2
    assert reranked[0].chunk_id == high_rel.chunk_id
    assert reranked[0].rerank_score is not None
    assert reranked[1].rerank_score is not None
    assert reranked[0].rerank_score > reranked[1].rerank_score


def test_get_reranker_factory_and_cross_encoder_lazy_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "RERANKER_PROVIDER", "fake")
    assert isinstance(get_reranker(), FakeReranker)

    monkeypatch.setattr(settings, "RERANKER_PROVIDER", "cross_encoder")
    assert isinstance(get_reranker(), CrossEncoderReranker)

    monkeypatch.setattr(settings, "RERANKER_PROVIDER", "invalid_reranker")
    with pytest.raises(ValueError, match="Unsupported RERANKER_PROVIDER"):
        get_reranker()

    cache_dir = tmp_path / "ce_cache"
    seen_init: dict[str, Any] = {}

    class _DummyCrossEncoder:
        def __init__(self, model_name: str) -> None:
            seen_init["model_name"] = model_name
            seen_init["HF_HOME"] = os.environ.get("HF_HOME")
            seen_init["TORCH_HOME"] = os.environ.get("TORCH_HOME")
            seen_init["SENTENCE_TRANSFORMERS_HOME"] = os.environ.get("SENTENCE_TRANSFORMERS_HOME")

        def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
            return [0.2 if "general" in text.lower() else 0.95 for _, text in pairs]

    dummy_module = types.ModuleType("sentence_transformers")
    dummy_module.CrossEncoder = _DummyCrossEncoder  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", dummy_module)

    reranker = CrossEncoderReranker(
        model_name="cross-encoder/ms-marco-MiniLM-L-6-v2",
        cache_dir=str(cache_dir),
    )
    assert reranker.rerank("SCRUM-5", [], top_k=5) == []
    assert seen_init == {}

    doc_id = uuid4()
    c1 = RetrievedChunk(
        chunk_id=uuid4(),
        document_id=doc_id,
        source_id="notion",
        external_id="n1",
        title="General",
        chunk_index=0,
        content="General text",
    )
    c2 = RetrievedChunk(
        chunk_id=uuid4(),
        document_id=doc_id,
        source_id="jira",
        external_id="SCRUM-5",
        title="Ticket",
        chunk_index=1,
        content="SCRUM-5 blocker",
    )
    out = reranker.rerank("SCRUM-5", [c1, c2], top_k=1)
    assert len(out) == 1
    assert out[0].chunk_id == c2.chunk_id
    assert out[0].rerank_score == pytest.approx(0.95)
    assert seen_init["HF_HOME"] == str(cache_dir)
    assert seen_init["TORCH_HOME"] == str(cache_dir)
    assert seen_init["SENTENCE_TRANSFORMERS_HOME"] == str(cache_dir)


# ---------------------------------------------------------------------------
# 3. RetrievalService 4-Strategy Tests
# ---------------------------------------------------------------------------


def test_retrieval_service_supports_all_four_strategies_and_filters():
    doc_id = "a0000000-0000-0000-0000-000000000301"
    scrum_row = _sample_row(
        chunk_id="a0000000-0000-0000-0000-000000000311",
        document_id=doc_id,
        source_id="jira",
        external_id="SCRUM-5",
        title="SCRUM-5: Payment Gateway Webhook Timeout",
        content="SCRUM-5 active blocker in staging webhook handler.",
        dense_score=0.72,
        keyword_score=0.88,
        rrf_score=0.016,
    )
    other_row = _sample_row(
        chunk_id="a0000000-0000-0000-0000-000000000312",
        document_id=doc_id,
        source_id="notion",
        external_id="plan-1",
        title="Project X Master Plan",
        content="General launch roadmap notes.",
        dense_score=0.91,
        keyword_score=0.0,
        rrf_score=0.032,
    )

    rpc_client = _FakeRpcClient(
        {
            "search_chunks_dense": [other_row, scrum_row],
            "search_chunks_keyword": [scrum_row],
            "search_chunks_hybrid": [other_row, scrum_row],
        }
    )
    service = RetrievalService(
        db=rpc_client,  # type: ignore[arg-type]
        embedder=FakeEmbedder(),
        reranker=FakeReranker(),
    )

    dense_res = service.search("webhook timeout", strategy="dense", top_k=2)
    assert len(dense_res) == 2
    assert rpc_client.calls[-1][0] == "search_chunks_dense"

    kw_res = service.search("SCRUM-5", strategy="keyword", top_k=5, source_id="jira")
    assert len(kw_res) == 1
    assert kw_res[0].external_id == "SCRUM-5"
    assert rpc_client.calls[-1][0] == "search_chunks_keyword"
    assert rpc_client.calls[-1][1]["filter_source_id"] == "jira"

    doc_uuid = UUID(doc_id)
    hybrid_res = service.search(
        "SCRUM-5",
        strategy="hybrid",
        top_k=5,
        document_ids=[doc_uuid],
    )
    assert len(hybrid_res) == 2
    assert rpc_client.calls[-1][0] == "search_chunks_hybrid"
    assert rpc_client.calls[-1][1]["filter_document_ids"] == [doc_id]

    rerank_res = service.search("SCRUM-5 webhook timeout", strategy="hybrid_rerank", top_k=1)
    assert len(rerank_res) == 1
    assert rerank_res[0].external_id == "SCRUM-5"
    assert rerank_res[0].rerank_score is not None
    assert rpc_client.calls[-1][1]["match_count"] == 20


# ---------------------------------------------------------------------------
# 4. POST /api/v1/retrieval/search Endpoint Tests
# ---------------------------------------------------------------------------


def test_retrieval_endpoint_auth_validation_and_search():
    doc_id = "a0000000-0000-0000-0000-000000000301"
    scrum_row = _sample_row(
        chunk_id="a0000000-0000-0000-0000-000000000311",
        document_id=doc_id,
        dense_score=0.81,
        keyword_score=0.92,
        rrf_score=0.03278688,
    )
    rpc_client = _FakeRpcClient({"search_chunks_hybrid": [scrum_row]})

    app.dependency_overrides[get_user_db] = lambda: rpc_client
    app.dependency_overrides[get_embedder] = FakeEmbedder
    app.dependency_overrides[get_reranker] = FakeReranker

    client = TestClient(app)
    user_a = "a0000000-0000-0000-0000-000000000001"
    headers_a = {"Authorization": f"Bearer {_sign_test_jwt(user_a, 'a@test.local')}"}

    try:
        # 1. Missing JWT -> 401
        unauth_res = client.post(
            "/api/v1/retrieval/search",
            json={"query": "SCRUM-5"},
        )
        assert unauth_res.status_code == 401

        # 2. Invalid strategy -> 422
        invalid_strategy = client.post(
            "/api/v1/retrieval/search",
            headers=headers_a,
            json={"query": "SCRUM-5", "strategy": "magic_search"},
        )
        assert invalid_strategy.status_code == 422

        # 3. Empty/whitespace query -> 422
        empty_query = client.post(
            "/api/v1/retrieval/search",
            headers=headers_a,
            json={"query": "   \n\t "},
        )
        assert empty_query.status_code == 422

        # 4. Valid authenticated search -> 200
        ok_res = client.post(
            "/api/v1/retrieval/search",
            headers=headers_a,
            json={
                "query": "SCRUM-5",
                "strategy": "hybrid_rerank",
                "top_k": 5,
                "source_id": "jira",
            },
        )
        assert ok_res.status_code == 200
        data = ok_res.json()
        assert data["query"] == "SCRUM-5"
        assert data["strategy"] == "hybrid_rerank"
        assert data["total_results"] == 1
        assert data["results"][0]["external_id"] == "SCRUM-5"
        assert data["results"][0]["rerank_score"] is not None
    finally:
        app.dependency_overrides.clear()
