"""SupportPilot API.

    uvicorn app.main:app --reload --port 8000
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import admin, analytics, articles, customer
from .config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("supportpilot")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    if not s.is_postgres:
        # SQLite dev mode: create tables, seed the demo store and build the index on first run.
        from .seed import run

        log.info("Seed: %s", run(index=False))
    from .rag.indexer import ensure_index

    try:
        n = ensure_index()
        if n:
            log.info("Indexed %d help-center chunks", n)
    except Exception:
        log.exception("Help-center indexing failed; search may be empty")
    log.info("LLM: %s | tools: %s | agent mode: %s | critic: %s",
             "openai:" + s.llm_model if s.has_openai else "offline rules", s.tools_transport, s.agent_mode,
             s.use_critic)
    yield


app = FastAPI(title="SupportPilot API", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in get_settings().cors_origins.split(",")],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.include_router(customer.router)
app.include_router(admin.router)
app.include_router(articles.router)
app.include_router(analytics.router)


@app.get("/health")
def health():
    from sqlalchemy import text

    from .db import get_engine

    s = get_settings()
    db_ok = True
    try:
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "database": "postgres" if s.is_postgres else "sqlite",
            "db_ok": db_ok, "llm": s.llm_model if s.has_openai else "offline",
            "tools_transport": s.tools_transport, "redis": bool(s.redis_url)}
