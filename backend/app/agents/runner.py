"""Runs the graph for one chat turn and persists the results.

The graph runs in a worker thread and pushes events onto a queue, which the SSE endpoint
drains. This keeps per-turn usage metering (a contextvar) in one thread and lets a slow LLM
call stream "agent is checking your order..." steps while it works.

Events: {"type": "conversation", id} | {"type": "step", label} | {"type": "token", text}
        | {"type": "approval", ...} | {"type": "message", ...final message...} | {"type": "error"}
        | {"type": "done"}
"""
from __future__ import annotations

import contextvars
import logging
import queue
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

from langgraph.types import Command
from sqlalchemy import select

from ..config import BACKEND_DIR, get_settings
from ..db import session_scope
from ..llm.base import UsageMeter, estimate_tokens, start_meter
from ..models import Action, Conversation, Customer, Event, Message, utcnow
from ..tools import store_tools as st
from .graph import build_graph

log = logging.getLogger(__name__)
_DONE = object()


def make_checkpointer():
    s = get_settings()
    if s.is_postgres:
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg import Connection
        from psycopg.rows import dict_row

        url = s.database_url.replace("postgresql+psycopg://", "postgresql://")
        conn = Connection.connect(url, autocommit=True, prepare_threshold=0, row_factory=dict_row)
        saver = PostgresSaver(conn)
        saver.setup()
        return saver
    from langgraph.checkpoint.sqlite import SqliteSaver

    path = Path(s.database_url.split("sqlite:///", 1)[-1]) if "sqlite:///" in s.database_url else None
    if path is None or str(path) == ":memory:":
        path = BACKEND_DIR / "storage" / "checkpoints.db"
    else:
        path = path.with_name(path.stem + "_checkpoints.db")
    path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(str(path), check_same_thread=False))


class AgentRunner:
    def __init__(self, graph=None, *, mode: str | None = None, use_critic: bool | None = None, checkpointer=None):
        self.graph = graph or build_graph(mode=mode, use_critic=use_critic,
                                          checkpointer=checkpointer or make_checkpointer())
        self._locks: dict[str, threading.Lock] = {}

    def _lock(self, conv_id: str) -> threading.Lock:
        return self._locks.setdefault(conv_id, threading.Lock())

    # ---------------------------------------------------------------- conversations
    @staticmethod
    def open_conversation(customer_id: int, conversation_id: str | None) -> Conversation:
        with session_scope() as db:
            if conversation_id:
                conv = db.get(Conversation, conversation_id)
                if conv is None or conv.customer_id != customer_id:
                    raise PermissionError("Conversation not found")
                if conv.status == "resolved":
                    conv.status = "ai"
                    conv.resolved_at = None
                return conv
            conv = Conversation(id=str(uuid.uuid4()), customer_id=customer_id, status="ai")
            db.add(conv)
            return conv

    # ---------------------------------------------------------------- one turn
    def run_turn(self, customer_id: int, message: str, conversation_id: str | None = None) -> Iterator[dict]:
        conv = self.open_conversation(customer_id, conversation_id)
        yield {"type": "conversation", "id": conv.id, "status": conv.status}
        with session_scope() as db:
            db.add(Message(conversation_id=conv.id, role="user", content=message,
                           tokens=estimate_tokens(message)))
            c = db.get(Conversation, conv.id)
            assert c is not None
            c.updated_at = utcnow()
            status = c.status
            name = db.get(Customer, customer_id).name  # type: ignore[union-attr]
        if status in ("handed_off", "human", "waiting_approval"):
            # A person owns this conversation (or a decision is pending): no AI reply.
            note = {"handed_off": "A member of our team will reply here shortly.",
                    "human": "A member of our team will reply here shortly.",
                    "waiting_approval": "Your request is with a team member; I'll update you here as soon as "
                                        "it's decided."}[status]
            yield {"type": "notice", "text": note, "status": status}
            yield {"type": "done"}
            return
        inputs = {"conversation_id": conv.id, "customer_id": customer_id, "customer_name": name.split()[0],
                  "messages": [{"role": "user", "content": message}]}
        yield from self._stream(conv.id, inputs)

    def resume(self, action_id: int, approved: bool, decided_by: str, note: str | None = None) -> dict:
        """Admin decision: update the action in the DB (executing it if approved), then resume the graph."""
        with session_scope() as db:
            action = db.get(Action, action_id)
            if action is None:
                raise LookupError("Action not found")
            st.decide_action(db, action, approved, decided_by, note)
            conv_id = action.conversation_id
        if not conv_id:
            return {"resumed": False}
        cmd: Command = Command(resume={"approved": approved, "note": note, "decided_by": decided_by})
        events = list(self._stream(conv_id, cmd))
        msg = next((e for e in events if e["type"] == "message"), None)
        return {"resumed": True, "message": msg}

    # ---------------------------------------------------------------- internals
    def _stream(self, conv_id: str, inputs) -> Iterator[dict]:
        q: queue.Queue = queue.Queue()
        config = {"configurable": {"thread_id": conv_id}}
        try:
            before = len((self.graph.get_state(config).values or {}).get("trace", []))
        except Exception:
            before = 0

        def work() -> None:
            meter = start_meter()
            t0 = time.perf_counter()
            try:
                with self._lock(conv_id):
                    for mode, chunk in self.graph.stream(inputs, config, stream_mode=["custom", "updates"]):
                        if mode == "custom":
                            q.put(chunk)
                    msg = self._persist(conv_id, config, before, meter, int((time.perf_counter() - t0) * 1000))
                q.put({"type": "message", **msg})
            except Exception as exc:  # pragma: no cover - surfaced to the client
                log.exception("Agent run failed")
                q.put({"type": "error", "message": "Sorry, something went wrong on our side. Please try again.",
                       "detail": str(exc)[:200]})
            finally:
                q.put(_DONE)

        threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True).start()
        while True:
            item = q.get()
            if item is _DONE:
                break
            yield item
        yield {"type": "done"}

    def _persist(self, conv_id: str, config: dict, before: int, meter: UsageMeter, latency_ms: int) -> dict:
        snap = self.graph.get_state(config)
        v = snap.values or {}
        waiting = bool(snap.next) and "await_approval" in snap.next
        status = "waiting_approval" if waiting else v.get("status", "ai")
        reply = v.get("final_reply") or v.get("draft") or ""
        with session_scope() as db:
            conv = db.get(Conversation, conv_id)
            assert conv is not None
            msg = Message(conversation_id=conv_id, role="assistant", content=reply,
                          tokens=meter.tokens or estimate_tokens(reply), cost_usd=round(meter.cost_usd, 6),
                          latency_ms=latency_ms,
                          meta={"intent": v.get("intent"), "sentiment": v.get("sentiment"),
                                "confidence": v.get("confidence"), "citations": v.get("citations", []),
                                "critic": v.get("critic", {}), "approval_status": v.get("approval_status"),
                                "proposed_action": v.get("proposed_action"), "llm_calls": meter.calls,
                                "usage_by_task": meter.by_task, "flags": v.get("flags", [])})
            db.add(msg)
            for ev in v.get("trace", [])[before:]:
                db.add(Event(conversation_id=conv_id, kind=ev["kind"], name=ev["name"], payload=ev.get("payload", {})))
            conv.status = status
            conv.intent = v.get("intent") or conv.intent
            conv.sentiment = v.get("sentiment") or conv.sentiment
            if v.get("summary"):
                conv.summary = v["summary"]
            conv.updated_at = utcnow()
            db.flush()
            return {"id": msg.id, "role": "assistant", "content": reply, "status": status,
                    "citations": v.get("citations", []), "intent": v.get("intent"),
                    "approval_status": v.get("approval_status"), "proposed_action": v.get("proposed_action"),
                    "cost_usd": msg.cost_usd, "latency_ms": latency_ms, "tokens": msg.tokens}

    def state(self, conv_id: str) -> dict:
        snap = self.graph.get_state({"configurable": {"thread_id": conv_id}})
        v = dict(snap.values or {})
        v.pop("trace", None)
        v["next"] = list(snap.next or [])
        return v


def pending_actions(conv_id: str) -> list[Action]:
    with session_scope() as db:
        return list(db.scalars(select(Action).where(Action.conversation_id == conv_id, Action.status == "pending")))


_runner: AgentRunner | None = None


def get_runner() -> AgentRunner:
    global _runner
    if _runner is None:
        _runner = AgentRunner()
    return _runner


def set_runner(r: AgentRunner | None) -> None:
    global _runner
    _runner = r
