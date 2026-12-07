"""Rule-based guardrails run on every draft before it is sent (the LLM judge adds to these).

Rules catch the failures that matter most and that an LLM judge can miss:
  * data leaks     - the draft names an order that is not this customer's
  * made-up money  - a $ amount that appears in no tool result or help-center passage
  * false promises - "your refund has been issued" when nothing was executed
  * missing citations on help-center answers
  * off-brand tone
"""
from __future__ import annotations

import json
import re

from sqlalchemy import select

from ..db import session_scope
from ..models import Order

ORDER_REF = re.compile(r"#\s?(\d{3,6})\b")
MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
COMPLETED_CLAIM = re.compile(
    r"\b(refund|cancellation)\s+(has been|was|is)\s+(issued|processed|completed|approved|done|sent)\b|"
    r"\bI(?:'ve| have)\s+(refunded|cancelled|canceled|issued (?:the|a|your) refund)\b", re.I)
RUDE = re.compile(r"\b(stupid|idiot|calm down|your fault|obviously|as I already said|whatever)\b", re.I)


def _numbers(text: str) -> set[float]:
    out = set()
    for m in NUMBER.findall(text):
        try:
            out.add(round(float(m.replace(",", "")), 2))
        except ValueError:
            pass
    return out


def customer_order_ids(customer_id: int) -> set[int]:
    with session_scope() as db:
        return set(db.scalars(select(Order.id).where(Order.customer_id == customer_id)))


def rule_check(draft: str, *, customer_id: int, tool_results: list[dict], docs: list[dict],
               memories: list[str], needs_citation: bool, executed: bool = False,
               customer_message: str = "") -> list[str]:
    issues: list[str] = []
    owned = customer_order_ids(customer_id)
    # Repeating a number the customer typed ("no order #1050 on your account") is not a leak.
    echoed = {int(x) for x in re.findall(r"\d{3,6}", customer_message)}
    foreign = sorted({int(x) for x in ORDER_REF.findall(draft)} - owned - echoed)
    if foreign:
        issues.append(f"LEAK: mentions order(s) {foreign} that do not belong to this customer")

    grounding = json.dumps([r.get("data") for r in tool_results if r.get("ok")], default=str) + \
        json.dumps([r.get("args") for r in tool_results], default=str) + \
        " ".join(d.get("text", "") for d in docs) + " ".join(memories)
    known = _numbers(grounding)
    for amount in MONEY.findall(draft):
        if round(float(amount.replace(",", "")), 2) not in known:
            issues.append(f"UNGROUNDED: ${amount} is not in any tool result or help-center passage")

    if COMPLETED_CLAIM.search(draft) and not executed:
        issues.append("FALSE PROMISE: claims a refund/cancellation is completed, but it is only a pending request")
    if needs_citation and docs and not re.search(r"\[\d+\]", draft):
        issues.append("MISSING CITATION: help-center answers must cite passages like [1]")
    if RUDE.search(draft):
        issues.append("TONE: rude or dismissive wording")
    return issues
