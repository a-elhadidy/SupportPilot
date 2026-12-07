"""Business metrics for the admin dashboard."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Action, Conversation, Feedback, Message, Ticket, utcnow
from ..security import require_admin

router = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])


@dataclass
class _Day:
    conversations: int = 0
    handoffs: int = 0
    automated: int = 0
    cost: float = 0.0
    lat: list[int] = field(default_factory=list)
    up: int = 0
    fb: int = 0


def _rate(a: float, b: float) -> float | None:
    return round(a / b, 4) if b else None


@router.get("/analytics")
def analytics(days: int = 14, db: Session = Depends(get_db)):
    since = utcnow() - timedelta(days=max(1, min(days, 90)))
    convs = list(db.scalars(select(Conversation).where(Conversation.created_at >= since)))
    ids = {c.id for c in convs}
    handed = {t.conversation_id for t in db.scalars(select(Ticket)) if t.conversation_id in ids}
    msgs = [m for m in db.scalars(select(Message).where(Message.created_at >= since)) if m.conversation_id in ids]
    fbs = [f for f in db.scalars(select(Feedback).where(Feedback.created_at >= since)) if f.conversation_id in ids]
    actions = [a for a in db.scalars(select(Action).where(Action.created_at >= since))]

    cost: dict[str, float] = defaultdict(float)
    tokens: dict[str, int] = defaultdict(int)
    latencies: list[int] = []
    for m in msgs:
        cost[m.conversation_id] += m.cost_usd or 0
        tokens[m.conversation_id] += m.tokens or 0
        if m.role == "assistant" and m.latency_ms:
            latencies.append(m.latency_ms)
    # Automated resolution: the AI finished the conversation without a human ticket.
    automated = [c for c in convs if c.id not in handed and c.status in ("ai", "resolved")]

    day: dict[str, _Day] = defaultdict(_Day)
    for c in convs:
        d = day[c.created_at.date().isoformat()]
        d.conversations += 1
        d.handoffs += c.id in handed
        d.automated += c in automated
        d.cost += cost[c.id]
    for m in msgs:
        if m.role == "assistant" and m.latency_ms:
            day[m.created_at.date().isoformat()].lat.append(m.latency_ms)
    for f in fbs:
        d = day[f.created_at.date().isoformat()]
        d.fb += 1
        d.up += f.rating
    series = []
    for i in range(days - 1, -1, -1):
        k = (utcnow() - timedelta(days=i)).date().isoformat()
        d = day.get(k) or _Day()
        series.append({"date": k, "conversations": d.conversations,
                       "resolution_rate": _rate(d.automated, d.conversations),
                       "handoff_rate": _rate(d.handoffs, d.conversations),
                       "avg_cost": round(d.cost / d.conversations, 6) if d.conversations else None,
                       "avg_latency_ms": round(sum(d.lat) / len(d.lat)) if d.lat else None,
                       "csat": _rate(d.up, d.fb)})

    n = len(convs)
    return {
        "window_days": days,
        "totals": {
            "conversations": n,
            "messages": len(msgs),
            "automated_resolution_rate": _rate(len(automated), n),
            "handoff_rate": _rate(len(handed), n),
            "avg_cost_per_conversation": round(sum(cost.values()) / n, 6) if n else None,
            "avg_tokens_per_conversation": round(sum(tokens.values()) / n) if n else None,
            "avg_latency_ms": round(sum(latencies) / len(latencies)) if latencies else None,
            "csat": _rate(sum(f.rating for f in fbs), len(fbs)),
            "feedback_count": len(fbs),
            "pending_approvals": sum(a.status == "pending" for a in actions),
        },
        "intents": dict(Counter(c.intent or "unknown" for c in convs)),
        "statuses": dict(Counter(c.status for c in convs)),
        "actions": dict(Counter(f"{a.type}:{a.status}" for a in actions)),
        "series": series,
    }
