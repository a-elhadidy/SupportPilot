"""Rerankers score (query, passage) pairs 0-10.

LLMReranker   one structured-output call scoring all ~20 candidates (needs OPENAI_API_KEY)
LexicalReranker  IDF-weighted coverage of the query terms by the passage (offline)
"""
from __future__ import annotations

import logging
import math
from collections import Counter

from pydantic import BaseModel

from ..config import get_settings
from .retriever import Hit
from .text import tokenize

log = logging.getLogger(__name__)


class LexicalReranker:
    name = "lexical"

    def rerank(self, query: str, hits: list[Hit]) -> list[Hit]:
        q = set(tokenize(query))
        if not q or not hits:
            return hits
        docs = [set(tokenize(f"{h.title} {h.heading} {h.text}")) for h in hits]
        df = Counter(t for d in docs for t in d)
        n = len(docs)
        idf = {t: math.log(1 + (n + 1) / (df.get(t, 0) + 0.5)) for t in q}
        total = sum(idf.values())
        for h, d in zip(hits, docs, strict=True):
            title = set(tokenize(f"{h.title} {h.heading}"))
            cover = sum(idf[t] for t in q if t in d) / total
            title_bonus = sum(idf[t] for t in q if t in title) / total
            h.score = round(min(10.0, 7.5 * cover + 3.0 * title_bonus), 2)
        return sorted(hits, key=lambda h: (-h.score, -h.fused))


class _Score(BaseModel):
    id: int
    score: float


class RerankScores(BaseModel):
    scores: list[_Score]


RERANK_PROMPT = """You grade help-center passages for a customer-support assistant.
For each numbered passage give a relevance score from 0 to 10:
10 = directly answers the customer's question; 6-9 = contains key facts; 3-5 = related; 0-2 = not useful.
Return a score for every passage id."""


class LLMReranker:
    name = "llm"

    def __init__(self, llm):
        self.llm = llm

    def rerank(self, query: str, hits: list[Hit]) -> list[Hit]:
        prompt = f"Question: {query}\n\nPassages:\n" + "\n\n".join(
            f"[{i}] {h.title} - {h.heading}\n{h.text[:700]}" for i, h in enumerate(hits, 1))
        try:
            res = self.llm.structured(RERANK_PROMPT, prompt, RerankScores, task="rerank")
            scores = {s.id: max(0.0, min(10.0, s.score)) for s in res.scores}
        except Exception as exc:  # keep hybrid order on failure
            log.warning("LLM rerank failed (%s); falling back to lexical", exc)
            return LexicalReranker().rerank(query, hits)
        for i, h in enumerate(hits, 1):
            h.score = scores.get(i, 0.0)
        return sorted(hits, key=lambda h: (-h.score, -h.fused))


def make_reranker():
    if get_settings().has_openai:
        from ..llm import get_llm

        return LLMReranker(get_llm())
    return LexicalReranker()
