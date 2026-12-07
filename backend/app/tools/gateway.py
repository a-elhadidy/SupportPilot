"""How agents call tools.

Agents see LLM-facing tool schemas that have NO customer_id or conversation_id argument:
the gateway injects both from the authenticated session, so a prompt injection cannot
point a tool at another customer.

Two transports with the same interface:
  InProcessGateway  calls app.tools.store_tools directly (default, tests, evals)
  MCPGateway        calls the store-tools MCP server over Streamable HTTP (TOOLS_TRANSPORT=mcp)
"""
from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from ..config import get_settings
from ..db import session_scope
from . import store_tools as st


# ------------------------------------------------------------- LLM-facing argument models
class OrderArgs(BaseModel):
    order_id: int = Field(description="The order number, e.g. 1042")


class ListOrdersArgs(BaseModel):
    limit: int = Field(10, description="How many recent orders to list (max 50)")


class RefundArgs(BaseModel):
    order_id: int = Field(description="The order number")
    amount: float = Field(description="Refund amount in USD; at most the eligible max_amount")
    reason: str = Field(description="Short reason in the customer's words")


class AddressArgs(BaseModel):
    order_id: int
    new_address: str = Field(description="Full new shipping address")


class SearchArgs(BaseModel):
    query: str
    top_k: int = 5


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args: type[BaseModel]
    writes: bool = False


TOOLS: dict[str, ToolSpec] = {t.name: t for t in [
    ToolSpec("search_help_center", "Search the Nile Gear help center articles.", SearchArgs),
    ToolSpec("get_order", "Get details, items and shipment for one of the customer's orders.", OrderArgs),
    ToolSpec("list_customer_orders", "List the customer's most recent orders.", ListOrdersArgs),
    ToolSpec("track_shipment", "Get carrier, tracking number, tracking link and status for an order.",
             OrderArgs),
    ToolSpec("check_refund_eligibility",
             "Check whether an order can be refunded under policy and the maximum amount.", OrderArgs),
    ToolSpec("create_refund_request",
             "Create a PENDING refund request. Never refunds directly; may need human approval.",
             RefundArgs, writes=True),
    ToolSpec("cancel_order", "Create a PENDING cancellation request for an order.", OrderArgs, writes=True),
    ToolSpec("update_shipping_address", "Create a PENDING shipping address change (processing orders only).",
             AddressArgs, writes=True),
]}

AGENT_TOOLS = {
    "knowledge": ["search_help_center"],
    "orders": ["get_order", "track_shipment", "list_customer_orders"],
    "billing": ["get_order", "list_customer_orders", "check_refund_eligibility", "create_refund_request",
                "cancel_order", "update_shipping_address"],
}
AGENT_TOOLS["single"] = list(TOOLS)


def openai_tool_schemas(names: list[str]) -> list[dict]:
    out = []
    for n in names:
        spec = TOOLS[n]
        schema = spec.args.model_json_schema()
        schema.pop("title", None)
        out.append({"type": "function", "function": {"name": n, "description": spec.description,
                                                       "parameters": schema}})
    return out


@dataclass
class ToolContext:
    customer_id: int
    conversation_id: str | None = None


@dataclass
class ToolResult:
    name: str
    args: dict
    ok: bool
    data: dict | None = None
    error_code: str | None = None
    error: str | None = None

    def as_dict(self) -> dict:
        return {"name": self.name, "args": self.args, "ok": self.ok, "data": self.data,
                "error_code": self.error_code, "error": self.error}


class InProcessGateway:
    transport = "inprocess"

    def call(self, name: str, args: dict, ctx: ToolContext) -> ToolResult:
        if name not in TOOLS:
            return ToolResult(name, args, False, error_code="unknown_tool", error=f"Unknown tool {name}")
        try:
            parsed = TOOLS[name].args.model_validate(args).model_dump()
        except Exception as exc:
            return ToolResult(name, args, False, error_code="bad_args", error=str(exc)[:300])
        try:
            with session_scope() as db:
                data = _dispatch(db, name, parsed, ctx)
            return ToolResult(name, parsed, True, data=data)
        except st.ToolError as exc:
            return ToolResult(name, parsed, False, error_code=exc.code, error=exc.message)


def _dispatch(db, name: str, a: dict, ctx: ToolContext) -> dict:
    cid, conv = ctx.customer_id, ctx.conversation_id
    match name:
        case "search_help_center":
            r: BaseModel = st.search_help_center(db, a["query"], a.get("top_k", 5))
        case "get_order":
            r = st.get_order(db, cid, a["order_id"])
        case "list_customer_orders":
            r = st.list_customer_orders(db, cid, a.get("limit", 10))
        case "track_shipment":
            r = st.track_shipment(db, cid, a["order_id"])
        case "check_refund_eligibility":
            r = st.check_refund_eligibility(db, cid, a["order_id"])
        case "create_refund_request":
            r = st.create_refund_request(db, cid, a["order_id"], a["amount"], a["reason"], conv)
        case "cancel_order":
            r = st.cancel_order(db, cid, a["order_id"], conv)
        case "update_shipping_address":
            r = st.update_shipping_address(db, cid, a["order_id"], a["new_address"], conv)
        case _:
            raise st.ToolError("unknown_tool", name)
    return r.model_dump()


class MCPGateway:
    """Calls the standalone store-tools MCP server. customer_id is still injected here."""

    transport = "mcp"

    def __init__(self, server: Any):
        self.server = server  # URL string, or an MCPServer instance (in-process, for tests)

    def call(self, name: str, args: dict, ctx: ToolContext) -> ToolResult:
        if name not in TOOLS:
            return ToolResult(name, args, False, error_code="unknown_tool", error=f"Unknown tool {name}")
        try:
            parsed = TOOLS[name].args.model_validate(args).model_dump()
        except Exception as exc:
            return ToolResult(name, args, False, error_code="bad_args", error=str(exc)[:300])
        full = dict(parsed)
        if name != "search_help_center":
            full["customer_id"] = ctx.customer_id
        if TOOLS[name].writes and ctx.conversation_id:
            full["conversation_id"] = ctx.conversation_id
        payload = _run_async(self._call(name, full))
        if payload.get("error_code"):
            return ToolResult(name, parsed, False, error_code=payload["error_code"], error=payload.get("error"))
        return ToolResult(name, parsed, True, data=payload)

    async def _call(self, name: str, arguments: dict) -> dict:
        from mcp import Client

        async with Client(self.server) as client:
            res = await client.call_tool(name, arguments)
        data = res.structured_content
        if data:
            return data.get("result", data) if isinstance(data, dict) else {"result": data}
        text = "".join(getattr(c, "text", "") for c in res.content)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"error_code": "mcp_error", "error": text[:300]}


def _run_async(coro):
    """Run a coroutine from sync code, even if this thread already has an event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box: dict = {}
    t = threading.Thread(target=lambda: box.setdefault("v", asyncio.run(coro)))
    t.start()
    t.join()
    return box["v"]


_gateway: InProcessGateway | MCPGateway | None = None


def get_gateway() -> InProcessGateway | MCPGateway:
    global _gateway
    if _gateway is None:
        s = get_settings()
        _gateway = MCPGateway(s.mcp_url) if s.tools_transport == "mcp" else InProcessGateway()
    return _gateway


def set_gateway(gw: InProcessGateway | MCPGateway | None) -> None:
    global _gateway
    _gateway = gw
