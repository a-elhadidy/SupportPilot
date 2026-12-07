"""Hybrid search over help-center chunks, then reranking.

    query -> keyword ranking  (Postgres full-text on `tsv`, or BM25 in Python on SQLite) --\
          -> vector ranking   (pgvector cosine `<=>`, or numpy cosine on SQLite)        ---+-> RRF
    RRF top 20 -> reranker (LLM judge, or lexical coverage offline) -> top_k with 0-10 scores

The 0-10 reranker score is what the Knowledge agent compares to RETRIEVAL_MIN_SCORE to
decide between answering and saying "I'm not sure" + offering a human.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ArticleChunk, HelpArticle
from .embeddings import get_embedder
from .text import BM25, tokenize


@dataclass
class Hit:
    chunk_id: int
    article_id: int
    title: str
    heading: str
    text: str
    score: float = 0.0  # reranker score 0-10
    fused: float = 0.0  # RRF score
    ranks: dict = field(default_factory=dict)


@dataclass
class _Chunk:
    id: int
    article_id: int
    title: str
    heading: str
    text: str


class HybridRetriever:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._chunks: list[_Chunk] | None = None
        self._vecs: np.ndarray | None = None
        self._bm25: BM25 | None = None
        self.reranker: Any = None  # set lazily (needs the LLM layer)

    def invalidate(self) -> None:
        with self._lock:
            self._chunks, self._vecs, self._bm25 = None, None, None

    def _load(self, db: Session) -> list[_Chunk]:
        with self._lock:
            if self._chunks is None:
                rows = db.execute(select(ArticleChunk, HelpArticle.title)
                                  .join(HelpArticle, HelpArticle.id == ArticleChunk.article_id)
                                  .order_by(ArticleChunk.id)).all()
                self._chunks = [_Chunk(c.id, c.article_id, title, c.heading, c.text) for c, title in rows]
                dim = get_settings().embedding_dim
                self._vecs = (np.asarray([c.embedding or [0.0] * dim for c, _ in rows], dtype=np.float32)
                              if rows else np.zeros((0, dim), dtype=np.float32))
                self._bm25 = BM25([tokenize(f"{ch.title} {ch.title} {ch.heading} {ch.text}")
                                   for ch in self._chunks])
            return self._chunks

    # -- rankers ---------------------------------------------------------------------------
    def _python_rankings(self, query: str, qvec: np.ndarray) -> dict[str, list[int]]:
        assert self._bm25 is not None and self._vecs is not None and self._chunks is not None
        bm = self._bm25.scores(tokenize(query))
        dense = self._vecs @ qvec if len(self._vecs) else np.zeros(0)
        ids = [c.id for c in self._chunks]
        kw = [ids[i] for i in sorted(range(len(ids)), key=lambda i: -bm[i]) if bm[i] > 0][:30]
        vec = [ids[i] for i in np.argsort(-dense)[:30] if dense[i] > 0]
        return {"keyword": kw, "vector": vec}

    @staticmethod
    def _postgres_rankings(db: Session, query: str, qvec: np.ndarray) -> dict[str, list[int]]:
        qv = "[" + ",".join(f"{x:.6f}" for x in qvec) + "]"
        vec = [r[0] for r in db.execute(text(
            "SELECT id FROM article_chunks WHERE embedding IS NOT NULL "
            "ORDER BY embedding <=> CAST(:q AS vector) LIMIT 30"), {"q": qv})]
        terms = sorted({t for t in tokenize(query) if t.isalnum()})
        kw: list[int] = []
        if terms:
            tsq = " | ".join(terms)
            kw = [r[0] for r in db.execute(text(
                "SELECT id FROM article_chunks WHERE tsv @@ to_tsquery('english', :q) "
                "ORDER BY ts_rank_cd(tsv, to_tsquery('english', :q)) DESC LIMIT 30"), {"q": tsq})]
        return {"keyword": kw, "vector": vec}

    # -- public ------------------------------------------------------------------------------
    def candidates(self, db: Session, query: str, n: int = 20, rrf_k: int = 60) -> list[Hit]:
        chunks = self._load(db)
        if not chunks:
            return []
        qvec = get_embedder().embed([query])[0]
        rankings = (self._postgres_rankings(db, query, qvec) if db.bind and db.bind.dialect.name == "postgresql"
                    else self._python_rankings(query, qvec))
        by_id = {c.id: c for c in chunks}
        fused: dict[int, float] = {}
        ranks: dict[int, dict] = {}
        for name, ids in rankings.items():
            for r, cid in enumerate(ids):
                if cid not in by_id:
                    continue
                fused[cid] = fused.get(cid, 0.0) + 1.0 / (rrf_k + r + 1)
                ranks.setdefault(cid, {})[name] = r + 1
        top = sorted(fused, key=lambda c: -fused[c])[:n]
        return [Hit(c, by_id[c].article_id, by_id[c].title, by_id[c].heading, by_id[c].text,
                    fused=fused[c], ranks=ranks[c]) for c in top]

    def search(self, db: Session, query: str, top_k: int = 5, rerank: bool = True) -> list[Hit]:
        hits = self.candidates(db, query)
        if rerank and hits:
            if self.reranker is None:
                from .reranker import make_reranker

                self.reranker = make_reranker()
            hits = self.reranker.rerank(query, hits)
        else:
            for h in hits:
                h.score = round(h.fused * 300, 2)
        # At most two chunks per article keeps citations diverse.
        out: list[Hit] = []
        per_article: dict[int, int] = {}
        for h in hits:
            if per_article.get(h.article_id, 0) < 2:
                per_article[h.article_id] = per_article.get(h.article_id, 0) + 1
                out.append(h)
            if len(out) == top_k:
                break
        return out


_retriever: HybridRetriever | None = None


def get_retriever() -> HybridRetriever:
    global _retriever
    if _retriever is None:
        _retriever = HybridRetriever()
    return _retriever
