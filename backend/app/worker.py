"""Redis worker for re-indexing jobs:  python -m app.worker"""
from __future__ import annotations

import json
import logging

from .config import get_settings
from .jobs import QUEUE
from .rag.indexer import reindex_article

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("worker")


def main() -> None:
    import redis

    url = get_settings().redis_url
    if not url:
        raise SystemExit("REDIS_URL is not set")
    r = redis.Redis.from_url(url)
    log.info("Waiting for re-index jobs on %s", QUEUE)
    while True:
        item = r.blpop([QUEUE], timeout=30)
        if not item:
            continue
        job = json.loads(item[1])
        try:
            n = reindex_article(int(job["article_id"]))
            log.info("Re-indexed article %s (%d chunks)", job["article_id"], n)
        except Exception:
            log.exception("Job failed: %s", job)


if __name__ == "__main__":
    main()
