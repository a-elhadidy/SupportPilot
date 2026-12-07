"""Fill the admin dashboard with SIMULATED traffic for demos.

Runs the real agent graph on sample customer messages for random customers, then
back-dates each conversation over the last N days, approves/rejects some pending actions,
and adds thumbs-up/down feedback at a chosen rate. The agent's answers, tool calls and
handoffs are real; the dates and the ratings are simulated. Don't present these numbers
as production metrics.

    python -m scripts.simulate_traffic --conversations 120 --days 14
"""
from __future__ import annotations

import argparse
import random
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select, update  # noqa: E402

from app.agents.runner import AgentRunner, pending_actions  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.models import Conversation, Event, Feedback, Message, Order, Ticket, utcnow  # noqa: E402
from app.seed import run as seed  # noqa: E402

FAQ = ["What's your return policy for shoes?", "How long does a refund take to show up on my card?",
       "Do you ship to Canada?", "How much is express shipping?", "Can I pay with Klarna?",
       "Do gift cards expire?", "What's the warranty on your products?", "How do I reset my password?",
       "Can I exchange shoes for a different size?", "What are your support hours?"]
ANGRY = ["THIS IS RIDICULOUS, WHERE IS MY ORDER!!!", "You are useless, I want to speak to a manager",
         "Can I talk to a real person?"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--conversations", type=int, default=120)
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--feedback-rate", type=float, default=0.5)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    init_db()
    seed(index=True)
    agent = AgentRunner()
    with session_scope() as db:
        orders = [(o.id, o.customer_id, o.status) for o in db.scalars(select(Order))]
    for i in range(args.conversations):
        oid, cid, status = rng.choice(orders)
        kind = rng.choices(["faq", "status", "refund", "cancel", "angry"], [40, 30, 15, 7, 8])[0]
        msg = {"faq": rng.choice(FAQ), "status": f"Where is my order #{oid}?",
               "refund": f"Refund my order #{oid}, it arrived damaged", "cancel": f"Please cancel order #{oid}",
               "angry": rng.choice(ANGRY)}[kind]
        conv = None
        final = {}
        for e in agent.run_turn(cid, msg):
            if e["type"] == "conversation":
                conv = e["id"]
            elif e["type"] == "message":
                final = e
        assert conv
        for a in pending_actions(conv):
            if rng.random() < 0.8:
                agent.resume(a.id, rng.random() < 0.85, "admin@nilegear.example")
        when = utcnow() - timedelta(days=rng.uniform(0, args.days - 0.01))
        with session_scope() as db:
            for model in (Conversation,):
                db.execute(update(model).where(model.id == conv).values(created_at=when, updated_at=when))
            for model in (Message, Event, Ticket):
                db.execute(update(model).where(model.conversation_id == conv).values(created_at=when))
            if final.get("id") and rng.random() < args.feedback_rate:
                up = 0.85 if final.get("status") != "handed_off" else 0.5
                db.add(Feedback(conversation_id=conv, message_id=final["id"], rating=int(rng.random() < up),
                                comment="simulated", created_at=when))
            if rng.random() < 0.3:
                c = db.get(Conversation, conv)
                if c and c.status == "ai":
                    c.status, c.resolved_at = "resolved", when
        print(f"{i + 1:4d}/{args.conversations} {kind:7s} -> {final.get('status', '?')}")


if __name__ == "__main__":
    main()
