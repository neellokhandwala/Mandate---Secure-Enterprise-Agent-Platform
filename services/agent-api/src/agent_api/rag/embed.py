"""Local CPU embeddings with sentence-transformers (BAAI/bge-small-en-v1.5, 384 dims, normalised)."""

from __future__ import annotations

import threading
from functools import lru_cache
from pathlib import Path

from mandate_common.settings import get_settings, repo_root

DIM = 384
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class Embedder:
    def __init__(self, model_name: str, cache_dir: str) -> None:
        from sentence_transformers import SentenceTransformer  # heavy import, keep lazy

        self.model_name = model_name
        self._model = SentenceTransformer(model_name, device="cpu", cache_folder=cache_dir)
        self._lock = threading.Lock()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            vecs = self._model.encode(texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
        return [v.tolist() for v in vecs]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([QUERY_PREFIX + text])[0]


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    cache = Path(s.hf_home)
    if not cache.is_absolute():
        cache = repo_root() / cache
    return Embedder(s.embedding_model, str(cache))


def to_pgvector(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"
