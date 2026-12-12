"""
Embedding client protocol, offline deterministic fake embedder, lazy local BGE embedder,
and configuration-driven factory.
"""

from __future__ import annotations

import hashlib
import math
import os
import random
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from backend.app.core.config import settings


@runtime_checkable
class EmbeddingClient(Protocol):
    """Protocol for synchronous text embedding providers returning unit-normalized vectors."""

    model_name: str
    dimensions: int

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a list of strings into L2-normalized float vectors."""
        ...


class FakeEmbedder:
    """
    Deterministic offline embedder producing unit-normalized vectors seeded by SHA-256.

    Intended for zero-cost unit tests and offline development without PyTorch weights.
    """

    def __init__(
        self,
        model_name: str = "fake-bge-small-en-v1.5",
        dimensions: int = 384,
    ) -> None:
        if dimensions <= 0:
            raise ValueError(f"Embedding dimensions must be positive, got {dimensions}")
        self.model_name = model_name
        self.dimensions = dimensions

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        results: list[list[float]] = []
        for text in texts:
            seed = hashlib.sha256(text.encode("utf-8")).digest()
            rng = random.Random(seed)
            vec = [rng.gauss(0.0, 1.0) for _ in range(self.dimensions)]
            norm = math.sqrt(sum(v * v for v in vec))
            if norm <= 0.0:
                unit_vec = [1.0] + [0.0] * (self.dimensions - 1)
            else:
                unit_vec = [float(v / norm) for v in vec]
            results.append(unit_vec)
        return results


class SentenceTransformerEmbedder:
    """
    Lazy-loaded local SentenceTransformer embedder (default: BAAI/bge-small-en-v1.5, 384-dim).

    Routes Hugging Face, PyTorch, and SentenceTransformers cache directories to ``cache_dir``
    and defers importing ``sentence_transformers`` until the first non-empty ``embed_texts`` call.
    """

    def __init__(
        self,
        model_name: str = settings.EMBEDDING_MODEL,
        dimensions: int = settings.EMBEDDING_DIMENSIONS,
        cache_dir: str = settings.HF_CACHE_DIR,
    ) -> None:
        if dimensions <= 0:
            raise ValueError(f"Embedding dimensions must be positive, got {dimensions}")
        self.model_name = model_name
        self.dimensions = dimensions
        self.cache_dir = cache_dir
        self._model: Any = None

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model

        cache_path = Path(self.cache_dir)
        cache_path.mkdir(parents=True, exist_ok=True)
        resolved_cache = str(cache_path)

        os.environ["HF_HOME"] = resolved_cache
        os.environ["TORCH_HOME"] = resolved_cache
        os.environ["SENTENCE_TRANSFORMERS_HOME"] = resolved_cache

        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(self.model_name, cache_folder=resolved_cache)
        actual_dim = model.get_sentence_embedding_dimension()
        if actual_dim != self.dimensions:
            raise ValueError(
                f"Embedding dimension mismatch for '{self.model_name}': "
                f"expected {self.dimensions}, got {actual_dim}"
            )
        self._model = model
        return self._model

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        model = self._load_model()
        vectors = model.encode(
            texts,
            normalize_embeddings=True,
            convert_to_numpy=True,
        )
        return [[float(x) for x in row] for row in vectors]


def get_embedder() -> EmbeddingClient:
    """Factory returning the configured EmbeddingClient based on settings.EMBEDDING_PROVIDER."""
    provider = settings.EMBEDDING_PROVIDER.lower().strip()
    if provider == "fake":
        return FakeEmbedder(dimensions=settings.EMBEDDING_DIMENSIONS)
    if provider in {"local", "sentence_transformers"}:
        return SentenceTransformerEmbedder(
            model_name=settings.EMBEDDING_MODEL,
            dimensions=settings.EMBEDDING_DIMENSIONS,
            cache_dir=settings.HF_CACHE_DIR,
        )
    raise ValueError(
        f"Unsupported EMBEDDING_PROVIDER: '{provider}'. "
        "Supported: 'fake', 'local', 'sentence_transformers'"
    )
