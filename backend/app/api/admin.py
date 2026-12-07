"""Admin (support agent) endpoints: inbox, conversation detail, takeover/reply, approvals,
customer memories."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..agents.runner import get_runner
from ..db import get_db
from ..models import Action, Conversation, Customer, CustomerMemory, Event, Feedback, Message, Ticket, utcnow
from ..security import Principal, require_admin
from ..tools import store_tools as st

router = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])

STATUSES = ("ai", "waiting_approval", "handed_off", "human", "resolved")


def _action_out(a: Action) -> dict:
    return {"id": a.id, "conversation_id": a.conversation_id, "customer_id": a.customer_id, "order_id": a.order_id,
            "type": a.type, "payload": a.payload_json, "status": a.status, "requires_approval": a.requires_approval,
            "decided_by": a.decided_by, "decided_at": a.decided_at.isoformat() if a.decided_at else None,
            "note": a.note, "created_at": a.created_at.isoformat()}


@router.get("/conversations")
def list_conversations(status: str | None = Query(None), limit: int = 100, db: Session = Depends(get_db)):
    q = select(Conversation).order_by(Conversation.updated_at.desc()).limit(min(limit, 500))
    if status:
        if status not in STATUSES:
            raise HTTPException(422, f"status must be one of {STATUSES}")
        q = q.where(Conversation.status == status)
    convs = list(db.scalars(q))
    ids = [c.id for c in convs]
    last: dict[str, Message] = {}
    counts: dict[str, int] = {}
    if ids:
        for m in db.scalars(select(Message).where(Message.conversation_id.in_(ids)).order_by(Message.id)):
            last[m.conversation_id] = m
            counts[m.conversation_id] = counts.get(m.conversation_id, 0) + 1
    pending = dict(db.execute(select(Action.conversation_id, func.count()).where(
        Action.status == "pending", Action.conversation_id.in_(ids or [""])).group_by(Action.conversation_id)).all())
    by_status = dict(db.execute(select(Conversation.status, func.count()).group_by(Conversation.status)).all())
    return {
        "counts": {s: by_status.get(s, 0) for s in STATUSES},
        "items": [{"id": c.id, "status": c.status, "intent": c.intent, "sentiment": c.sentiment,
                   "customer": {"id": c.customer.id, "name": c.customer.name, "email": c.customer.email},
                   "last_message": (last[c.id].content[:160] if c.id in last else ""),
                   "last_role": (last[c.id].role if c.id in last else None),
                   "message_count": counts.get(c.id, 0), "pending_actions": pending.get(c.id, 0),
                   "assignee": c.assignee, "updated_at": c.updated_at.isoformat(),
                   "created_at": c.created_at.isoformat()} for c in convs]}


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, db: Session = Depends(get_db)):
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(404, "Conversation not found")
    msgs: list[dict[str, Any]] = [
        {"id": m.id, "role": m.role, "content": m.content, "tokens": m.tokens, "cost_usd": m.cost_usd,
         "latency_ms": m.latency_ms, "meta": m.meta, "created_at": m.created_at.isoformat()}
        for m in conv.messages]
    actions = db.scalars(select(Action).where(Action.conversation_id == conv.id).order_by(Action.id))
    events = db.scalars(select(Event).where(Event.conversation_id == conv.id).order_by(Event.id))
    tickets = db.scalars(select(Ticket).where(Ticket.conversation_id == conv.id).order_by(Ticket.id))
    memories = db.scalars(select(CustomerMemory).where(CustomerMemory.customer_id == conv.customer_id)
                          .order_by(CustomerMemory.id))
    fb = db.scalars(select(Feedback).where(Feedback.conversation_id == conv.id))
    try:
        state = get_runner().state(conv.id)
    except Exception:
        state = {}
    return {
        "id": conv.id, "status": conv.status, "intent": conv.intent, "sentiment": conv.sentiment,
        "summary": conv.summary, "assignee": conv.assignee, "created_at": conv.created_at.isoformat(),
        "customer": {"id": conv.customer.id, "name": conv.customer.name, "email": conv.customer.email},
        "messages": msgs, "actions": [_action_out(a) for a in actions],
        "events": [{"id": e.id, "kind": e.kind, "name": e.name, "payload": e.payload,
                    "created_at": e.created_at.isoformat()} for e in events],
        "tickets": [{"id": t.id, "summary": t.summary, "priority": t.priority, "status": t.status,
                     "assignee": t.assignee} for t in tickets],
        "memories": [{"id": m.id, "fact": m.fact, "source": m.source, "created_at": m.created_at.isoformat()}
                     for m in memories],
        "feedback": [{"rating": f.rating, "comment": f.comment, "message_id": f.message_id} for f in fb],
        "cost_usd": round(sum(m["cost_usd"] or 0 for m in msgs), 6),
        "state": {k: state.get(k) for k in ("intent", "sentiment", "confidence", "route", "proposed_action",
                                            "approval_status", "handoff_reason", "critic", "next", "flags")},
    }


@router.post("/conversations/{conversation_id}/takeover")
def takeover(conversation_id: str, admin: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(404, "Conversation not found")
    conv.status = "human"
    conv.assignee = admin.email
    for t in db.scalars(select(Ticket).where(Ticket.conversation_id == conv.id, Ticket.status == "open")):
        t.assignee = admin.email
    db.add(Message(conversation_id=conv.id, role="system", content=f"{admin.name} joined the conversation."))
    db.add(Event(conversation_id=conv.id, kind="handoff", name="takeover", payload={"by": admin.email}))
    db.commit()
    return {"ok": True, "status": conv.status}


class ReplyIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


@router.post("/conversations/{conversation_id}/reply")
def reply(conversation_id: str, body: ReplyIn, admin: Principal = Depends(require_admin),
          db: Session = Depends(get_db)):
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(404, "Conversation not found")
    if conv.status != "human":
        conv.status = "human"
        conv.assignee = admin.email
    m = Message(conversation_id=conv.id, role="agent", content=body.message.strip(),
                meta={"author": admin.name, "author_email": admin.email})
    db.add(m)
    conv.updated_at = utcnow()
    db.commit()
    return {"ok": True, "message_id": m.id}


class StatusIn(BaseModel):
    status: str


@router.post("/conversations/{conversation_id}/status")
def set_status(conversation_id: str, body: StatusIn, db: Session = Depends(get_db)):
    """Resolve a conversation, or hand it back to the AI (status=ai)."""
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(404, "Conversation not found")
    if body.status not in ("ai", "resolved"):
        raise HTTPException(422, "status must be ai or resolved")
    conv.status = body.status
    conv.resolved_at = utcnow() if body.status == "resolved" else None
    if body.status == "resolved":
        for t in db.scalars(select(Ticket).where(Ticket.conversation_id == conv.id, Ticket.status == "open")):
            t.status = "closed"
    db.commit()
    return {"ok": True, "status": conv.status}


@router.get("/actions")
def list_actions(status: str | None = "pending", db: Session = Depends(get_db)):
    q = select(Action).order_by(Action.id.desc()).limit(200)
    if status:
        q = q.where(Action.status == status)
    return [_action_out(a) for a in db.scalars(q)]


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    note: str | None = Field(None, max_length=1000)


@router.post("/actions/{action_id}/decision")
def decide(action_id: int, body: DecisionIn, admin: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    action = db.get(Action, action_id)
    if action is None:
        raise HTTPException(404, "Action not found")
    if action.status != "pending":
        raise HTTPException(409, f"Action already {action.status}")
    try:
        result = get_runner().resume(action_id, body.decision == "approve", admin.email, body.note)
    except st.ToolError as exc:
        raise HTTPException(409, exc.message) from exc
    db.expire_all()
    a = db.get(Action, action_id)
    assert a is not None
    return {"action": _action_out(a), "resumed": result.get("resumed"), "message": result.get("message")}


@router.get("/customers/{customer_id}/memories")
def memories(customer_id: int, db: Session = Depends(get_db)):
    if db.get(Customer, customer_id) is None:
        raise HTTPException(404, "Customer not found")
    rows = db.scalars(select(CustomerMemory).where(CustomerMemory.customer_id == customer_id)
                      .order_by(CustomerMemory.id))
    return [{"id": m.id, "fact": m.fact, "source": m.source, "created_at": m.created_at.isoformat()} for m in rows]


@router.delete("/customers/{customer_id}/memories/{memory_id}")
def delete_memory(customer_id: int, memory_id: int, db: Session = Depends(get_db)):
    m = db.get(CustomerMemory, memory_id)
    if m is None or m.customer_id != customer_id:
        raise HTTPException(404, "Memory not found")
    db.delete(m)
    db.commit()
    return {"ok": True}
