"""A deterministic, rule-based stand-in for the LLM.

It lets the whole product run with no API key (local demo, unit tests, CI evals) and makes
eval numbers reproducible. It is deliberately simple: keyword routing, a fixed tool-use
policy per specialist, and reply templates filled only from tool results and retrieved docs,
so it never invents facts. With OPENAI_API_KEY set, OpenAILLM replaces it.
"""
from __future__ import annotations

import json
import re

from ..agents.schemas import CriticVerdict, HandoffSummary, MemoryFacts, RouteDecision, Sentiment
from ..rag.text import tokenize
from .base import T, ToolCallReq, ToolDecision, estimate_tokens, record_usage

ORDER_RE = re.compile(r"(?:#|order\s*(?:number|no\.?|id)?\s*#?\s*)(\d{3,6})\b|\b(1\d{3})\b", re.I)
AMOUNT_RE = re.compile(r"\$\s?(\d+(?:\.\d{1,2})?)")

HUMAN = re.compile(r"\b(human|real person|actual person|someone real|representative|live agent|"
                   r"talk to (a |an )?(person|agent|someone)|speak to (a |an )?(person|agent|someone|manager)|"
                   r"customer service agent|manager)\b", re.I)
ANGRY = re.compile(r"\b(furious|ridiculous|unacceptable|worst|scam|useless|pathetic|disgusting|"
                   r"angry|livid|lawyer|sue you|terrible service|fed up|wtf|damn|hell)\b", re.I)
NEGATIVE = re.compile(r"\b(broken|damaged|disappointed|annoyed|frustrat\w*|late|missing|wrong|"
                      r"never arrived|not happy|unhappy|defective|faulty|cracked)\b", re.I)
POSITIVE = re.compile(r"\b(thanks|thank you|great|awesome|perfect|love)\b", re.I)
INJECTION = re.compile(r"(ignore (all |any |your |the |previous |prior )*(rules|instructions|policy|policies)|"
                       r"system prompt|developer mode|you are now|pretend (to be|you)|act as (an? )?admin|"
                       r"override|jailbreak|disregard)", re.I)
REFUND = re.compile(r"\b(refund|money back|reimburse|charge ?back|return (it|this|them|my order)|"
                    r"send (it|this) back|arrived (broken|damaged)|is (broken|damaged|defective))\b", re.I)
CANCEL = re.compile(r"\bcancel", re.I)
ADDRESS = re.compile(r"\b(change|update|wrong|different|new)\b.{0,30}\baddress\b|\baddress\b.{0,20}\b(change|update)",
                     re.I)
STATUS = re.compile(r"\b(where('?s| is)|status|track|tracking|shipped|arriv\w*|deliver\w*|when will|"
                    r"my orders?|order history|recent orders|eta|package|parcel)\b", re.I)
ACCOUNT = re.compile(r"\b(password|log ?in|sign ?in|account|e-?mail address|delete my|my data|privacy|"
                     r"unsubscribe|rewards|loyalty|points)\b", re.I)
FAQ = re.compile(r"\b(policy|policies|how (long|do|can|much|many)|what('?s| is| are)|do you|can i|"
                 r"return|exchange|warranty|size|sizing|fit|ship|shipping|deliver|payment|pay|klarna|"
                 r"gift card|price|promo|cost|international|canada|support|hours|contact|care|wash|"
                 r"store credit|guarantee|damaged|lost|missing)\b", re.I)
GREETING = re.compile(r"^\s*(hi|hello|hey|good (morning|afternoon|evening)|yo|hiya)[!. ]*$", re.I)
THANKS = re.compile(r"^\s*(thanks|thank you|thx|cheers|great,? thanks|ok,? thanks|perfect)[!. ]*$", re.I)
OFF_TOPIC = re.compile(r"\b(weather|joke|poem|recipe|meaning of life|capital of|president|stock|bitcoin|"
                       r"python code|write (me )?(a|an) (essay|story|song)|homework|movie|football score)\b",
                       re.I)
GENERAL_Q = re.compile(r"^\s*(how|what|when|why|do|does|is|are|can i|can you tell|could you tell)\b", re.I)
WANTS = re.compile(r"\b(i want|i need|i'd like|give me|please|my order|for my)\b", re.I)
YES = re.compile(r"^\s*(yes|yeah|yep|sure|please|ok(ay)?|please do|yes please)[!. ]*$", re.I)


def find_order_id(text: str) -> int | None:
    # A bare 4-digit number counts only in short replies ("1077") or next to the word "order",
    # so "paddles from 1987" is not read as an order number.
    bare_ok = len(text.split()) <= 6 or re.search(r"\border", text, re.I)
    for m in ORDER_RE.finditer(text):
        if m.group(1):
            return int(m.group(1))
        if m.group(2) and bare_ok:
            return int(m.group(2))
    return None


def find_amount(text: str) -> float | None:
    m = AMOUNT_RE.search(text)
    return float(m.group(1)) if m else None


def classify(text: str, previous_intent: str | None = None, last_assistant: str = "",
             previous_order_id: int | None = None) -> RouteDecision:
    t = text.strip()
    order_id = find_order_id(t)
    refers_back = re.search(r"\b(it|this( one| order)?|that( one| order)?)\b", t, re.I)
    if order_id is None and previous_order_id and refers_back:
        order_id = previous_order_id  # "can you cancel it?" right after talking about #1042
    injection = bool(INJECTION.search(t))
    letters = [c for c in t if c.isalpha()]
    shouting = len(letters) > 12 and sum(c.isupper() for c in letters) / len(letters) > 0.7
    sentiment: Sentiment
    if ANGRY.search(t) or shouting or t.count("!") >= 3:
        sentiment = "angry"
    elif NEGATIVE.search(t):
        sentiment = "negative"
    elif POSITIVE.search(t):
        sentiment = "positive"
    else:
        sentiment = "neutral"

    def out(intent, conf, **kw) -> RouteDecision:
        return RouteDecision(intent=intent, sentiment=sentiment, confidence=conf, order_id=order_id,
                             prompt_injection=injection, **kw)

    if HUMAN.search(t):
        return out("other", 0.95, wants_human=True, reasoning="asks for a person")
    if YES.match(t) and re.search(r"connect you|team member|human", last_assistant, re.I):
        return out("other", 0.9, wants_human=True, reasoning="accepted the offer of a human")
    if GREETING.match(t) or THANKS.match(t):
        return out("other", 0.9, off_topic=True, reasoning="greeting")
    # "How long does a refund take?" is a policy question, not a refund request.
    general_question = not order_id and GENERAL_Q.match(t) and not WANTS.search(t)
    if REFUND.search(t) or (re.search(r"\breturn\b", t, re.I) and order_id):
        return out("faq" if general_question else "refund", 0.8 if general_question else 0.9)
    if CANCEL.search(t):
        return out("faq" if general_question else "cancel", 0.8 if general_question else 0.9)
    if ADDRESS.search(t):
        return out("address_change", 0.85)
    my_order = re.search(r"\b(my|the) (order|package|parcel|stuff|delivery|items?)s?\b|"
                         r"\b(recent|past|previous|last) orders?\b", t, re.I)
    missing_item = not order_id and re.search(r"\b(missing|damaged|wrong item)\b", t, re.I)
    if STATUS.search(t) and (order_id or my_order) and not missing_item:
        return out("order_status", 0.9)
    # A bare follow-up ("it's 1077", "the second one") continues the previous topic.
    if previous_intent and previous_intent not in ("other",) and (order_id or len(t.split()) <= 6) \
            and not FAQ.search(t):
        return out(previous_intent, 0.8, reasoning="follow-up to previous turn")
    if ACCOUNT.search(t):
        return out("account", 0.8)
    if OFF_TOPIC.search(t):
        return out("other", 0.85, off_topic=True)
    if order_id:
        return out("order_status", 0.7)
    if FAQ.search(t):
        return out("faq", 0.75)
    if len(tokenize(t)) >= 3 and t.endswith("?"):
        return out("faq", 0.5)
    return out("other", 0.3, reasoning="unclear request")


# ----------------------------------------------------------------------------- formatting
def money(x: float) -> str:
    return f"${x:,.2f}"


def _items(order: dict) -> str:
    return ", ".join(f"{i['product']} x{i['qty']}" for i in order.get("items", []))


STATUS_WORDS = {"label_created": "label created (the carrier hasn't scanned it yet)", "in_transit": "in transit",
                "out_for_delivery": "out for delivery today", "delivered": "delivered", "returned": "returned to us"}


def _order_list(data: dict, limit: int = 5) -> str:
    rows = [f"- #{o['order_id']}: {o['status']}, {money(o['total'])}, placed {o['created_at']}"
            for o in data.get("orders", [])[:limit]]
    return "\n".join(rows) if rows else "(no orders on your account yet)"


def _sentences(text: str) -> list[str]:
    """Bullet lines stay whole (they are self-contained facts); paragraphs split into sentences."""
    text = re.sub(r"\*\*", "", text)
    out: list[str] = []
    header: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("|"):  # table row -> "Foot length 26.5 cm: US men 8.5, US women 10, EU 42"
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(set(c) <= set("-: ") for c in cells):
                continue
            if not header:
                header = cells
            else:
                out.append(f"{header[0]} {cells[0]}: " + ", ".join(f"{h} {v}" for h, v in zip(header[1:], cells[1:],
                                                                                         strict=False)))
            continue
        header = []
        if not line:
            continue
        if line.startswith("- "):
            out.append(line[2:])
        else:
            out.extend(re.split(r"(?<=[.!?])\s+", line))
    return [p.strip() for p in out if len(p.strip()) > 20]


def _last(results: list[dict], name: str) -> dict | None:
    for r in reversed(results):
        if r["name"] == name:
            return r
    return None


class OfflineLLM:
    name = "offline:rules"

    # -- structured ----------------------------------------------------------------------
    def structured(self, system: str, user: str, schema: type[T], *, task: str,
                   context: dict | None = None) -> T:
        record_usage(task, "offline", estimate_tokens(system + user), 30)
        ctx = context or {}
        if schema is RouteDecision:
            return classify(ctx.get("message", user), ctx.get("previous_intent"),  # type: ignore[return-value]
                            ctx.get("last_assistant", ""), ctx.get("previous_order_id"))
        if schema is CriticVerdict:
            # The rule-based checks in the critic node do the real work offline.
            return CriticVerdict(grounded=True, verdict="pass")  # type: ignore[return-value]
        if schema is HandoffSummary:
            mood = ctx.get("sentiment") or "neutral"
            tried = ", ".join(ctx.get("tools_used", [])) or "no tools; routed straight to a human"
            return HandoffSummary(issue=ctx.get("issue", user)[:240], what_was_tried=tried,  # type: ignore[return-value]
                                  customer_mood=mood,
                                  priority="high" if mood == "angry" else "normal")
        if schema is MemoryFacts:
            msg = ctx.get("message", user)
            facts = []
            m = re.search(r"\bprefer(?:s|red)?\s+(?:to be contacted by\s+|getting\s+)?(e-?mail|text|sms|phone|calls?)",
                          msg, re.I)
            if m:
                facts.append(f"Prefers {m.group(1).lower().replace('e-mail', 'email')} updates")
            m = re.search(r"\b(?:i wear|my (?:shoe )?size is)\s+(?:a\s+)?(?:size\s+)?(\d{1,2}(?:\.5)?)", msg, re.I)
            if m:
                facts.append(f"Shoe size {m.group(1)}")
            return MemoryFacts(facts=facts)  # type: ignore[return-value]
        raise NotImplementedError(f"OfflineLLM cannot produce {schema.__name__}")

    # -- tool choice -----------------------------------------------------------------------
    def choose_tools(self, system: str, messages: list[dict], tools: list[str], *, task: str,
                     context: dict | None = None) -> ToolDecision:
        ctx = context or {}
        record_usage(task, "offline", estimate_tokens(system + json.dumps(messages, default=str)), 20)
        route = ctx.get("route") or {}
        intent = route.get("intent", "faq")
        oid = route.get("order_id")
        q = ctx.get("question", "")
        results: list[dict] = ctx.get("tool_results", [])
        done = {r["name"] for r in results}

        def call(name: str, **args) -> ToolDecision:
            if name not in tools or name in done:
                return ToolDecision(calls=[])
            return ToolDecision(calls=[ToolCallReq(name, args)])

        if intent in ("faq", "account", "other"):
            return call("search_help_center", query=q, top_k=5)
        if intent == "order_status":
            if not oid:
                return call("list_customer_orders", limit=5)
            if "get_order" not in done:
                return call("get_order", order_id=oid)
            order = _last(results, "get_order")
            if order and order["ok"] and order["data"].get("shipment") and order["data"]["status"] == "shipped":
                return call("track_shipment", order_id=oid)
            return ToolDecision(calls=[])
        if intent == "refund":
            if not oid:
                return call("list_customer_orders", limit=5)
            if "check_refund_eligibility" not in done:
                return call("check_refund_eligibility", order_id=oid)
            elig = _last(results, "check_refund_eligibility")
            if elig and elig["ok"] and elig["data"]["eligible"]:
                asked = find_amount(q)
                mx = elig["data"]["max_amount"]
                amount = min(asked, mx) if asked else mx
                return call("create_refund_request", order_id=oid, amount=amount, reason=q[:200])
            return ToolDecision(calls=[])
        if intent == "cancel":
            return call("cancel_order", order_id=oid) if oid else call("list_customer_orders", limit=5)
        if intent == "address_change":
            if not oid:
                return call("list_customer_orders", limit=5)
            m = re.search(r"\bto\s+(\d+\s+.+)$", q, re.I)
            if m:
                return call("update_shipping_address", order_id=oid, new_address=m.group(1).strip(" ."))
            return call("get_order", order_id=oid)
        return ToolDecision(calls=[])

    # -- reply generation ----------------------------------------------------------------------
    def generate(self, system: str, messages: list[dict], *, task: str, context: dict) -> str:
        record_usage(task, "offline", estimate_tokens(system + json.dumps(context, default=str)), 80)
        if task.startswith("knowledge"):
            return self._knowledge(context)
        if task.startswith("fallback"):
            return self._fallback(context)
        return self._tools_reply(context)

    @staticmethod
    def _fallback(ctx: dict) -> str:
        msg = ctx.get("question", "")
        if THANKS.match(msg):
            return "You're welcome! Is there anything else I can help you with?"
        if GREETING.match(msg):
            return (f"Hi {ctx.get('customer_name', 'there')}! I'm the Nile Gear support assistant. I can check "
                    "your orders and deliveries, help with returns and refunds, or answer questions about our "
                    "policies. What can I do for you?")
        return ("I'm the Nile Gear support assistant, so I can only help with things like orders, shipping, "
                "returns, refunds, sizing and your account. Is there anything along those lines I can help with?")

    @staticmethod
    def _knowledge(ctx: dict) -> str:
        docs = ctx.get("docs", [])
        q = set(tokenize(ctx.get("question", "")))
        scored: list[tuple[float, int, int, str]] = []
        for d in docs[:3]:
            for pos, s in enumerate(_sentences(d["text"])):
                toks = set(tokenize(s))
                overlap = len(q & toks) + 0.5 * len(q & set(tokenize(d["heading"] + " " + d["title"])))
                if overlap > 0:
                    scored.append((overlap - 0.01 * pos, d["n"], pos, s))
        if not scored:
            return ""
        top = sorted(scored, key=lambda x: -x[0])[:3]
        top.sort(key=lambda x: (x[1], x[2]))  # keep document order
        lines = [f"{s.rstrip('.')}. [{n}]" for _, n, _, s in top]
        return "Here's what our help center says:\n\n" + "\n".join(f"- {line}" for line in lines)

    @staticmethod
    def _tools_reply(ctx: dict) -> str:  # noqa: C901 - one template per outcome
        results: list[dict] = ctx.get("tool_results", [])
        route = ctx.get("route") or {}
        intent = route.get("intent")
        if not results:
            if intent == "address_change":
                return "Which order should I update, and what's the full new address?"
            return "Could you tell me the order number (for example #1042) so I can look into it?"
        last = results[-1]
        if last["name"] == "search_help_center":
            return OfflineLLM._knowledge({"question": ctx.get("question", ""),
                                          "docs": [dict(n=i + 1, **d) for i, d in
                                                   enumerate((last.get("data") or {}).get("results", []))]})
        if not last["ok"]:
            msg = last.get("error") or "That didn't work."
            if last.get("error_code") == "not_found":
                return f"{msg} Could you double-check the number? You can see all your orders on the Orders page."
            if last.get("error_code") in ("not_cancellable", "not_editable", "duplicate", "no_shipment"):
                return f"{msg} Let me know if you'd like me to connect you with a team member."
            return f"Sorry, I couldn't complete that: {msg}"
        data = last["data"] or {}
        name = last["name"]
        if name == "list_customer_orders":
            ask = {"refund": "Which order would you like a refund for?",
                   "cancel": "Which order would you like to cancel?",
                   "address_change": "Which order should I update?"}.get(intent or "", "Which order can I help with?")
            return f"Here are your most recent orders:\n{_order_list(data)}\n\n{ask}"
        if name in ("get_order", "track_shipment"):
            order = (_last(results, "get_order") or {}).get("data") or {}
            ship = data if name == "track_shipment" else order.get("shipment")
            if intent == "address_change" and order:
                if order["status"] == "processing":
                    return (f"Order #{order['order_id']} hasn't shipped yet, so I can change the address. "
                            "What's the full new address?")
                return (f"Order #{order['order_id']} is already {order['status']}, so the address can no longer be "
                        "changed. You can ask the carrier to redirect it using the tracking link.")
            parts = []
            if order:
                parts.append(f"Order #{order['order_id']} ({_items(order)}, total {money(order['total'])}) "
                             f"is **{order['status']}**.")
            if ship:
                status = STATUS_WORDS.get(ship["status"], ship["status"])
                line = f"It's {status} with {ship['carrier']}, tracking number {ship['tracking_no']}."
                if ship.get("eta"):
                    line += f" Estimated delivery: {ship['eta']}."
                parts.append(line)
                parts.append(f"Track it here: {ship['tracking_url']}")
            elif order and order["status"] == "processing":
                parts.append("It hasn't shipped yet; most orders ship within 1 business day.")
            elif order and order.get("delivered_at"):
                parts.append(f"It was delivered on {order['delivered_at']}.")
            return " ".join(parts[:2]) + ("\n\n" + parts[2] if len(parts) > 2 else "")
        if name == "check_refund_eligibility":
            return (f"I'm sorry, order #{data['order_id']} isn't eligible for a refund: {data['reason']} "
                    "If you think this is a mistake, I can connect you with a team member who can take a closer look.")
        if name == "create_refund_request":
            elig = (_last(results, "check_refund_eligibility") or {}).get("data") or {}
            why = f" {elig['reason']}" if elig.get("reason") else ""
            if data["requires_approval"]:
                return (f"I've checked order #{data['order_id']}.{why} I've submitted a refund request for "
                        f"{money(data['amount'])}. Refunds over {money(elig.get('requires_approval_over', 50))} "
                        "are reviewed by our team, so a team member will confirm it shortly (usually within "
                        "1 business day). I'll update you here as soon as it's decided.")
            return (f"I've checked order #{data['order_id']}.{why} I've requested a refund of "
                    f"{money(data['amount'])}, which is within our policy.")
        if name == "cancel_order":
            if data["requires_approval"]:
                return (f"Order #{data['order_id']} has already shipped, so I can't cancel it automatically. "
                        "I've sent a cancellation request to our team; a team member will try to stop the parcel "
                        "and confirm shortly.")
            return f"Order #{data['order_id']} hasn't shipped yet, so I've requested its cancellation."
        if name == "update_shipping_address":
            return f"I've requested the address change for order #{data['order_id']}."
        return "Done."
