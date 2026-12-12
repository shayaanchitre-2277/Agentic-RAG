"""
Deterministic corpus loader and seeder for evaluation/datasets/corpus_v0/ (Phase 2, M2.4).

Supports:
  - Offline in-memory chunking + embedding for zero-cost evaluation harness runs
  - Optional user-scoped Supabase persistence via existing M2.1 ingestion pipeline
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional
from uuid import UUID, uuid5

from backend.app.rag.chunking import chunk_text
from backend.app.rag.embedding import EmbeddingClient, get_embedder
from backend.app.rag.ingestion import ingest_document, load_document_from_path
from supabase import Client

DEFAULT_CORPUS_DIR = Path(__file__).resolve().parent / "corpus_v0"
DEFAULT_QUESTIONS_PATH = Path(__file__).resolve().parent / "questions_v0.json"
_EVAL_UUID_NAMESPACE = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")


@dataclass
class CorpusChunk:
    """In-memory chunk representation matching RetrievedChunk fields for offline eval."""

    chunk_id: UUID
    document_id: UUID
    source_id: str
    external_id: str
    title: str
    chunk_index: int
    content: str
    embedding: list[float]
    metadata: dict[str, Any] = field(default_factory=dict)


def load_questions(questions_path: Path | str = DEFAULT_QUESTIONS_PATH) -> list[dict[str, Any]]:
    """Load evaluation questions JSON from disk."""
    path = Path(questions_path)
    return json.loads(path.read_text(encoding="utf-8"))


def load_corpus_chunks(
    corpus_dir: Path | str = DEFAULT_CORPUS_DIR,
    embedder: Optional[EmbeddingClient] = None,
    *,
    source_id: str = "eval_corpus_v0",
) -> list[CorpusChunk]:
    """Load, chunk, and embed all markdown documents in ``corpus_dir`` deterministically."""
    target = Path(corpus_dir)
    if not target.exists() or not target.is_dir():
        raise FileNotFoundError(f"Corpus directory not found: {target}")

    files = sorted(p for p in target.glob("*.md") if p.is_file())
    if not files:
        raise ValueError(f"No markdown documents found in {target}")

    active_embedder = embedder if embedder is not None else get_embedder()
    all_chunks: list[CorpusChunk] = []

    for file_path in files:
        loaded = load_document_from_path(file_path)
        external_id = file_path.stem
        doc_uuid = uuid5(_EVAL_UUID_NAMESPACE, f"{source_id}:{external_id}")
        text_chunks = chunk_text(loaded.content)
        if not text_chunks:
            continue

        vectors = active_embedder.embed_texts([c.content for c in text_chunks])
        for text_chunk, vec in zip(text_chunks, vectors):
            chunk_uuid = uuid5(
                _EVAL_UUID_NAMESPACE,
                f"{source_id}:{external_id}:{text_chunk.chunk_index}",
            )
            all_chunks.append(
                CorpusChunk(
                    chunk_id=chunk_uuid,
                    document_id=doc_uuid,
                    source_id=source_id,
                    external_id=external_id,
                    title=loaded.title,
                    chunk_index=text_chunk.chunk_index,
                    content=text_chunk.content,
                    embedding=vec,
                    metadata={**loaded.metadata, **text_chunk.metadata},
                )
            )

    return all_chunks


def seed_local_db(
    db: Client,
    user_id: UUID | str,
    corpus_dir: Path | str = DEFAULT_CORPUS_DIR,
    embedder: Optional[EmbeddingClient] = None,
    *,
    source_id: str = "eval_corpus_v0",
) -> list[dict[str, Any]]:
    """Persist corpus_v0 documents into local Supabase via user-scoped M2.1 ingestion."""
    target = Path(corpus_dir)
    files = sorted(p for p in target.glob("*.md") if p.is_file())
    active_embedder = embedder if embedder is not None else get_embedder()

    outcomes: list[dict[str, Any]] = []
    for file_path in files:
        loaded = load_document_from_path(file_path)
        res = ingest_document(
            db=db,
            user_id=user_id,
            embedder=active_embedder,
            title=loaded.title,
            content=loaded.content,
            external_id=file_path.stem,
            source_id=source_id,
            mime_type=loaded.mime_type,
            metadata=loaded.metadata,
        )
        outcomes.append(asdict(res))
    return outcomes


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Load or seed evaluation corpus_v0.")
    parser.add_argument("--corpus-dir", default=str(DEFAULT_CORPUS_DIR))
    parser.add_argument("--dry-run", action="store_true", help="Chunk and embed in memory only.")
    args = parser.parse_args(argv)

    chunks = load_corpus_chunks(args.corpus_dir)
    print(f"Loaded {len(chunks)} chunks from {args.corpus_dir} (dry_run={args.dry_run}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
