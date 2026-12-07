"""Customer-facing endpoints: login, chat (SSE), conversation polling, orders, feedback."""
from __future__ import annotations

import json
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import ratelimit
from ..agents.runner import get_runner
from ..config import get_settings
from ..db import get_db
from ..models import Conversation, Feedback, Message, Order
from ..security import Principal, authenticate, create_token, current_user, require_customer
from ..tools import store_tools as st

router = APIRouter(prefix="/api")


class LoginIn(BaseModel):
    email: str
    password: str


@router.post("/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ratelimit.check(f"login:{request.client.host if request.client else 'x'}", limit=10)
    user = authenticate(db, body.email, body.password)
    if user is None:
        raise HTTPException(401, "Wrong email or password")
    return {"access_token": create_token(user), "token_type": "bearer",
            "user": {"id": user.id, "email": user.email, "name": user.name, "role": user.role,
                     "customer_id": user.customer_id}}


@router.get("/me")
def me(user: Principal = Depends(current_user)):
    return user.__dict__


class ChatIn(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1)


def _sse(events: Iterator[dict]) -> Iterator[str]:
    for e in events:
        yield f"event: {e.get('type', 'message')}\ndata: {json.dumps(e, default=str)}\n\n"


@router.post("/chat")
def chat(body: ChatIn, user: Principal = Depends(require_customer)):
    s = get_settings()
    msg = body.message.strip()
    if not msg:
        raise HTTPException(422, "Empty message")
    if len(msg) > s.max_message_chars:
        raise HTTPException(413, f"Message too long (max {s.max_message_chars} characters)")
    ratelimit.check(f"chat:{user.user_id}")
    runner = get_runner()
    assert user.customer_id is not None
    try:
        conv = runner.open_conversation(user.customer_id, body.conversation_id)
    except PermissionError as exc:
        raise HTTPException(404, "Conversation not found") from exc
    events = runner.run_turn(user.customer_id, msg, conv.id)
    return StreamingResponse(_sse(events), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _message_out(m: Message) -> dict:
    return {"id": m.id, "role": m.role, "content": m.content, "created_at": m.created_at.isoformat(),
            "citations": (m.meta or {}).get("citations", []), "intent": (m.meta or {}).get("intent")}


@router.get("/chat/{conversation_id}")
def chat_history(conversation_id: str, user: Principal = Depends(require_customer), db: Session = Depends(get_db)):
    """Polled by the chat widget to pick up approval results and human replies."""
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.customer_id != user.customer_id:
        raise HTTPException(404, "Conversation not found")
    return {"id": conv.id, "status": conv.status, "messages": [_message_out(m) for m in conv.messages]}


@router.get("/chat")
def my_conversations(user: Principal = Depends(require_customer), db: Session = Depends(get_db)):
    rows = db.scalars(select(Conversation).where(Conversation.customer_id == user.customer_id)
                      .order_by(Conversation.updated_at.desc()).limit(20))
    return [{"id": c.id, "status": c.status, "updated_at": c.updated_at.isoformat()} for c in rows]


@router.get("/orders")
def my_orders(user: Principal = Depends(require_customer), db: Session = Depends(get_db)):
    assert user.customer_id is not None
    ids = db.scalars(select(Order.id).where(Order.customer_id == user.customer_id)
                     .order_by(Order.created_at.desc()))
    return [st.get_order(db, user.customer_id, i).model_dump() for i in ids]


class FeedbackIn(BaseModel):
    conversation_id: str
    message_id: int | None = None
    rating: int = Field(ge=0, le=1)
    comment: str | None = Field(None, max_length=1000)


@router.post("/feedback")
def feedback(body: FeedbackIn, user: Principal = Depends(require_customer), db: Session = Depends(get_db)):
    conv = db.get(Conversation, body.conversation_id)
    if conv is None or conv.customer_id != user.customer_id:
        raise HTTPException(404, "Conversation not found")
    if body.message_id is not None:
        msg = db.get(Message, body.message_id)
        if msg is None or msg.conversation_id != conv.id:
            raise HTTPException(404, "Message not found")
        existing = db.scalar(select(Feedback).where(Feedback.message_id == body.message_id))
        if existing:
            existing.rating, existing.comment = body.rating, body.comment
            db.commit()
            return {"ok": True, "id": existing.id}
    fb = Feedback(conversation_id=conv.id, message_id=body.message_id, rating=body.rating, comment=body.comment)
    db.add(fb)
    db.commit()
    return {"ok": True, "id": fb.id}
