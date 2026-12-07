"""The store-tools MCP server (in-process MCP client) and the RAG pipeline."""
from __future__ import annotations

import asyncio
import json

from langgraph.checkpoint.memory import InMemorySaver

from app.agents.runner import AgentRunner
from app.db import session_scope
from app.rag.retriever import get_retriever
from app.rag.text import chunk_article, tokenize
from app.tools import gateway
from app.tools.gateway import MCPGateway, ToolContext
from mcp_server.server import mcp

from .conftest import chat


def _call(name, args):
    from mcp import Client

    async def go():
        async with Client(mcp) as c:
            tools = await c.list_tools()
            res = await c.call_tool(name, args)
            return [t.name for t in tools.tools], res
    return asyncio.run(go())


def _payload(res) -> dict:
    data = res.structured_content
    if data:
        return data.get("result", data)
    return json.loads("".join(getattr(c, "text", "") for c in res.content))


def test_mcp_lists_all_tools():
    names, _ = _call("list_customer_orders", {"customer_id": 1})
    assert set(names) == {"search_help_center", "get_order", "list_customer_orders", "track_shipment",
                          "check_refund_eligibility", "create_refund_request", "cancel_order",
                          "update_shipping_address", "create_ticket"}


def test_mcp_ownership_enforced():
    _, res = _call("get_order", {"customer_id": 1, "order_id": 1050})
    assert _payload(res)["error_code"] == "not_found"
    _, ok = _call("get_order", {"customer_id": 2, "order_id": 1050})
    assert _payload(ok)["order_id"] == 1050


def test_mcp_write_tool_is_pending_only():
    _, res = _call("create_refund_request", {"customer_id": 1, "order_id": 1077, "amount": 50, "reason": "x"})
    p = _payload(res)
    assert p["status"] == "pending" and p["action_id"]


def test_agent_over_mcp_transport():
    gateway.set_gateway(MCPGateway(mcp))
    try:
        r = gateway.get_gateway().call("track_shipment", {"order_id": 1042}, ToolContext(customer_id=1))
        assert r.ok and r.data["order_id"] == 1042
        out = chat(AgentRunner(checkpointer=InMemorySaver()), "Where is my order #1042?")
        assert "Track it here" in out["content"]
    finally:
        gateway.set_gateway(None)


def test_chunking_by_heading():
    chunks = chunk_article("intro\n\n## A\nfirst para\n\n## B\nsecond")
    assert [c.heading for c in chunks] == ["", "A", "B"]


def test_tokenize_synonyms_and_stems():
    assert tokenize("Sneakers shipping") == ["shoe", "ship"]


EXPECTED = {
    "What's your return policy for shoes?": "returning-shoes",
    "How long does a refund take to show up on my card?": "refunds-timing",
    "Do you ship to Germany?": "international-shipping",
    "My parcel says delivered but I can't find it": "delayed-or-lost-packages",
    "What frame size bike should I get?": "sizing-equipment",
    "Is there a warranty on the Pro range?": "warranty",
    "Can I pay with Klarna?": "payment-methods",
    "How do I reset my password?": "account-and-password",
    "I was charged twice": "payment-problems",
    "Can I exchange shoes for a different size?": "exchanges",
}


def test_retrieval_hit_at_3():
    from app.models import HelpArticle

    with session_scope() as db:
        slug = {a.id: a.slug for a in db.query(HelpArticle)}
        hits = 0
        for q, want in EXPECTED.items():
            got = [slug[h.article_id] for h in get_retriever().search(db, q, top_k=3)]
            hits += want in got
    assert hits / len(EXPECTED) >= 0.9
