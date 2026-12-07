"""Tokenizer, BM25 and chunking (adapted from the OnePieceWiki RAG pipeline)."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

STOPWORDS = frozenset("""a an and are as at be been but by can could did do does for from had has have
he her him his how i if in into is it its me my of on or our she so that the their them then
there these they this to was we were what when where which who whom why will with you your
please hi hello thanks thank would like want need get got just about any""".split())
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_IRREGULAR = {"bought": "buy", "sent": "send", "paid": "pay", "broke": "break", "broken": "break",
              "shipped": "ship", "shipping": "ship", "returned": "return", "refunded": "refund"}


def stem(tok: str) -> str:
    if tok in _IRREGULAR:
        return _IRREGULAR[tok]
    if len(tok) > 5 and tok.endswith("ing"):
        return tok[:-3]
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith("ed"):
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("es") and tok[-3] in "sxz":
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


# Words customers use vs words the help center uses.
SYNONYMS = {"sneaker": "shoe", "trainer": "shoe", "footwear": "shoe", "boot": "shoe",
            "money": "refund", "reimburse": "refund", "parcel": "package", "delivery": "ship",
            "deliver": "ship", "arrive": "ship", "receiv": "ship", "receive": "ship", "late": "delay", "stolen": "lost",
            "busted": "damage", "damaged": "damage", "faulty": "fault", "defect": "fault",
            "defective": "fault", "fit": "size", "sizing": "size", "abroad": "international",
            "overseas": "international", "cancellation": "cancel", "guarantee": "warranty",
            "country": "international", "countrie": "international", "germany": "international",
            "uk": "international", "europe": "international", "mexico": "international",
            "france": "international", "australia": "international", "worldwide": "international"}


def tokenize(text: str) -> list[str]:
    out = []
    for t in _TOKEN_RE.findall(text.lower()):
        if t in STOPWORDS or (len(t) == 1 and not t.isdigit()):
            continue
        s = stem(t)
        out.append(SYNONYMS.get(s, SYNONYMS.get(t, s)))
    return out


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = (sum(self.len) / len(docs)) if docs else 0.0
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        s = [0.0] * len(self.tf)
        for t in set(query):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i, tf in enumerate(self.tf):
                f = tf.get(t)
                if f:
                    denom = f + self.k1 * (1 - self.b + self.b * self.len[i] / (self.avg or 1))
                    s[i] += idf * f * (self.k1 + 1) / denom
        return s


@dataclass
class ChunkDraft:
    position: int
    heading: str
    text: str


def chunk_article(body: str, max_chars: int = 900) -> list[ChunkDraft]:
    """One chunk per `## ` section; long sections split on paragraph boundaries."""
    sections: list[tuple[str, str]] = []
    heading, buf = "", list[str]()
    for line in body.splitlines():
        if line.startswith("## "):
            if "".join(buf).strip():
                sections.append((heading, "\n".join(buf).strip()))
            heading, buf = line[3:].strip(), []
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append((heading, "\n".join(buf).strip()))

    out: list[ChunkDraft] = []
    for heading, text in sections:
        paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        cur = ""
        for p in paras:
            if cur and len(cur) + len(p) > max_chars:
                out.append(ChunkDraft(len(out), heading, cur))
                cur = p
            else:
                cur = f"{cur}\n\n{p}" if cur else p
        if cur:
            out.append(ChunkDraft(len(out), heading, cur))
    return out
