"""Embeddings: OpenAI text-embedding-3-small (shortened to EMBEDDING_DIM), or a deterministic
hashed bag-of-words when there is no API key (tests, CI, offline demos)."""
from __future__ import annotations

import hashlib
from functools import lru_cache
from typing import Protocol

import numpy as np

from ..config import get_settings
from .text import tokenize


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> np.ndarray: ...


def _normalize(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.where(n == 0, 1, n)


class HashEmbedder:
    """Hashed unigrams + bigrams. Not semantic, but similar wording -> similar vectors."""

    name = "hash"

    def __init__(self, dim: int):
        self.dim = dim

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        toks = tokenize(text)
        for feat in toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:], strict=False)]:
            h = int(hashlib.md5(feat.encode()).hexdigest(), 16)
            v[h % self.dim] += 1.0 if h & 1 else -1.0
        return v

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return _normalize(np.stack([self._vec(t) for t in texts]))


class OpenAIEmbedder:
    def __init__(self, client, model: str, dim: int):
        self.client, self.model, self.dim = client, model, dim
        self.name = model

    def embed(self, texts: list[str]) -> np.ndarray:
        out: list[list[float]] = []
        for i in range(0, len(texts), 96):
            resp = self.client.embeddings.create(model=self.model, input=texts[i:i + 96],
                                                 dimensions=self.dim)
            out.extend(d.embedding for d in sorted(resp.data, key=lambda d: d.index))
        return _normalize(np.asarray(out, dtype=np.float32))


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    if s.has_openai:
        from ..llm.openai_llm import make_client

        return OpenAIEmbedder(make_client(), s.embedding_model, s.embedding_dim)
    return HashEmbedder(s.embedding_dim)
