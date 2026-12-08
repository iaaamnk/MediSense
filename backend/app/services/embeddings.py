"""Replaceable embedding adapter with content-addressed cache and zero startup weight load."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import numpy as np

from backend.app.config import Settings

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize_for_rag(text: str) -> list[str]:
    """Lowercase alphanumeric tokenizer shared by BM25 and hash embeddings."""
    return _TOKEN_RE.findall(text.lower())


def _hash_embed(text: str, dim: int) -> list[float]:
    """Deterministic feature-hashing dense embedding (word unigrams + char trigrams)."""
    vec = np.zeros(dim, dtype=np.float32)
    tokens = tokenize_for_rag(text)
    for tok in tokens:
        idx = int(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).hexdigest(), 16) % dim
        vec[idx] += 1.0
        if len(tok) >= 3:
            for i in range(len(tok) - 2):
                tri = tok[i : i + 3]
                t_idx = (
                    int(hashlib.blake2b(tri.encode("utf-8"), digest_size=4).hexdigest(), 16) % dim
                )
                vec[t_idx] += 0.35
    norm = float(np.linalg.norm(vec))
    if norm > 0.0:
        vec /= norm
    return [round(float(x), 6) for x in vec]


class EmbeddingAdapter:
    """Lazy-loading embedding provider with content-hash + model-version disk cache."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._st_model = None

    @property
    def model_identifier(self) -> str:
        if self.settings.embedding_backend == "sentence_transformers":
            return f"st:{self.settings.embedding_model}"
        return f"hash-ngram-v1:{self.settings.embedding_dim}"

    def _cache_file(self, content_hash: str) -> Path:
        safe_model = re.sub(r"[^a-zA-Z0-9_.-]+", "_", self.model_identifier)
        return self.settings.cache_dir / f"emb_{content_hash}_{safe_model}.json"

    def _get_st_model(self):
        if self._st_model is None:
            from sentence_transformers import SentenceTransformer

            self._st_model = SentenceTransformer(self.settings.embedding_model)
        return self._st_model

    def embed_text(self, text: str, content_hash: str | None = None) -> tuple[list[float], bool]:
        """Return (embedding_vector, cache_hit) using content-hash + model cache."""
        digest = content_hash or hashlib.sha256(text.encode("utf-8")).hexdigest()
        cache_path = self._cache_file(digest)
        if cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(cached, list) and cached:
                    return cached, True
            except Exception:
                pass

        if self.settings.embedding_backend == "sentence_transformers":
            try:
                model = self._get_st_model()
                vec = model.encode(text, normalize_embeddings=True).tolist()
            except Exception:
                vec = _hash_embed(text, self.settings.embedding_dim)
        else:
            vec = _hash_embed(text, self.settings.embedding_dim)

        self.settings.cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(vec), encoding="utf-8")
        return vec, False
