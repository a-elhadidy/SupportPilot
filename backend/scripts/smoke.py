"""End-to-end smoke test against whatever DATABASE_URL points at (used in CI with Postgres +
pgvector, after `alembic upgrade head && python -m app.seed`). Exits non-zero on failure."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agents.runner import AgentRunner, pending_actions  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.rag.retriever import get_retriever  # noqa: E402


def turn(agent: AgentRunner, msg: str, conv: str | None = None, customer: int = 1) -> dict:
    out: dict = {}
    for e in agent.run_turn(customer, msg, conv):
        if e["type"] == "conversation":
            out["conv"] = e["id"]
        elif e["type"] in ("message", "error", "notice"):
            out.update(e)
    return out


def main() -> int:
    print("database:", get_settings().database_url.split("@")[-1])
    with session_scope() as db:
        hits = get_retriever().search(db, "return policy for shoes", top_k=3)
    assert hits and "footwear" in hits[0].title.lower(), hits
    agent = AgentRunner()
    r = turn(agent, "Where is my order #1042?")
    assert "Track it here" in r.get("content", ""), r
    r = turn(agent, "What's your return policy for shoes?")
    assert r.get("citations"), r
    r = turn(agent, "Refund my order #1077, it arrived broken")
    assert r.get("status") == "waiting_approval", r
    [action] = pending_actions(r["conv"])
    res = agent.resume(action.id, True, "ci@nilegear.example")
    assert "approved your refund" in res["message"]["content"], res
    r = turn(agent, "Where is order #1050?")
    assert "No order #1050" in r.get("content", ""), r
    print("smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
