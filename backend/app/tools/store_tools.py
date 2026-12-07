"""The store tools: typed functions over the store database.

These are the single source of truth for what an agent (or any MCP client) can read and do.
The same functions back the in-process tool gateway and the standalone MCP server.

Rules enforced here, in code, not in prompts:
  * Every order tool takes the customer_id of the *session* and checks ownership. An order
    that belongs to someone else looks exactly like an order that does not exist.
  * Write tools only create PENDING actions. Nothing is refunded or cancelled here; the
    backend executes an action after a human (or the auto-approval policy) approves it.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Action, Conversation, Order, Ticket, utcnow


class ToolError(Exception):
    """A tool refused the request. `code` is machine-readable, `message` safe to show."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------- outputs
class OrderItemOut(BaseModel):
    product: str
    qty: int
    price: float


class ShipmentOut(BaseModel):
    order_id: int
    carrier: str
    tracking_no: str
    status: str
    tracking_url: str
    eta: str | None = None


class OrderOut(BaseModel):
    order_id: int
    status: str
    total: float
    refunded_amount: float
    created_at: str
    delivered_at: str | None
    shipping_address: str
    items: list[OrderItemOut]
    shipment: ShipmentOut | None = None


class OrderSummary(BaseModel):
    order_id: int
    status: str
    total: float
    created_at: str
    item_count: int


class OrderList(BaseModel):
    orders: list[OrderSummary]


class Eligibility(BaseModel):
    order_id: int
    eligible: bool
    reason: str
    max_amount: float
    requires_approval_over: float = Field(description="Refunds above this need a human")
    days_since_delivery: int | None = None


class PendingAction(BaseModel):
    action_id: int
    type: str
    status: str
    order_id: int
    amount: float | None = None
    requires_approval: bool
    message: str


class TicketOut(BaseModel):
    ticket_id: int
    priority: str
    status: str


class HelpChunk(BaseModel):
    article_id: int
    title: str
    heading: str
    text: str
    score: float


class HelpResults(BaseModel):
    results: list[HelpChunk]


# ---------------------------------------------------------------------------- helpers
def _iso(dt: datetime | None) -> str | None:
    return dt.date().isoformat() if dt else None


TRACKING_URLS = {
    "UPS": "https://www.ups.com/track?tracknum={}",
    "FedEx": "https://www.fedex.com/fedextrack/?trknbr={}",
    "USPS": "https://tools.usps.com/go/TrackConfirmAction?tLabels={}",
}


def _owned_order(db: Session, customer_id: int, order_id: int) -> Order:
    order = db.get(Order, int(order_id))
    if order is None or order.customer_id != customer_id:
        # Same answer for "missing" and "someone else's": no information leaks.
        raise ToolError("not_found", f"No order #{order_id} was found on your account.")
    return order


def _shipment_out(order: Order) -> ShipmentOut | None:
    s = order.shipment
    if s is None:
        return None
    url = TRACKING_URLS.get(s.carrier, "https://www.google.com/search?q={}").format(s.tracking_no)
    return ShipmentOut(order_id=order.id, carrier=s.carrier, tracking_no=s.tracking_no,
                       status=s.status, tracking_url=url, eta=_iso(s.eta))


def _order_out(order: Order) -> OrderOut:
    return OrderOut(
        order_id=order.id, status=order.status, total=round(order.total, 2),
        refunded_amount=round(order.refunded_amount or 0.0, 2), created_at=_iso(order.created_at) or "",
        delivered_at=_iso(order.delivered_at), shipping_address=order.shipping_address,
        items=[OrderItemOut(product=i.product.name, qty=i.qty, price=i.price) for i in order.items],
        shipment=_shipment_out(order))


def _open_action(db: Session, order_id: int, type_: str) -> Action | None:
    return db.scalar(select(Action).where(Action.order_id == order_id, Action.type == type_,
                                          Action.status.in_(["pending", "approved"])))


# ---------------------------------------------------------------------------- read tools
def get_order(db: Session, customer_id: int, order_id: int) -> OrderOut:
    return _order_out(_owned_order(db, customer_id, order_id))


def list_customer_orders(db: Session, customer_id: int, limit: int = 10) -> OrderList:
    rows = db.scalars(select(Order).where(Order.customer_id == customer_id)
                      .order_by(Order.created_at.desc()).limit(max(1, min(limit, 50))))
    return OrderList(orders=[OrderSummary(order_id=o.id, status=o.status, total=round(o.total, 2),
                                          created_at=_iso(o.created_at) or "",
                                          item_count=sum(i.qty for i in o.items)) for o in rows])


def track_shipment(db: Session, customer_id: int, order_id: int) -> ShipmentOut:
    order = _owned_order(db, customer_id, order_id)
    out = _shipment_out(order)
    if out is None:
        raise ToolError("no_shipment", f"Order #{order.id} has not shipped yet (status: {order.status}).")
    return out


def check_refund_eligibility(db: Session, customer_id: int, order_id: int,
                             now: datetime | None = None) -> Eligibility:
    s = get_settings()
    order = _owned_order(db, customer_id, order_id)
    now = now or utcnow()
    remaining = round((order.total or 0.0) - (order.refunded_amount or 0.0), 2)

    def result(eligible: bool, reason: str, days: int | None = None) -> Eligibility:
        return Eligibility(order_id=order.id, eligible=eligible, reason=reason,
                           max_amount=remaining if eligible else 0.0,
                           requires_approval_over=s.refund_approval_threshold, days_since_delivery=days)

    if _open_action(db, order.id, "refund"):
        return result(False, "A refund request for this order is already being processed.")
    if order.status in ("cancelled", "refunded"):
        return result(False, f"This order is already {order.status} and was refunded in full.")
    if order.status == "processing":
        return result(False, "This order has not shipped yet; it can be cancelled for a full refund instead.")
    if order.status == "shipped":
        return result(False, "This order is still on its way. Refunds can be requested after delivery; "
                             "a cancellation request can be reviewed by our team.")
    if order.delivered_at is None:
        return result(False, "This order has no delivery date yet.")
    days = (now - order.delivered_at).days
    if days > s.refund_window_days:
        return result(False, f"The {s.refund_window_days}-day return window ended "
                             f"{days - s.refund_window_days} days ago (delivered {days} days ago).", days)
    if remaining <= 0:
        return result(False, "Nothing left to refund on this order.", days)
    return result(True, f"Delivered {days} days ago, within the {s.refund_window_days}-day return window.", days)


def search_help_center(db: Session, query: str, top_k: int = 5) -> HelpResults:
    from ..rag.retriever import get_retriever

    hits = get_retriever().search(db, query, top_k=top_k)
    return HelpResults(results=[HelpChunk(article_id=h.article_id, title=h.title, heading=h.heading,
                                          text=h.text, score=round(h.score, 3)) for h in hits])


# ---------------------------------------------------------------------------- write tools
def create_refund_request(db: Session, customer_id: int, order_id: int, amount: float, reason: str,
                          conversation_id: str | None = None) -> PendingAction:
    s = get_settings()
    elig = check_refund_eligibility(db, customer_id, order_id)
    if not elig.eligible:
        raise ToolError("not_eligible", elig.reason)
    amount = round(float(amount), 2)
    if amount <= 0:
        raise ToolError("bad_amount", "The refund amount must be positive.")
    if amount > elig.max_amount:
        raise ToolError("bad_amount", f"The most that can be refunded on order #{order_id} is "
                                      f"${elig.max_amount:.2f}.")
    needs_human = amount > s.refund_approval_threshold
    action = Action(conversation_id=conversation_id, customer_id=customer_id, order_id=order_id,
                    type="refund", status="pending", requires_approval=needs_human,
                    payload_json={"amount": amount, "reason": reason[:500],
                                  "eligibility": elig.model_dump()})
    db.add(action)
    db.flush()
    return PendingAction(action_id=action.id, type="refund", status="pending", order_id=order_id,
                         amount=amount, requires_approval=needs_human,
                         message=("A team member will review this refund." if needs_human else
                                  "Within policy; it will be approved automatically."))


def cancel_order(db: Session, customer_id: int, order_id: int,
                 conversation_id: str | None = None) -> PendingAction:
    order = _owned_order(db, customer_id, order_id)
    if order.status not in ("processing", "shipped"):
        raise ToolError("not_cancellable", f"Order #{order.id} is {order.status} and can't be cancelled."
                        + (" You can start a return instead." if order.status == "delivered" else ""))
    if _open_action(db, order.id, "cancel_order"):
        raise ToolError("duplicate", "A cancellation for this order is already being processed.")
    needs_human = order.status == "shipped"
    action = Action(conversation_id=conversation_id, customer_id=customer_id, order_id=order.id,
                    type="cancel_order", status="pending", requires_approval=needs_human,
                    payload_json={"order_status": order.status, "amount": round(order.total, 2)})
    db.add(action)
    db.flush()
    return PendingAction(action_id=action.id, type="cancel_order", status="pending", order_id=order.id,
                         amount=round(order.total, 2), requires_approval=needs_human,
                         message=("The order has shipped, so a team member will try to stop it."
                                  if needs_human else "The order has not shipped; it can be cancelled."))


def update_shipping_address(db: Session, customer_id: int, order_id: int, new_address: str,
                            conversation_id: str | None = None) -> PendingAction:
    order = _owned_order(db, customer_id, order_id)
    if order.status != "processing":
        raise ToolError("not_editable", f"Order #{order.id} is {order.status}; the address can only be "
                                        "changed before it ships.")
    if len(new_address.strip()) < 8:
        raise ToolError("bad_address", "Please provide the full new address.")
    action = Action(conversation_id=conversation_id, customer_id=customer_id, order_id=order.id,
                    type="update_address", status="pending", requires_approval=False,
                    payload_json={"new_address": new_address.strip()[:300],
                                  "old_address": order.shipping_address})
    db.add(action)
    db.flush()
    return PendingAction(action_id=action.id, type="update_address", status="pending", order_id=order.id,
                         requires_approval=False, message="Address change accepted.")


def create_ticket(db: Session, customer_id: int, conversation_id: str, summary: str,
                  priority: str = "normal") -> TicketOut:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.customer_id != customer_id:
        raise ToolError("not_found", "Conversation not found.")
    priority = priority if priority in ("low", "normal", "high") else "normal"
    ticket = Ticket(conversation_id=conversation_id, summary=summary[:2000], priority=priority)
    db.add(ticket)
    db.flush()
    return TicketOut(ticket_id=ticket.id, priority=priority, status="open")


# ---------------------------------------------------------------------------- execution
def execute_action(db: Session, action: Action) -> None:
    """Apply an APPROVED action to the store. Only the backend calls this, never an agent."""
    if action.status != "approved":
        raise ToolError("not_approved", "Only approved actions can be executed.")
    order = db.get(Order, action.order_id)
    assert order is not None
    if action.type == "refund":
        amount = float(action.payload_json.get("amount", 0))
        order.refunded_amount = round((order.refunded_amount or 0) + amount, 2)
        order.status = "refunded" if order.refunded_amount >= order.total - 0.005 else "partially_refunded"
    elif action.type == "cancel_order":
        order.status = "cancelled"
        order.refunded_amount = order.total
        if order.shipment is not None:
            order.shipment.status = "returned"
    elif action.type == "update_address":
        order.shipping_address = action.payload_json["new_address"]
    action.status = "executed"


def decide_action(db: Session, action: Action, approve: bool, decided_by: str, note: str | None = None) -> None:
    if action.status != "pending":
        raise ToolError("already_decided", f"Action {action.id} is already {action.status}.")
    action.status = "approved" if approve else "rejected"
    action.decided_by = decided_by
    action.decided_at = utcnow()
    action.note = note
    if approve:
        execute_action(db, action)


def refund_window_end(delivered_at: datetime) -> datetime:
    return delivered_at + timedelta(days=get_settings().refund_window_days)
