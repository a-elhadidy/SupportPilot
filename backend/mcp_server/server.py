"""store-tools: a standalone MCP server over the Nile Gear store database.

Run it:
    python -m mcp_server.server                 # Streamable HTTP on :8765/mcp (used by the API)
    python -m mcp_server.server --stdio         # stdio, for Claude Desktop / Cursor

Every order tool takes customer_id and checks ownership; write tools only create PENDING
actions. When the SupportPilot backend calls this server it injects customer_id from the
logged-in session; the LLM never chooses it.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402

from app.db import init_db, session_scope  # noqa: E402
from app.tools import store_tools as st  # noqa: E402

mcp = MCPServer("store-tools", instructions=(
    "Tools over the Nile Gear sports store: help-center search, orders, shipments, refund "
    "eligibility and PENDING write actions (refunds, cancellations) that a human approves."))


def _run(fn, *args, **kwargs) -> dict[str, Any]:
    try:
        with session_scope() as db:
            return fn(db, *args, **kwargs).model_dump()
    except st.ToolError as exc:
        return {"error_code": exc.code, "error": exc.message}


@mcp.tool()
def search_help_center(query: str, top_k: int = 5) -> dict[str, Any]:
    """Hybrid search (BM25 + embeddings, reranked) over help-center articles. Returns chunks with
    scores and article ids."""
    return _run(st.search_help_center, query, max(1, min(top_k, 10)))


@mcp.tool()
def get_order(customer_id: int, order_id: int) -> dict[str, Any]:
    """Details of one order (items, totals, shipment). Only the customer's own orders."""
    return _run(st.get_order, customer_id, order_id)


@mcp.tool()
def list_customer_orders(customer_id: int, limit: int = 10) -> dict[str, Any]:
    """The customer's most recent orders."""
    return _run(st.list_customer_orders, customer_id, limit)


@mcp.tool()
def track_shipment(customer_id: int, order_id: int) -> dict[str, Any]:
    """Carrier, tracking number, tracking link and status for one of the customer's orders (mocked)."""
    return _run(st.track_shipment, customer_id, order_id)


@mcp.tool()
def check_refund_eligibility(customer_id: int, order_id: int) -> dict[str, Any]:
    """Whether the order can be refunded under policy, why, and the maximum amount."""
    return _run(st.check_refund_eligibility, customer_id, order_id)


@mcp.tool()
def create_refund_request(customer_id: int, order_id: int, amount: float, reason: str,
                          conversation_id: str | None = None) -> dict[str, Any]:
    """Create a PENDING refund request (never refunds directly). Returns the request id."""
    return _run(st.create_refund_request, customer_id, order_id, amount, reason, conversation_id)


@mcp.tool()
def cancel_order(customer_id: int, order_id: int, conversation_id: str | None = None) -> dict[str, Any]:
    """Create a PENDING cancellation. Shipped orders always need a human to approve."""
    return _run(st.cancel_order, customer_id, order_id, conversation_id)


@mcp.tool()
def update_shipping_address(customer_id: int, order_id: int, new_address: str,
                            conversation_id: str | None = None) -> dict[str, Any]:
    """Create a PENDING address change for an order that has not shipped."""
    return _run(st.update_shipping_address, customer_id, order_id, new_address, conversation_id)


@mcp.tool()
def create_ticket(customer_id: int, conversation_id: str, summary: str, priority: str = "normal") -> dict[str, Any]:
    """Open a support ticket for a human agent. priority: low | normal | high."""
    return _run(st.create_ticket, customer_id, conversation_id, summary, priority)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stdio", action="store_true")
    parser.add_argument("--host", default=os.getenv("MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("MCP_PORT", "8765")))
    args = parser.parse_args()
    init_db()
    if args.stdio:
        mcp.run("stdio")
        return
    # DNS-rebinding protection: only accept the Host names we expect (e.g. "mcp-server:8765" in Docker).
    from mcp.server.transport_security import TransportSecuritySettings

    hosts = os.getenv("MCP_ALLOWED_HOSTS", f"localhost:{args.port},127.0.0.1:{args.port}").split(",")
    security = TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                         allowed_hosts=[h.strip() for h in hosts if h.strip()])
    mcp.run("streamable-http", host=args.host, port=args.port, transport_security=security)


if __name__ == "__main__":
    main()
