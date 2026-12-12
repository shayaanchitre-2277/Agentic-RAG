"""
RAG primitives package: deterministic chunking and embedding abstractions.
"""

from backend.app.rag.chunking import (
    TextChunk,
    chunk_text,
    estimate_token_count,
    sha256_hash,
)

__all__ = [
    "TextChunk",
    "chunk_text",
    "estimate_token_count",
    "sha256_hash",
]
