"""Help-center articles. Admins create/edit; each save queues a re-index job."""
from __future__ import annotations

import re

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..jobs import enqueue_reindex
from ..models import ArticleChunk, HelpArticle
from ..security import require_admin

router = APIRouter(prefix="/api/articles", dependencies=[Depends(require_admin)])


def _out(a: HelpArticle, chunks: int | None = None, body: bool = True) -> dict:
    d = {"id": a.id, "slug": a.slug, "title": a.title, "category": a.category,
         "updated_at": a.updated_at.isoformat(), "index_status": a.index_status,
         "indexed_at": a.indexed_at.isoformat() if a.indexed_at else None, "chunks": chunks}
    if body:
        d["body"] = a.body
    return d


@router.get("")
def list_articles(db: Session = Depends(get_db)):
    counts = dict(db.execute(select(ArticleChunk.article_id, func.count()).group_by(ArticleChunk.article_id)).all())
    return [_out(a, counts.get(a.id, 0), body=False)
            for a in db.scalars(select(HelpArticle).order_by(HelpArticle.category, HelpArticle.title))]


@router.get("/{article_id}")
def get_article(article_id: int, db: Session = Depends(get_db)):
    a = db.get(HelpArticle, article_id)
    if a is None:
        raise HTTPException(404, "Article not found")
    n = db.scalar(select(func.count()).select_from(ArticleChunk).where(ArticleChunk.article_id == a.id))
    return _out(a, n)


class ArticleIn(BaseModel):
    id: int | None = None
    title: str = Field(min_length=3, max_length=200)
    category: str = Field("general", max_length=60)
    body: str = Field(min_length=10, max_length=50_000)


def _slugify(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:100] or "article"


@router.post("")
def upsert_article(body: ArticleIn, background: BackgroundTasks, db: Session = Depends(get_db)):
    """Create (no id) or update (id) an article, then re-index it in the background."""
    if body.id is not None:
        a = db.get(HelpArticle, body.id)
        if a is None:
            raise HTTPException(404, "Article not found")
    else:
        slug, n = _slugify(body.title), 1
        while db.scalar(select(HelpArticle.id).where(HelpArticle.slug == slug)):
            n += 1
            slug = f"{_slugify(body.title)}-{n}"
        a = HelpArticle(slug=slug, body="")
        db.add(a)
    a.title, a.category, a.body = body.title.strip(), body.category.strip() or "general", body.body
    a.index_status = "queued"
    db.commit()
    how = enqueue_reindex(a.id, background)
    return {**_out(a), "job": how}


@router.delete("/{article_id}")
def delete_article(article_id: int, db: Session = Depends(get_db)):
    a = db.get(HelpArticle, article_id)
    if a is None:
        raise HTTPException(404, "Article not found")
    db.delete(a)
    db.commit()
    from ..rag.retriever import get_retriever

    get_retriever().invalidate()
    return {"ok": True}
