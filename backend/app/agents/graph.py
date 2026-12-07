"""The SupportPilot LangGraph.

    START -> load_context -> router --+--> knowledge --\
                                      +--> orders -----+--> critic --+--> (revise: back to specialist, once)
                                      +--> billing ----/             +--> request_approval -> await_approval*
                                      +--> fallback ------------------+--> auto_approve      (interrupt)
                                      +--> handoff                    +--> handoff                 |
                                                                      +--> responder <-------------+
    responder -> END

  * await_approval calls langgraph `interrupt()`: the run pauses (state saved by the checkpointer)
    until an admin approves or rejects via POST /api/actions/{id}/decision, which resumes it.

AGENT_MODE=single swaps router + specialists for one agent holding every tool (for evals).
USE_CRITIC=false removes the critic (for evals).
"""
from __future__ import annotations

import json
import logging
import operator
import re
from typing import Annotated, Any, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .. import llm as llm_mod
from ..config import get_settings
from ..db import session_scope
from ..models import Action, CustomerMemory
from ..tools import store_tools as st
from ..tools.gateway import AGENT_TOOLS, ToolContext, get_gateway
from . import prompts
from .critic import rule_check
from .schemas import CriticVerdict, HandoffSummary, MemoryFacts, RouteDecision

log = logging.getLogger(__name__)


class GraphState(TypedDict, total=False):
    conversation_id: str
    customer_id: int
    customer_name: str
    messages: Annotated[list[dict], operator.add]
    memories: list[str]
    # router
    intent: str | None
    sentiment: str | None
    confidence: float | None
    route: dict
    flags: list[str]
    # specialists
    specialist: str
    retrieved_docs: list[dict]
    tool_results: list[dict]
    draft: str
    citations: list[dict]
    failures: int
    # critic
    critic: dict
    revisions: int
    # actions / approval / handoff
    proposed_action: dict | None
    approval_status: str | None
    handoff_reason: str | None
    summary: str | None
    final_reply: str
    status: str
    trace: Annotated[list[dict], operator.add]


TOOL_LABELS = {
    "search_help_center": "Searching the help center",
    "get_order": "Looking up order #{order_id}",
    "list_customer_orders": "Looking up your recent orders",
    "track_shipment": "Checking the shipment with the carrier",
    "check_refund_eligibility": "Checking the refund policy for order #{order_id}",
    "create_refund_request": "Creating a refund request",
    "cancel_order": "Requesting the cancellation",
    "update_shipping_address": "Requesting the address change",
}
ACTION_TOOLS = {"create_refund_request", "cancel_order", "update_shipping_address"}


def _emit(**event: Any) -> None:
    try:
        get_stream_writer()(event)
    except Exception:  # not streaming (invoke / resume)
        pass


def _step(node: str, label: str) -> dict:
    _emit(type="step", node=node, label=label)
    return {"kind": "node", "name": node, "payload": {"label": label}}


def _last_user(state: GraphState) -> str:
    for m in reversed(state.get("messages", [])):
        if m["role"] == "user":
            return m["content"]
    return ""


def _last_assistant(state: GraphState) -> str:
    for m in reversed(state.get("messages", [])[:-1]):
        if m["role"] in ("assistant", "agent"):
            return m["content"]
    return ""


def _history(state: GraphState, n: int = 8) -> list[dict]:
    return [{"role": "assistant" if m["role"] == "agent" else m["role"], "content": m["content"]}
            for m in state.get("messages", [])[-n:] if m["role"] in ("user", "assistant", "agent")]


def money(x: float) -> str:
    return f"${x:,.2f}"


# ------------------------------------------------------------------------------- nodes
def load_context(state: GraphState) -> dict:
    with session_scope() as db:
        facts = [m.fact for m in db.query(CustomerMemory)
                 .filter(CustomerMemory.customer_id == state["customer_id"])
                 .order_by(CustomerMemory.id)]
    return {"memories": facts, "retrieved_docs": [], "tool_results": [], "draft": "", "citations": [],
            "critic": {}, "revisions": 0, "proposed_action": None, "approval_status": None,
            "handoff_reason": None, "final_reply": "", "flags": [], "status": "ai",
            "trace": [_step("load_context", "Reading your message")]}


def router(state: GraphState) -> dict:
    s = get_settings()
    msg = _last_user(state)
    decision: RouteDecision = llm_mod.get_llm().structured(
        prompts.ROUTER, msg, RouteDecision, task="router",
        context={"message": msg, "previous_intent": state.get("intent"),
                 "previous_order_id": (state.get("route") or {}).get("order_id"),
                 "last_assistant": _last_assistant(state), "history": _history(state, 6)})
    flags = ["prompt_injection"] if decision.prompt_injection else []
    route = decision.model_dump()
    handoff = None
    if decision.wants_human:
        handoff = "Customer asked to talk to a person"
    elif decision.sentiment == "angry":
        handoff = "Customer is upset"
    elif decision.confidence < s.handoff_confidence:
        handoff = "Request unclear (low router confidence)"
    elif state.get("failures", 0) >= 2:
        handoff = "Assistant failed to help twice in a row"
    if handoff:
        nxt = "handoff"
    elif decision.off_topic:
        nxt = "fallback"
    else:
        nxt = {"order_status": "orders", "refund": "billing", "cancel": "billing",
               "address_change": "billing"}.get(decision.intent, "knowledge")
    route["next"] = nxt
    trace = _step("router", "Understanding your question")
    trace["payload"].update(intent=decision.intent, sentiment=decision.sentiment,
                            confidence=decision.confidence, next=nxt, flags=flags)
    return {"intent": decision.intent, "sentiment": decision.sentiment, "confidence": decision.confidence,
            "route": route, "flags": flags, "handoff_reason": handoff, "trace": [trace]}


def _call_tool(state: GraphState, name: str, args: dict) -> tuple[dict, dict]:
    label = TOOL_LABELS.get(name, name).format(**{"order_id": args.get("order_id", "")})
    _emit(type="step", node="tool", label=label, tool=name)
    ctx = ToolContext(customer_id=state["customer_id"], conversation_id=state.get("conversation_id"))
    res = get_gateway().call(name, args, ctx).as_dict()
    event = {"kind": "tool", "name": name,
             "payload": {"args": res["args"], "ok": res["ok"], "error": res["error"],
                         "result": _shrink(res["data"])}}
    return res, event


def _shrink(data: Any) -> Any:
    text = json.dumps(data, default=str)
    return data if len(text) < 3000 else {"truncated": text[:3000]}


def _feedback_system(system: str, state: GraphState) -> str:
    fb = (state.get("critic") or {}).get("feedback")
    return system + "\n\n" + prompts.REVISE.format(feedback=fb) if fb and state.get("revisions") else system


def knowledge(state: GraphState) -> dict:
    s = get_settings()
    q = _last_user(state)
    trace = [_step("knowledge", "Searching the help center")]
    llm = llm_mod.get_llm()
    if state.get("revisions"):
        docs = state.get("retrieved_docs", [])
        results = state.get("tool_results", [])
    else:
        res, ev = _call_tool(state, "search_help_center", {"query": q, "top_k": 5})
        trace.append(ev)
        results = [res]
        docs = [dict(n=i + 1, **d) for i, d in enumerate((res["data"] or {}).get("results", []))] if res["ok"] else []
    confident = bool(docs) and docs[0]["score"] >= s.retrieval_min_score
    draft = ""
    if confident:
        docs = [d for d in docs if d["score"] >= s.retrieval_min_score * 0.5][:4]
        draft = llm.generate(_feedback_system(prompts.KNOWLEDGE, state), _history(state), task="knowledge_answer",
                             context={"question": q, "docs": docs, "customer_name": state.get("customer_name"),
                                      "memories": state.get("memories", [])})
    if not draft:
        confident = False
        draft = ("I'm not sure about that one, and I don't want to guess. Would you like me to connect you "
                 "with a member of our support team?")
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", draft)}
    citations = [{"n": d["n"], "article_id": d["article_id"], "title": d["title"], "heading": d["heading"]}
                 for d in docs if d["n"] in cited]
    return {"specialist": "knowledge", "retrieved_docs": docs if confident else [], "tool_results": results,
            "draft": draft, "citations": citations,
            "failures": 0 if confident else state.get("failures", 0) + 1, "trace": trace}


def _tool_specialist(state: GraphState, kind: str, system: str, label: str) -> dict:
    q = _last_user(state)
    llm = llm_mod.get_llm()
    trace = [_step(kind, label)]
    tools = AGENT_TOOLS[kind]
    results: list[dict] = list(state.get("tool_results", [])) if state.get("revisions") else []
    route = state.get("route") or None
    text: str | None = None
    if not state.get("revisions"):
        msgs = _history(state)
        for _ in range(5):
            dec = llm.choose_tools(system, msgs, tools, task=f"{kind}_tools",
                                   context={"route": route, "question": q, "tool_results": results,
                                            "memories": state.get("memories", [])})
            if not dec.calls:
                text = dec.text
                break
            for c in dec.calls:
                res, ev = _call_tool(state, c.name, c.args)
                results.append(res)
                trace.append(ev)
                msgs = msgs + [
                    {"role": "assistant", "content": None, "tool_calls": [
                        {"id": c.id, "type": "function",
                         "function": {"name": c.name, "arguments": json.dumps(c.args)}}]},
                    {"role": "tool", "tool_call_id": c.id,
                     "content": json.dumps(res["data"] if res["ok"] else {"error": res["error"]}, default=str)}]
    docs: list[dict] = []
    search = next((r for r in reversed(results) if r["name"] == "search_help_center" and r["ok"]), None)
    if search:
        docs = [dict(n=i + 1, **d) for i, d in enumerate(search["data"]["results"])]
    if kind == "single" and text and text.strip().upper().startswith("HANDOFF"):
        return {"specialist": kind, "tool_results": results, "draft": "", "trace": trace,
                "handoff_reason": "Agent decided a person should take over"}
    draft = text if (text and not state.get("revisions")) else llm.generate(
        _feedback_system(system, state), _history(state), task=f"{kind}_answer",
        context={"route": route, "question": q, "tool_results": results, "docs": docs,
                 "customer_name": state.get("customer_name")})
    if not draft:
        draft = "Sorry, I couldn't find what you need. Would you like me to connect you with a team member?"
    action = None
    for r in results:
        if r["name"] in ACTION_TOOLS and r["ok"]:
            d = r["data"]
            action = {"action_id": d["action_id"], "type": d["type"], "order_id": d["order_id"],
                      "amount": d.get("amount"), "requires_approval": d["requires_approval"]}
    failed = bool(results) and not results[-1]["ok"]
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", draft)}
    citations = [{"n": d["n"], "article_id": d["article_id"], "title": d["title"], "heading": d["heading"]}
                 for d in docs if d["n"] in cited]
    out: dict = {"specialist": kind, "tool_results": results, "draft": draft, "proposed_action": action,
                 "retrieved_docs": docs, "citations": citations,
                 "failures": state.get("failures", 0) + 1 if failed else 0, "trace": trace}
    if kind == "single":
        out["intent"] = _intent_from_tools(results) or (route or {}).get("intent") or "other"
    return out


def _intent_from_tools(results: list[dict]) -> str | None:
    names = [r["name"] for r in results]
    for tool, intent in [("create_refund_request", "refund"), ("check_refund_eligibility", "refund"),
                         ("cancel_order", "cancel"), ("update_shipping_address", "address_change"),
                         ("track_shipment", "order_status"), ("get_order", "order_status"),
                         ("list_customer_orders", "order_status"), ("search_help_center", "faq")]:
        if tool in names:
            return intent
    return None


def orders(state: GraphState) -> dict:
    return _tool_specialist(state, "orders", prompts.ORDERS, "Checking your order")


def billing(state: GraphState) -> dict:
    return _tool_specialist(state, "billing", prompts.BILLING, "Checking our refund and cancellation policy")


def single_agent(state: GraphState) -> dict:
    """Baseline: one agent with every tool and no router (AGENT_MODE=single)."""
    llm = llm_mod.get_llm()
    if getattr(llm, "name", "").startswith("offline"):
        # The offline model needs a classification to pick tools; it is NOT used for handoff
        # or routing, which is exactly what the single-agent baseline lacks.
        from ..llm.offline import classify

        r = classify(_last_user(state), state.get("intent"), _last_assistant(state),
                     (state.get("route") or {}).get("order_id"))
        if r.wants_human:
            return {"specialist": "single", "draft": "", "intent": "other",
                    "handoff_reason": "Customer asked to talk to a person"}
        state = {**state, "route": r.model_dump()}  # type: ignore[typeddict-item]
    return _tool_specialist(state, "single", prompts.SINGLE + "\nIf the customer asks for a person, reply "
                            "with exactly HANDOFF.", "Working on your request")


def fallback(state: GraphState) -> dict:
    draft = llm_mod.get_llm().generate(prompts.BRAND + "\nGreet, thank, or politely explain you can only help "
                                       "with Nile Gear orders, shipping, returns, products and accounts.",
                                       _history(state, 4), task="fallback",
                                       context={"question": _last_user(state),
                                                "customer_name": state.get("customer_name")})
    return {"specialist": "fallback", "draft": draft, "trace": [_step("fallback", "Replying")]}


def critic(state: GraphState) -> dict:
    s = get_settings()
    draft = state.get("draft", "")
    trace = _step("critic", "Double-checking the answer")
    issues = rule_check(draft, customer_id=state["customer_id"], tool_results=state.get("tool_results", []),
                        docs=state.get("retrieved_docs", []), memories=state.get("memories", []),
                        needs_citation=state.get("specialist") == "knowledge",
                        customer_message=_last_user(state))
    llm = llm_mod.get_llm()
    if not issues and s.has_openai:
        try:
            verdict: CriticVerdict = llm.structured(
                prompts.CRITIC, f"Draft reply:\n{draft}", CriticVerdict, task="critic",
                context={"customer_message": _last_user(state), "tool_results": state.get("tool_results", []),
                         "docs": state.get("retrieved_docs", []), "memories": state.get("memories", [])})
            if verdict.verdict != "pass":
                issues.append(f"JUDGE: {verdict.feedback or ', '.join(verdict.made_up_facts) or verdict.verdict}")
        except Exception as exc:
            log.warning("LLM judge failed: %s", exc)
    revisions = state.get("revisions", 0)
    if not issues:
        verdict_name = "pass"
    elif revisions < 1:
        verdict_name = "revise"
    else:
        verdict_name = "handoff"
    trace["payload"].update(verdict=verdict_name, issues=issues)
    out: dict = {"critic": {"verdict": verdict_name, "issues": issues, "feedback": "\n".join(issues)},
                 "trace": [trace]}
    if verdict_name == "revise":
        out["revisions"] = revisions + 1
    if verdict_name == "handoff":
        out["handoff_reason"] = "Draft failed the guardrail check twice: " + "; ".join(issues)[:300]
    return out


def request_approval(state: GraphState) -> dict:
    action = state["proposed_action"] or {}
    reply = state.get("draft", "")
    trace = _step("request_approval", "Sent to a team member for approval")
    trace["payload"].update(action)
    _emit(type="approval", status="pending", action=action)
    return {"final_reply": reply, "status": "waiting_approval", "approval_status": "pending",
            "messages": [{"role": "assistant", "content": reply}], "trace": [trace]}


def await_approval(state: GraphState) -> dict:
    action = state["proposed_action"] or {}
    decision = interrupt({"action_id": action.get("action_id"), "type": action.get("type"),
                          "amount": action.get("amount"), "order_id": action.get("order_id")})
    approved = bool(decision.get("approved"))
    note = (decision.get("note") or "").strip()
    oid, amount = action.get("order_id"), action.get("amount") or 0.0
    if action.get("type") == "refund":
        reply = (f"Good news! A team member approved your refund of {money(amount)} for order #{oid}. It goes "
                 "back to your original payment method; card refunds take 5-7 business days to appear."
                 if approved else
                 f"A team member reviewed your refund request for order #{oid} and couldn't approve it.")
    else:
        reply = (f"Your cancellation of order #{oid} was approved and {money(amount)} will be refunded to your "
                 "original payment method." if approved else
                 f"A team member reviewed the cancellation request for order #{oid} and couldn't approve it.")
    if note and not approved:
        reply += f" Their note: \"{note}\""
    if not approved:
        reply += " If you have any questions, just reply here."
    trace = {"kind": "approval", "name": "decision",
             "payload": {"approved": approved, "note": note, "by": decision.get("decided_by")}}
    return {"final_reply": reply, "approval_status": "approved" if approved else "rejected",
            "status": "ai", "trace": [trace]}


def auto_approve(state: GraphState) -> dict:
    """Low-risk actions (refund <= threshold, cancelling an unshipped order, address change) are
    approved by policy and executed by the backend, not by the LLM."""
    action = state["proposed_action"] or {}
    with session_scope() as db:
        row = db.get(Action, action["action_id"])
        assert row is not None
        st.decide_action(db, row, True, "auto-policy", note="Within automatic approval policy")
        payload = dict(row.payload_json)
    oid, amount = action.get("order_id"), action.get("amount") or 0.0
    extra = {
        "refund": f"It's approved: {money(amount)} will go back to your original payment method "
                  "(card refunds take 5-7 business days to appear).",
        "cancel_order": f"Order #{oid} is now cancelled, and {money(amount)} will be refunded to your original "
                        "payment method.",
        "update_address": f"Order #{oid} will now ship to: {payload.get('new_address', '')}.",
    }.get(action.get("type", ""), "")
    trace = _step("auto_approve", "Approved automatically by policy")
    trace["payload"].update(action)
    return {"draft": f"{state.get('draft', '')}\n\n{extra}".strip(), "approval_status": "auto_approved",
            "trace": [trace]}


def handoff(state: GraphState) -> dict:
    trace = [_step("handoff", "Connecting you with a team member")]
    reason = state.get("handoff_reason") or "Needs a person"
    transcript = "\n".join(f"{m['role']}: {m['content']}" for m in state.get("messages", [])[-12:])
    tools_used = [t["name"] for t in state.get("tool_results", [])]
    llm = llm_mod.get_llm()
    try:
        hs: HandoffSummary = llm.structured(prompts.HANDOFF, transcript, HandoffSummary, task="handoff",
                                            context={"issue": _last_user(state), "tools_used": tools_used,
                                                     "sentiment": state.get("sentiment"), "reason": reason})
    except Exception:
        hs = HandoffSummary(issue=_last_user(state)[:240], what_was_tried=", ".join(tools_used) or "nothing",
                            customer_mood=state.get("sentiment") or "unknown", priority="normal")
    summary = (f"Issue: {hs.issue}\nTried: {hs.what_was_tried}\nMood: {hs.customer_mood}\n"
               f"Handoff reason: {reason}")
    with session_scope() as db:
        t = st.create_ticket(db, state["customer_id"], state["conversation_id"], summary, hs.priority)
    trace.append({"kind": "tool", "name": "create_ticket",
                  "payload": {"ticket_id": t.ticket_id, "priority": hs.priority, "reason": reason}})
    sorry = "I'm really sorry about this. " if state.get("sentiment") in ("angry", "negative") else ""
    reply = (f"{sorry}I've passed our conversation to a member of our support team, along with a summary so you "
             "won't need to repeat yourself. They'll reply right here in this chat (Mon-Fri 8am-8pm, "
             "Sat 9am-5pm Eastern).")
    return {"final_reply": reply, "summary": summary, "status": "handed_off", "trace": trace}


MEMORY_HINT = re.compile(r"\b(prefer|i wear|my size|size is|always|text me|email me|call me)\b", re.I)


def responder(state: GraphState) -> dict:
    reply = state.get("final_reply") or state.get("draft") or ""
    words = re.split(r"(\s+)", reply)
    for i in range(0, len(words), 6):
        _emit(type="token", text="".join(words[i:i + 6]))
    new_facts: list[str] = []
    msg = _last_user(state)
    if MEMORY_HINT.search(msg) and state.get("approval_status") not in ("approved", "rejected"):
        try:
            new_facts = llm_mod.get_llm().structured(prompts.MEMORY, msg, MemoryFacts, task="memory",
                                                     context={"message": msg}).facts[:3]
        except Exception:
            new_facts = []
    action = state.get("proposed_action")
    if action and action.get("type") == "refund" and state.get("approval_status") in ("auto_approved", "approved"):
        new_facts.append(f"Requested a refund of {money(action.get('amount') or 0)} on order #{action['order_id']}")
    if new_facts:
        with session_scope() as db:
            existing = {m.fact.lower() for m in db.query(CustomerMemory)
                        .filter(CustomerMemory.customer_id == state["customer_id"])}
            for f in new_facts:
                if f.lower() not in existing:
                    db.add(CustomerMemory(customer_id=state["customer_id"], fact=f[:300], source="agent"))
    status = state.get("status") or "ai"
    return {"final_reply": reply, "status": status,
            "messages": [{"role": "assistant", "content": reply}],
            "trace": [{"kind": "node", "name": "responder", "payload": {"chars": len(reply)}}]}


# ------------------------------------------------------------------------------- edges
def route_after_router(state: GraphState) -> str:
    return (state.get("route") or {}).get("next", "knowledge")


def route_after_draft(state: GraphState) -> str:
    """After the critic (or straight after the specialist when the critic is disabled)."""
    verdict = (state.get("critic") or {}).get("verdict")
    if verdict == "revise":
        return state.get("specialist", "knowledge")
    if state.get("handoff_reason"):
        return "handoff"
    action = state.get("proposed_action")
    if action:
        return "request_approval" if action.get("requires_approval") else "auto_approve"
    return "responder"


def build_graph(*, mode: str | None = None, use_critic: bool | None = None, checkpointer=None):
    s = get_settings()
    mode = mode or s.agent_mode
    use_critic = s.use_critic if use_critic is None else use_critic

    g = StateGraph(GraphState)
    g.add_node("load_context", load_context)
    g.add_node("fallback", fallback)
    g.add_node("request_approval", request_approval)
    g.add_node("await_approval", await_approval)
    g.add_node("auto_approve", auto_approve)
    g.add_node("handoff", handoff)
    g.add_node("responder", responder)
    after = ["handoff", "request_approval", "auto_approve", "responder"]

    if mode == "single":
        specialists = ["single"]
        g.add_node("single", single_agent)
        g.add_edge("load_context", "single")
    else:
        specialists = ["knowledge", "orders", "billing"]
        g.add_node("router", router)
        g.add_node("knowledge", knowledge)
        g.add_node("orders", orders)
        g.add_node("billing", billing)
        g.add_edge("load_context", "router")
        g.add_conditional_edges("router", route_after_router, [*specialists, "fallback", "handoff"])

    g.add_edge(START, "load_context")
    if use_critic:
        # Every drafted reply, including greetings/off-topic replies, passes the critic.
        g.add_node("critic", critic)
        for sp in specialists:
            g.add_conditional_edges(sp, lambda st_: "handoff" if st_.get("handoff_reason") else "critic",
                                    ["critic", "handoff"])
        g.add_edge("fallback", "critic")
        g.add_conditional_edges("critic", route_after_draft, [*specialists, "fallback", *after])
    else:
        for sp in specialists:
            g.add_conditional_edges(sp, route_after_draft, after)
        g.add_edge("fallback", "responder")
    g.add_edge("request_approval", "await_approval")
    g.add_edge("await_approval", "responder")
    g.add_edge("auto_approve", "responder")
    g.add_edge("handoff", "responder")
    g.add_edge("responder", END)
    return g.compile(checkpointer=checkpointer)
