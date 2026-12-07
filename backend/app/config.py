"""Settings, read from environment variables (and backend/.env when present).

Every external service is optional so the whole stack runs on a laptop with no keys:

  DATABASE_URL  unset -> SQLite file      set to postgresql+psycopg://... -> Postgres + pgvector
  REDIS_URL     unset -> in-process rate limiter and background tasks
  OPENAI_API_KEY unset -> deterministic offline LLM + hashed embeddings
  LANGFUSE_*    unset -> no external tracing (metrics are still stored in the database)
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    app_name: str = "SupportPilot"
    store_name: str = "Nile Gear"
    environment: str = "dev"

    database_url: str = f"sqlite:///{(BACKEND_DIR / 'storage' / 'supportpilot.db').as_posix()}"
    redis_url: str | None = None

    # Auth: the backend issues HS256 JWTs. The Next.js app (Auth.js) logs in with the
    # credentials provider and forwards the token on every API call.
    jwt_secret: str = "dev-only-secret-change-me-in-production-0123456789"
    jwt_ttl_minutes: int = 60 * 12

    # LLM
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    llm_model: str = "gpt-4o-mini"
    llm_judge_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 256  # text-embedding-3-* support shortened vectors
    force_offline_llm: bool = False

    # Agent policy
    refund_approval_threshold: float = 50.0  # refunds above this need a human
    refund_window_days: int = 30
    handoff_confidence: float = 0.45  # router confidence below this -> human
    retrieval_min_score: float = 3.0  # reranker score (0-10) below this -> "not sure"
    use_critic: bool = True
    agent_mode: str = "multi"  # multi (router + specialists) | single (one agent, all tools)

    # Tools: "inprocess" calls the store-tools functions directly; "mcp" talks to the
    # store-tools MCP server over Streamable HTTP at MCP_URL.
    tools_transport: str = "inprocess"
    mcp_url: str = "http://localhost:8765/mcp"

    # Limits
    max_message_chars: int = 2000
    rate_limit_per_minute: int = 20

    # Tracing
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str | None = None

    cors_origins: str = "http://localhost:3000"

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def has_openai(self) -> bool:
        key = (self.openai_api_key or "").strip()
        return bool(key) and not key.startswith("sk-your") and not self.force_offline_llm


@lru_cache
def get_settings() -> Settings:
    return Settings()
