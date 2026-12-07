"""Background re-indexing jobs.

With REDIS_URL the job id goes on a Redis list and `python -m app.worker` processes it (so
slow embedding calls never block the API). Without Redis, FastAPI BackgroundTasks run it in
the API process. Status is tracked on help_articles.index_status either way.
"""
from __future__ import annotations

import json
import logging

from fastapi import BackgroundTasks

from .config import get_settings

log = logging.getLogger(__name__)
QUEUE = "supportpilot:reindex"


def enqueue_reindex(article_id: int, background: BackgroundTasks | None = None) -> str:
    url = get_settings().redis_url
    if url:
        try:
            import redis

            redis.Redis.from_url(url).rpush(QUEUE, json.dumps({"article_id": article_id}))
            return "redis"
        except Exception as exc:
            log.warning("Redis unavailable (%s); indexing in-process", exc)
    from .rag.indexer import reindex_article

    if background is not None:
        background.add_task(reindex_article, article_id)
        return "background"
    reindex_article(article_id)
    return "inline"
