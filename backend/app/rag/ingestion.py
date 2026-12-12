"""
Document loaders (.md, .txt, .pdf), idempotent user-scoped Supabase ingestion pipeline,
directory/file traversal, and CLI entrypoint.

Strict Security Rule (ADR-002):
  - All persistence uses the caller's user-scoped Supabase Client under RLS.
  - No service-role key is ever imported, configured, or used.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional
from uuid import UUID

from backend.app.rag.chunking import TextChunk, chunk_text, sha256_hash
from backend.app.rag.embedding import EmbeddingClient, get_embedder
from supabase import Client

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({".md", ".txt", ".pdf"})
_CHUNK_INSERT_BATCH_SIZE = 100


@dataclass
class LoadedDocument:
    """Normalized document loaded from a local .md, .txt, or .pdf file."""

    title: str
    content: str
    external_id: str
    mime_type: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class IngestionResult:
    """Structured outcome returned by document ingestion operations."""

    document_id: str
    external_id: str
    title: str
    status: Literal["created", "updated", "unchanged"]
    chunks_created: int
    chunks_total: int
    content_hash: str
    embedding_model: str


def load_document_from_path(file_path: Path | str) -> LoadedDocument:
    """Load a .md, .txt, or .pdf file from disk into a LoadedDocument."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")
    if not path.is_file():
        raise ValueError(f"Path is not a file: {path}")

    suffix = path.suffix.lower()
    if suffix == ".md":
        content = path.read_text(encoding="utf-8-sig")
        mime_type = "text/markdown"
    elif suffix == ".txt":
        content = path.read_text(encoding="utf-8-sig")
        mime_type = "text/plain"
    elif suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        content = "\n\n".join(page_text for page_text in pages if page_text)
        if not content.strip():
            raise ValueError(f"Extracted PDF text is empty: {path}")
        mime_type = "application/pdf"
    else:
        raise ValueError(f"Unsupported file extension: {suffix}")

    return LoadedDocument(
        title=path.stem or path.name,
        content=content,
        external_id=path.resolve().as_posix(),
        mime_type=mime_type,
        metadata={"filename": path.name},
    )


def format_vector(vec: list[float]) -> str:
    """Serialize an embedding vector to a pgvector-compatible PostgREST literal string."""
    return f"[{','.join(f'{float(v):.8f}' for v in vec)}]"


def _normalize_content(content: str) -> str:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        raise ValueError("Document content cannot be empty.")
    return normalized


def _chunk_and_embed(
    normalized_content: str,
    embedder: EmbeddingClient,
    *,
    target_tokens: int = 400,
    min_tokens: int = 300,
    max_tokens: int = 500,
    overlap_ratio: float = 0.125,
) -> tuple[list[TextChunk], list[list[float]]]:
    chunks = chunk_text(
        normalized_content,
        target_tokens=target_tokens,
        min_tokens=min_tokens,
        max_tokens=max_tokens,
        overlap_ratio=overlap_ratio,
    )
    if not chunks:
        raise ValueError("Document chunking produced no chunks.")

    vectors = embedder.embed_texts([chunk.content for chunk in chunks])
    if len(vectors) != len(chunks):
        raise RuntimeError(
            f"Embedding count mismatch: expected {len(chunks)}, got {len(vectors)}"
        )
    if any(len(vec) != embedder.dimensions for vec in vectors):
        raise ValueError(
            f"Embedding vector dimension mismatch: expected {embedder.dimensions}"
        )
    return chunks, vectors


def _build_chunk_rows(
    *,
    document_id: str,
    user_id: str,
    chunks: list[TextChunk],
    vectors: list[list[float]],
    embedding_model: str,
) -> list[dict[str, Any]]:
    return [
        {
            "document_id": document_id,
            "user_id": user_id,
            "chunk_index": chunk.chunk_index,
            "content": chunk.content,
            "content_hash": chunk.content_hash,
            "token_count": chunk.token_count,
            "embedding": format_vector(vector),
            "embedding_model": embedding_model,
            "metadata": chunk.metadata,
        }
        for chunk, vector in zip(chunks, vectors)
    ]


def _insert_chunk_rows(db: Client, chunk_rows: list[dict[str, Any]]) -> None:
    for start in range(0, len(chunk_rows), _CHUNK_INSERT_BATCH_SIZE):
        batch = chunk_rows[start : start + _CHUNK_INSERT_BATCH_SIZE]
        res = db.table("document_chunks").insert(batch).execute()
        if not res.data:
            raise RuntimeError("Failed to insert document_chunks batch.")


def ingest_document(
    db: Client,
    user_id: UUID | str,
    embedder: EmbeddingClient,
    *,
    title: str,
    content: str,
    external_id: Optional[str] = None,
    source_id: str = "local_upload",
    mime_type: str = "text/plain",
    storage_path: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
    target_tokens: int = 400,
    min_tokens: int = 300,
    max_tokens: int = 500,
    overlap_ratio: float = 0.125,
) -> IngestionResult:
    """
    Idempotently ingest a single document into `documents` and `document_chunks`.

    - Unchanged `content_hash` with existing chunks short-circuits immediately (`unchanged`).
    - Changed content (or incomplete prior chunking) chunks and embeds before deleting stale
      chunks, updating the parent `documents` row, and inserting new chunks (`updated`).
    - New documents chunk and embed before inserting `documents` (`created`), preventing
      empty orphan parent rows when embedding fails.
    """
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Document title cannot be empty.")

    normalized_content = _normalize_content(content)
    doc_hash = sha256_hash(normalized_content)
    resolved_external_id = (
        external_id.strip() if external_id and external_id.strip() else f"upload:{doc_hash}"
    )
    user_id_str = str(user_id)
    doc_metadata = dict(metadata) if metadata is not None else {}

    existing_res = (
        db.table("documents")
        .select("id, content_hash")
        .eq("user_id", user_id_str)
        .eq("source_id", source_id)
        .eq("external_id", resolved_external_id)
        .execute()
    )
    existing = existing_res.data[0] if existing_res.data else None

    if existing is not None and existing.get("content_hash") == doc_hash:
        existing_chunks = (
            db.table("document_chunks")
            .select("id")
            .eq("document_id", existing["id"])
            .execute()
        )
        chunk_count = len(existing_chunks.data or [])
        if chunk_count > 0:
            return IngestionResult(
                document_id=str(existing["id"]),
                external_id=resolved_external_id,
                title=clean_title,
                status="unchanged",
                chunks_created=0,
                chunks_total=chunk_count,
                content_hash=doc_hash,
                embedding_model=embedder.model_name,
            )

    # Chunk and embed before mutating DB rows so failures never leave orphan or wiped records.
    chunks, vectors = _chunk_and_embed(
        normalized_content,
        embedder,
        target_tokens=target_tokens,
        min_tokens=min_tokens,
        max_tokens=max_tokens,
        overlap_ratio=overlap_ratio,
    )

    if existing is not None:
        doc_id = str(existing["id"])
        db.table("document_chunks").delete().eq("document_id", doc_id).execute()
        update_payload: dict[str, Any] = {
            "title": clean_title,
            "mime_type": mime_type,
            "content_hash": doc_hash,
            "storage_path": storage_path,
            "metadata": doc_metadata,
            "updated_at": "now()",
        }
        update_res = db.table("documents").update(update_payload).eq("id", doc_id).execute()
        if not update_res.data:
            raise RuntimeError(f"Failed to update document record '{doc_id}'.")

        chunk_rows = _build_chunk_rows(
            document_id=doc_id,
            user_id=user_id_str,
            chunks=chunks,
            vectors=vectors,
            embedding_model=embedder.model_name,
        )
        _insert_chunk_rows(db, chunk_rows)
        return IngestionResult(
            document_id=doc_id,
            external_id=resolved_external_id,
            title=clean_title,
            status="updated",
            chunks_created=len(chunk_rows),
            chunks_total=len(chunk_rows),
            content_hash=doc_hash,
            embedding_model=embedder.model_name,
        )

    insert_payload: dict[str, Any] = {
        "user_id": user_id_str,
        "source_id": source_id,
        "external_id": resolved_external_id,
        "title": clean_title,
        "mime_type": mime_type,
        "content_hash": doc_hash,
        "storage_path": storage_path,
        "metadata": doc_metadata,
    }
    doc_insert_res = db.table("documents").insert(insert_payload).execute()
    if not doc_insert_res.data:
        raise RuntimeError("Failed to insert document record.")

    doc_id = str(doc_insert_res.data[0]["id"])
    chunk_rows = _build_chunk_rows(
        document_id=doc_id,
        user_id=user_id_str,
        chunks=chunks,
        vectors=vectors,
        embedding_model=embedder.model_name,
    )
    _insert_chunk_rows(db, chunk_rows)
    return IngestionResult(
        document_id=doc_id,
        external_id=resolved_external_id,
        title=clean_title,
        status="created",
        chunks_created=len(chunk_rows),
        chunks_total=len(chunk_rows),
        content_hash=doc_hash,
        embedding_model=embedder.model_name,
    )


def ingest_path(
    db: Optional[Client],
    user_id: Optional[UUID | str],
    path: Path | str,
    embedder: Optional[EmbeddingClient] = None,
    *,
    source_id: str = "local_upload",
    dry_run: bool = False,
) -> list[IngestionResult]:
    """Ingest a single supported file or recursively ingest all .md/.txt/.pdf files in a directory."""
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(f"Path not found: {target}")

    if target.is_file():
        files = [target]
    elif target.is_dir():
        files = [
            candidate
            for candidate in sorted(target.rglob("*"))
            if candidate.is_file() and candidate.suffix.lower() in SUPPORTED_EXTENSIONS
        ]
    else:
        raise ValueError(f"Path is neither a file nor a directory: {target}")

    if not files:
        return []

    if not dry_run and (db is None or user_id is None):
        raise ValueError("Both db and user_id are required when dry_run=False.")

    active_embedder = embedder if embedder is not None else get_embedder()
    results: list[IngestionResult] = []

    for file_path in files:
        loaded = load_document_from_path(file_path)
        if dry_run:
            normalized_content = _normalize_content(loaded.content)
            doc_hash = sha256_hash(normalized_content)
            chunks, _ = _chunk_and_embed(normalized_content, active_embedder)
            results.append(
                IngestionResult(
                    document_id="dry-run",
                    external_id=loaded.external_id,
                    title=loaded.title,
                    status="created",
                    chunks_created=len(chunks),
                    chunks_total=len(chunks),
                    content_hash=doc_hash,
                    embedding_model=active_embedder.model_name,
                )
            )
        else:
            assert db is not None and user_id is not None
            results.append(
                ingest_document(
                    db=db,
                    user_id=user_id,
                    embedder=active_embedder,
                    title=loaded.title,
                    content=loaded.content,
                    external_id=loaded.external_id,
                    source_id=source_id,
                    mime_type=loaded.mime_type,
                    metadata=loaded.metadata,
                )
            )

    return results


def _resolve_cli_auth(
    access_token: Optional[str],
    email: Optional[str],
    password: Optional[str],
) -> tuple[Client, str]:
    """Authenticate a CLI user session via JWT or email/password using public ANON_KEY only."""
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials

    from backend.app.core.config import settings
    from backend.app.core.security import get_current_user
    from backend.app.db.client import get_user_db
    from supabase import ClientOptions, create_client

    token = access_token or os.environ.get("SUPABASE_USER_JWT")
    if token:
        try:
            current_user = get_current_user(
                HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
            )
        except HTTPException as exc:
            raise RuntimeError(
                f"JWT authentication failed ({exc.status_code}): {exc.detail}"
            ) from exc
        return get_user_db(current_user), str(current_user.user_id)

    if email and password:
        base_client = create_client(settings.SUPABASE_URL, settings.SUPABASE_ANON_KEY)
        auth_res = base_client.auth.sign_in_with_password(
            {"email": email, "password": password}
        )
        if not auth_res.session or not auth_res.user:
            raise RuntimeError("Supabase password sign-in did not return an active session.")
        session_token = auth_res.session.access_token
        user_id = str(auth_res.user.id)
        options = ClientOptions(headers={"Authorization": f"Bearer {session_token}"})
        user_client: Client = create_client(
            settings.SUPABASE_URL,
            settings.SUPABASE_ANON_KEY,
            options=options,
        )
        user_client.postgrest.auth(session_token)
        return user_client, user_id

    raise ValueError(
        "Authentication required unless --dry-run is enabled: provide --access-token "
        "(or SUPABASE_USER_JWT) or both --email and --password."
    )


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Ingest .md, .txt, or .pdf documents into the user-scoped RAG knowledge store."
    )
    parser.add_argument(
        "--path",
        required=True,
        help="Path to a .md, .txt, or .pdf file or directory to ingest recursively.",
    )
    parser.add_argument(
        "--source-id",
        default="local_upload",
        help="Source identifier stored on ingested document records (default: local_upload).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Load, chunk, and embed locally without writing to Supabase.",
    )
    parser.add_argument(
        "--access-token",
        default=None,
        help="Supabase user access JWT (defaults to SUPABASE_USER_JWT environment variable).",
    )
    parser.add_argument(
        "--email",
        default=None,
        help="Supabase user email for password sign-in (used when no access token is provided).",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="Supabase user password for password sign-in (used with --email).",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(argv)

    try:
        if args.dry_run:
            results = ingest_path(
                db=None,
                user_id=None,
                path=args.path,
                source_id=args.source_id,
                dry_run=True,
            )
        else:
            db, user_id = _resolve_cli_auth(
                access_token=args.access_token,
                email=args.email,
                password=args.password,
            )
            results = ingest_path(
                db=db,
                user_id=user_id,
                path=args.path,
                source_id=args.source_id,
                dry_run=False,
            )
    except Exception as exc:
        print(f"Ingestion failed: {exc}", file=sys.stderr)
        return 1

    print(json.dumps([asdict(item) for item in results], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
