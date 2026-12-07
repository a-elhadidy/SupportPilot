"""Every test gets a fresh SQLite database seeded with the demo store, the offline LLM and an
in-memory LangGraph checkpointer. Nothing touches the network."""
from __future__ import annotations

import json
import os

import pytest

os.environ["FORCE_OFFLINE_LLM"] = "true"
os.environ.pop("REDIS_URL", None)
os.environ.pop("OPENAI_API_KEY", None)


@pytest.fixture(autouse=True)
def fresh_store(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    monkeypatch.setenv("FORCE_OFFLINE_LLM", "true")
    monkeypatch.setenv("TOOLS_TRANSPORT", "inprocess")
    from langgraph.checkpoint.memory import InMemorySaver

    from app import llm, ratelimit
    from app.agents import runner
    from app.config import get_settings
    from app.db import reset_engine
    from app.rag import embeddings, retriever
    from app.seed import run
    from app.tools import gateway

    get_settings.cache_clear()
    embeddings.get_embedder.cache_clear()
    reset_engine()
    retriever._retriever = None
    llm.set_llm(None)
    gateway.set_gateway(None)
    ratelimit.reset()
    run()
    runner.set_runner(runner.AgentRunner(checkpointer=InMemorySaver()))
    yield
    runner.set_runner(None)
    reset_engine()


@pytest.fixture
def agent():
    from app.agents.runner import get_runner

    return get_runner()


def chat(agent, message: str, conversation_id: str | None = None, customer_id: int = 1) -> dict:
    """Run one turn; return the final message event plus the conversation id and steps."""
    out: dict = {"steps": []}
    for e in agent.run_turn(customer_id, message, conversation_id):
        if e["type"] == "conversation":
            out["conversation_id"] = e["id"]
        elif e["type"] == "step":
            out["steps"].append(e["label"])
        elif e["type"] in ("message", "notice", "error"):
            out.update(e)
    return out


def sse_events(text: str) -> list[dict]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
