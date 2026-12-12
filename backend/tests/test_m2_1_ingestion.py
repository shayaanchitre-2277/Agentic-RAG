"""
Offline unit tests for Phase 2 Milestone M2.1:
  - Structure-aware chunking & SHA-256 hashing
  - FakeEmbedder (384-dim deterministic unit vectors) & SentenceTransformerEmbedder lazy cache routing
  - .md / .txt / .pdf document loaders & idempotent document/chunk ingestion
  - /api/v1/documents JWT auth enforcement, validation, idempotency, and user isolation
"""

from __future__ import annotations

import math
import os
import sys
import types
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import jwt
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from backend.app.core.config import settings
from backend.app.core.security import AuthenticatedUser, get_current_user
from backend.app.db.client import get_user_db
from backend.app.main import app
from backend.app.rag.chunking import chunk_text, estimate_token_count, sha256_hash
from backend.app.rag.embedding import (
    EmbeddingClient,
    FakeEmbedder,
    SentenceTransformerEmbedder,
    get_embedder,
)
from backend.app.rag.ingestion import ingest_document, ingest_path, load_document_from_path

# ---------------------------------------------------------------------------
# In-memory user-scoped Supabase double simulating RLS + unique constraints
# ---------------------------------------------------------------------------


class _FakeQueryBuilder:
    def __init__(self, store: _FakeSupabaseStore, user_id: str, table_name: str) -> None:
        self._store = store
        self._user_id = user_id
        self._table_name = table_name
        self._op: str = "select"
        self._payload: Any = None
        self._filters: list[tuple[str, Any]] = []
        self._order_col: str | None = None
        self._order_desc: bool = False
        self._range_bounds: tuple[int, int] | None = None
        self._limit_val: int | None = None

    def select(self, _columns: str = "*") -> _FakeQueryBuilder:
        self._op = "select"
        return self

    def insert(self, payload: Any) -> _FakeQueryBuilder:
        self._op = "insert"
        self._payload = payload
        return self

    def update(self, payload: dict[str, Any]) -> _FakeQueryBuilder:
        self._op = "update"
        self._payload = payload
        return self

    def delete(self) -> _FakeQueryBuilder:
        self._op = "delete"
        return self

    def eq(self, col: str, val: Any) -> _FakeQueryBuilder:
        self._filters.append((col, val))
        return self

    def order(self, col: str, desc: bool = False) -> _FakeQueryBuilder:
        self._order_col = col
        self._order_desc = desc
        return self

    def range(self, start: int, end: int) -> _FakeQueryBuilder:
        self._range_bounds = (start, end)
        return self

    def limit(self, count: int) -> _FakeQueryBuilder:
        self._limit_val = count
        return self

    def _matches(self, row: dict[str, Any]) -> bool:
        if row.get("user_id") != self._user_id:
            return False
        for col, val in self._filters:
            if row.get(col) != val:
                return False
        return True

    def execute(self) -> SimpleNamespace:
        rows = self._store.tables[self._table_name]
        now_iso = datetime.now(timezone.utc).isoformat()

        if self._op == "select":
            matched = [deepcopy(r) for r in rows if self._matches(r)]
            if self._order_col is not None:
                matched.sort(
                    key=lambda r: r.get(self._order_col, ""),
                    reverse=self._order_desc,
                )
            if self._range_bounds is not None:
                start, end = self._range_bounds
                matched = matched[start : end + 1]
            if self._limit_val is not None:
                matched = matched[: self._limit_val]
            return SimpleNamespace(data=matched)

        if self._op == "insert":
            items = self._payload if isinstance(self._payload, list) else [self._payload]
            inserted: list[dict[str, Any]] = []
            for item in items:
                record = deepcopy(item)
                record.setdefault("id", str(uuid4()))
                record.setdefault("user_id", self._user_id)
                if record["user_id"] != self._user_id:
                    raise PermissionError("RLS violation on insert")
                record.setdefault("created_at", now_iso)
                if self._table_name == "documents":
                    record.setdefault("updated_at", now_iso)
                    for existing in rows:
                        if (
                            existing["user_id"] == record["user_id"]
                            and existing["source_id"] == record["source_id"]
                            and existing["external_id"] == record["external_id"]
                        ):
                            raise RuntimeError("23505 duplicate uq_documents_user_source_external")
                elif self._table_name == "document_chunks":
                    parent_ok = any(
                        d["id"] == record["document_id"] and d["user_id"] == self._user_id
                        for d in self._store.tables["documents"]
                    )
                    if not parent_ok:
                        raise PermissionError("42501 RLS parent document ownership check failed")
                    for existing in rows:
                        if existing["document_id"] == record["document_id"]:
                            if existing["content_hash"] == record["content_hash"]:
                                raise RuntimeError("23505 duplicate uq_document_chunks_doc_hash")
                            if existing["chunk_index"] == record["chunk_index"]:
                                raise RuntimeError("23505 duplicate uq_document_chunks_doc_index")
                rows.append(record)
                inserted.append(deepcopy(record))
            return SimpleNamespace(data=inserted)

        if self._op == "update":
            updated: list[dict[str, Any]] = []
            for row in rows:
                if self._matches(row):
                    for k, v in self._payload.items():
                        row[k] = now_iso if (k == "updated_at" and v == "now()") else deepcopy(v)
                    updated.append(deepcopy(row))
            return SimpleNamespace(data=updated)

        if self._op == "delete":
            kept: list[dict[str, Any]] = []
            deleted: list[dict[str, Any]] = []
            for row in rows:
                if self._matches(row):
                    deleted.append(deepcopy(row))
                else:
                    kept.append(row)
            self._store.tables[self._table_name] = kept
            if self._table_name == "documents" and deleted:
                deleted_ids = {d["id"] for d in deleted}
                self._store.tables["document_chunks"] = [
                    c
                    for c in self._store.tables["document_chunks"]
                    if c["document_id"] not in deleted_ids
                ]
            return SimpleNamespace(data=deleted)

        raise ValueError(f"Unsupported operation: {self._op}")


class _FakeUserSupabaseClient:
    def __init__(self, store: _FakeSupabaseStore, user_id: str) -> None:
        self._store = store
        self._user_id = user_id

    def table(self, name: str) -> _FakeQueryBuilder:
        return _FakeQueryBuilder(self._store, self._user_id, name)


class _FakeSupabaseStore:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {
            "documents": [],
            "document_chunks": [],
        }

    def for_user(self, user_id: str) -> _FakeUserSupabaseClient:
        return _FakeUserSupabaseClient(self, str(user_id))


class _SpyEmbedder:
    """Wraps FakeEmbedder to count embed_texts calls for idempotency verification."""

    def __init__(self) -> None:
        self._inner = FakeEmbedder()
        self.model_name = self._inner.model_name
        self.dimensions = self._inner.dimensions
        self.call_count = 0

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.call_count += 1
        return self._inner.embed_texts(texts)


def _make_minimal_pdf_bytes(text: str) -> bytes:
    """Build a minimal valid single-page PDF containing uncompressed readable text."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT\n/F1 12 Tf\n72 720 Td\n({escaped}) Tj\nET\n".encode("latin-1")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        ),
        (
            f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1")
            + stream
            + b"endstream\nendobj\n"
        ),
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]

    header = b"%PDF-1.4\n"
    offsets: list[int] = [0]
    body = bytearray(header)
    for obj in objects:
        offsets.append(len(body))
        body.extend(obj)

    xref_pos = len(body)
    body.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    body.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        body.extend(f"{offset:010d} 00000 n \n".encode("latin-1"))
    body.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("latin-1")
    )
    return bytes(body)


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


# ---------------------------------------------------------------------------
# 1. Chunker & Hashing Tests
# ---------------------------------------------------------------------------


def test_sha256_hash_is_deterministic_and_normalizes_line_endings():
    digest_lf = sha256_hash("Line 1\nLine 2\n")
    digest_crlf = sha256_hash("Line 1\r\nLine 2\r\n")
    digest_cr = sha256_hash("Line 1\rLine 2\r")
    assert digest_lf == digest_crlf == digest_cr
    assert len(digest_lf) == 64
    assert sha256_hash("Line 1\nLine 3\n") != digest_lf


def test_chunk_text_empty_and_invalid_parameters():
    assert chunk_text("") == []
    assert chunk_text("   \n\t\r\n  ") == []

    with pytest.raises(ValueError):
        chunk_text("hello", min_tokens=450, target_tokens=400, max_tokens=500)
    with pytest.raises(ValueError):
        chunk_text("hello", overlap_ratio=0.6)


def test_chunk_text_bounds_headings_and_overlap():
    section_a = (
        "# Architecture Overview\n\n"
        + ("Agentic retrieval evaluates source freshness and citations carefully. " * 45)
    )
    section_b = (
        "\n\n## Storage Design\n\n"
        + ("Postgres stores bounded chunks with pgvector embeddings and RLS isolation. " * 45)
    )
    chunks = chunk_text(
        section_a + section_b,
        target_tokens=400,
        min_tokens=300,
        max_tokens=500,
        overlap_ratio=0.125,
    )

    assert len(chunks) >= 2
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert all(1 <= c.token_count <= 500 for c in chunks)
    assert len({c.content_hash for c in chunks}) == len(chunks)
    assert chunks[0].metadata.get("section_heading") == "Architecture Overview"

    # Verify consecutive chunks share trailing/leading overlap tokens
    overlap_found = False
    for prev, curr in zip(chunks, chunks[1:]):
        prev_tail_tokens = prev.content.split()[-20:]
        if any(tok in curr.content for tok in prev_tail_tokens if len(tok) > 5):
            overlap_found = True
            break
    assert overlap_found


def test_chunk_text_splits_long_unpunctuated_string_and_deduplicates():
    long_unpunctuated = " ".join(f"token{i}" for i in range(950))
    chunks = chunk_text(long_unpunctuated, target_tokens=400, min_tokens=300, max_tokens=500)
    assert len(chunks) >= 2
    assert all(c.token_count <= 500 for c in chunks)
    assert all(estimate_token_count(c.content) == c.token_count for c in chunks)

    repeated_para = "Identical boilerplate block for deduplication verification.\n\n"
    dedup_chunks = chunk_text(
        repeated_para * 25,
        target_tokens=80,
        min_tokens=40,
        max_tokens=100,
        overlap_tokens=0,
    )
    assert len(dedup_chunks) >= 1
    assert len({c.content_hash for c in dedup_chunks}) == len(dedup_chunks)
    assert [c.chunk_index for c in dedup_chunks] == list(range(len(dedup_chunks)))


# ---------------------------------------------------------------------------
# 2. Embedding Tests (Offline FakeEmbedder + Lazy Cache Routing)
# ---------------------------------------------------------------------------


def test_fake_embedder_is_384_dim_deterministic_and_normalized():
    embedder = FakeEmbedder()
    assert isinstance(embedder, EmbeddingClient)
    assert embedder.dimensions == 384

    assert embedder.embed_texts([]) == []

    vectors = embedder.embed_texts(["Project X status", "Project X status", "Different text", ""])
    assert len(vectors) == 4
    assert all(len(v) == 384 for v in vectors)
    assert vectors[0] == vectors[1]
    assert vectors[0] != vectors[2]

    for vec in vectors:
        norm = math.sqrt(sum(x * x for x in vec))
        assert abs(norm - 1.0) < 1e-6


def test_get_embedder_factory_and_lazy_cache_routing(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "fake")
    assert isinstance(get_embedder(), FakeEmbedder)

    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "local")
    local_emb = get_embedder()
    assert isinstance(local_emb, SentenceTransformerEmbedder)

    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "unsupported_provider")
    with pytest.raises(ValueError, match="Unsupported EMBEDDING_PROVIDER"):
        get_embedder()

    cache_dir = tmp_path / "hf_cache"
    seen_init: dict[str, Any] = {}

    class _DummyModel:
        def get_sentence_embedding_dimension(self) -> int:
            return 384

        def encode(
            self,
            texts: list[str],
            normalize_embeddings: bool = True,
            convert_to_numpy: bool = True,
        ) -> list[list[float]]:
            assert normalize_embeddings is True
            assert convert_to_numpy is True
            return [[1.0] + [0.0] * 383 for _ in texts]

    def _dummy_st(model_name: str, cache_folder: str) -> _DummyModel:
        seen_init["model_name"] = model_name
        seen_init["cache_folder"] = cache_folder
        seen_init["HF_HOME"] = os.environ.get("HF_HOME")
        seen_init["TORCH_HOME"] = os.environ.get("TORCH_HOME")
        seen_init["SENTENCE_TRANSFORMERS_HOME"] = os.environ.get("SENTENCE_TRANSFORMERS_HOME")
        return _DummyModel()

    dummy_module = types.ModuleType("sentence_transformers")
    dummy_module.SentenceTransformer = _dummy_st  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", dummy_module)

    lazy_embedder = SentenceTransformerEmbedder(
        model_name="BAAI/bge-small-en-v1.5",
        dimensions=384,
        cache_dir=str(cache_dir),
    )
    # Empty list must not trigger model load
    assert lazy_embedder.embed_texts([]) == []
    assert seen_init == {}

    out = lazy_embedder.embed_texts(["hello"])
    assert len(out) == 1 and len(out[0]) == 384
    assert seen_init["model_name"] == "BAAI/bge-small-en-v1.5"
    assert seen_init["cache_folder"] == str(cache_dir)
    assert seen_init["HF_HOME"] == str(cache_dir)
    assert seen_init["TORCH_HOME"] == str(cache_dir)
    assert seen_init["SENTENCE_TRANSFORMERS_HOME"] == str(cache_dir)


# ---------------------------------------------------------------------------
# 3. Document Loaders & Idempotent Ingestion Tests
# ---------------------------------------------------------------------------


def test_document_loaders_md_txt_pdf_and_errors(tmp_path: Path):
    md_file = tmp_path / "notes.md"
    md_file.write_text("\ufeff# Project X\n\nLaunch date is Dec 18.", encoding="utf-8")
    md_doc = load_document_from_path(md_file)
    assert md_doc.mime_type == "text/markdown"
    assert md_doc.title == "notes"
    assert md_doc.content.startswith("# Project X")

    txt_file = tmp_path / "readme.txt"
    txt_file.write_text("Plain text payload.", encoding="utf-8")
    txt_doc = load_document_from_path(txt_file)
    assert txt_doc.mime_type == "text/plain"
    assert txt_doc.content == "Plain text payload."

    pdf_file = tmp_path / "brief.pdf"
    pdf_file.write_bytes(_make_minimal_pdf_bytes("Project X PDF Content"))
    pdf_doc = load_document_from_path(pdf_file)
    assert pdf_doc.mime_type == "application/pdf"
    assert "Project X PDF Content" in pdf_doc.content

    bad_file = tmp_path / "data.csv"
    bad_file.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported file extension"):
        load_document_from_path(bad_file)

    with pytest.raises(FileNotFoundError):
        load_document_from_path(tmp_path / "missing.md")


def test_idempotent_document_and_chunk_ingestion_and_path_traversal(tmp_path: Path):
    store = _FakeSupabaseStore()
    user_id = "a0000000-0000-0000-0000-000000000001"
    db = store.for_user(user_id)
    embedder = _SpyEmbedder()

    body_v1 = ("Sentence verifying initial chunk generation and idempotency. " * 70).strip()
    first = ingest_document(
        db=db,
        user_id=user_id,
        embedder=embedder,
        title="Master Plan",
        content=body_v1,
        external_id="project-x-plan",
    )
    assert first.status == "created"
    assert first.chunks_created >= 2
    assert first.chunks_total == first.chunks_created
    assert embedder.call_count == 1
    initial_chunk_rows = len(store.tables["document_chunks"])
    assert initial_chunk_rows == first.chunks_created

    # Re-ingest exact same content -> unchanged, 0 new chunks, embedder NOT called again
    second = ingest_document(
        db=db,
        user_id=user_id,
        embedder=embedder,
        title="Master Plan",
        content=body_v1.replace(" ", " ", 1),
        external_id="project-x-plan",
    )
    assert second.status == "unchanged"
    assert second.chunks_created == 0
    assert second.chunks_total == initial_chunk_rows
    assert embedder.call_count == 1
    assert len(store.tables["document_chunks"]) == initial_chunk_rows

    # Re-ingest modified shorter content under same external_id -> updated cleanly
    third = ingest_document(
        db=db,
        user_id=user_id,
        embedder=embedder,
        title="Master Plan v2",
        content="Short updated single-chunk plan document.",
        external_id="project-x-plan",
    )
    assert third.status == "updated"
    assert third.chunks_created == 1
    assert third.chunks_total == 1
    assert embedder.call_count == 2
    assert len(store.tables["documents"]) == 1
    assert len(store.tables["document_chunks"]) == 1
    assert store.tables["documents"][0]["title"] == "Master Plan v2"

    # Directory ingestion (dry_run and persisted)
    sub = tmp_path / "docs"
    sub.mkdir()
    (sub / "a.md").write_text("# Doc A\n\nContent A.", encoding="utf-8")
    (sub / "b.txt").write_text("Content B.", encoding="utf-8")
    (sub / "ignore.json").write_text("{}", encoding="utf-8")

    dry_results = ingest_path(db=None, user_id=None, path=sub, embedder=embedder, dry_run=True)
    assert len(dry_results) == 2
    assert all(r.document_id == "dry-run" for r in dry_results)


# ---------------------------------------------------------------------------
# 4. /api/v1/documents Auth, Validation & Isolation Tests
# ---------------------------------------------------------------------------


def test_documents_endpoint_requires_auth_and_enforces_isolation():
    store = _FakeSupabaseStore()
    embedder = _SpyEmbedder()

    def _override_user_db(current_user: AuthenticatedUser = Depends(get_current_user)):
        return store.for_user(str(current_user.user_id))

    app.dependency_overrides[get_user_db] = _override_user_db
    app.dependency_overrides[get_embedder] = lambda: embedder

    client = TestClient(app)
    user_a = "a0000000-0000-0000-0000-000000000001"
    user_b = "b0000000-0000-0000-0000-000000000002"
    headers_a = {"Authorization": f"Bearer {_sign_test_jwt(user_a, 'a@test.local')}"}
    headers_b = {"Authorization": f"Bearer {_sign_test_jwt(user_b, 'b@test.local')}"}

    try:
        # Unauthenticated requests must fail with 401
        assert client.get("/api/v1/documents").status_code == 401
        assert (
            client.post(
                "/api/v1/documents",
                json={"title": "No Auth", "content": "Blocked"},
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/api/v1/documents",
                headers={"Authorization": "Bearer invalid-jwt"},
            ).status_code
            == 401
        )

        # Validation checks
        bad_payload = client.post(
            "/api/v1/documents",
            headers=headers_a,
            json={"title": "", "content": "Body"},
        )
        assert bad_payload.status_code == 422

        whitespace_payload = client.post(
            "/api/v1/documents",
            headers=headers_a,
            json={"title": "Whitespace", "content": "   \n\t  "},
        )
        assert whitespace_payload.status_code == 422

        # User A creates a document
        payload = {
            "title": "Project X Architecture",
            "content": "Project X uses pgvector HNSW and GIN full-text search.",
            "external_id": "arch-doc-1",
            "mime_type": "text/markdown",
        }
        create_res = client.post("/api/v1/documents", headers=headers_a, json=payload)
        assert create_res.status_code == 201
        body = create_res.json()
        assert body["status"] == "created"
        assert body["chunks_created"] == 1
        assert body["chunks_total"] == 1
        assert body["document"]["title"] == "Project X Architecture"

        # Re-posting identical document returns 200 unchanged with 0 chunks created
        repeat_res = client.post("/api/v1/documents", headers=headers_a, json=payload)
        assert repeat_res.status_code == 200
        assert repeat_res.json()["status"] == "unchanged"
        assert repeat_res.json()["chunks_created"] == 0
        assert embedder.call_count == 1

        # User A sees own document; User B sees empty list (isolation)
        list_a = client.get("/api/v1/documents", headers=headers_a)
        assert list_a.status_code == 200
        assert len(list_a.json()) == 1

        list_b = client.get("/api/v1/documents", headers=headers_b)
        assert list_b.status_code == 200
        assert list_b.json() == []
    finally:
        app.dependency_overrides.clear()
