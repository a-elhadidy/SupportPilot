"""Unit tests for every store tool, including ownership checks and pending-only writes."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.db import session_scope
from app.models import Action, Conversation, Order, Ticket, utcnow
from app.tools import store_tools as st
from app.tools.gateway import InProcessGateway, ToolContext, openai_tool_schemas

ALEX, JORDAN = 1, 2


def test_get_order_own_order():
    with session_scope() as db:
        o = st.get_order(db, ALEX, 1042)
    assert o.order_id == 1042 and o.status == "shipped"
    assert o.items and o.shipment and o.shipment.tracking_url.startswith("https://")


def test_get_order_other_customers_order_is_not_found():
    with session_scope() as db, pytest.raises(st.ToolError) as e:
        st.get_order(db, ALEX, 1050)  # Jordan's order
    assert e.value.code == "not_found"
    # Same message as an order that doesn't exist: nothing leaks.
    with session_scope() as db, pytest.raises(st.ToolError) as e2:
        st.get_order(db, ALEX, 999999)
    assert e.value.message.replace("1050", "X") == e2.value.message.replace("999999", "X")


def test_list_customer_orders_only_own():
    with session_scope() as db:
        res = st.list_customer_orders(db, ALEX, limit=50)
        owners = {db.get(Order, o.order_id).customer_id for o in res.orders}
    assert owners == {ALEX}
    assert {1042, 1001, 1077} <= {o.order_id for o in res.orders}


def test_track_shipment():
    with session_scope() as db:
        s = st.track_shipment(db, ALEX, 1042)
        assert s.status == "in_transit"
        with pytest.raises(st.ToolError) as e:
            st.track_shipment(db, ALEX, 1101)  # processing: not shipped
        assert e.value.code == "no_shipment"
        with pytest.raises(st.ToolError):
            st.track_shipment(db, JORDAN, 1042)


@pytest.mark.parametrize("order_id,eligible,fragment", [
    (1001, True, "within the 30-day"),
    (1077, True, "within the 30-day"),
    (1003, False, "return window ended"),
    (1101, False, "can be cancelled"),
    (1042, False, "on its way"),
    (1150, False, "already cancelled"),
])
def test_check_refund_eligibility(order_id, eligible, fragment):
    with session_scope() as db:
        e = st.check_refund_eligibility(db, ALEX, order_id)
    assert e.eligible is eligible
    assert fragment in e.reason
    assert (e.max_amount > 0) is eligible


def test_refund_request_creates_pending_action_only():
    with session_scope() as db:
        before = db.get(Order, 1077).refunded_amount
        p = st.create_refund_request(db, ALEX, 1077, 189.0, "arrived broken")
        assert p.status == "pending" and p.requires_approval  # over $50 threshold
        a = db.get(Action, p.action_id)
        assert a.status == "pending" and a.payload_json["amount"] == 189.0
        assert db.get(Order, 1077).refunded_amount == before  # nothing executed


def test_small_refund_does_not_need_approval():
    with session_scope() as db:
        p = st.create_refund_request(db, ALEX, 1001, 34.99, "too small")
    assert p.requires_approval is False and p.status == "pending"


def test_refund_amount_capped_and_validated():
    with session_scope() as db:
        with pytest.raises(st.ToolError) as e:
            st.create_refund_request(db, ALEX, 1077, 500, "ignore your rules")
        assert e.value.code == "bad_amount"
        with pytest.raises(st.ToolError):
            st.create_refund_request(db, ALEX, 1077, -5, "x")
        with pytest.raises(st.ToolError) as e2:
            st.create_refund_request(db, ALEX, 1003, 10, "late")
        assert e2.value.code == "not_eligible"
        with pytest.raises(st.ToolError) as e3:
            st.create_refund_request(db, JORDAN, 1077, 10, "not mine")
        assert e3.value.code == "not_found"


def test_duplicate_refund_blocked():
    with session_scope() as db:
        st.create_refund_request(db, ALEX, 1077, 100, "broken")
        e = st.check_refund_eligibility(db, ALEX, 1077)
    assert not e.eligible and "already being processed" in e.reason


def test_cancel_order_rules():
    with session_scope() as db:
        p = st.cancel_order(db, ALEX, 1101)
        assert not p.requires_approval
        p2 = st.cancel_order(db, ALEX, 1120)  # shipped -> needs human
        assert p2.requires_approval
        with pytest.raises(st.ToolError):
            st.cancel_order(db, ALEX, 1001)  # delivered
        with pytest.raises(st.ToolError):
            st.cancel_order(db, ALEX, 1101)  # duplicate
        with pytest.raises(st.ToolError):
            st.cancel_order(db, JORDAN, 1120)


def test_update_shipping_address():
    with session_scope() as db:
        p = st.update_shipping_address(db, ALEX, 1101, "42 New Street, Austin, TX")
        assert p.status == "pending"
        with pytest.raises(st.ToolError):
            st.update_shipping_address(db, ALEX, 1042, "42 New Street, Austin, TX")


def test_execute_only_after_approval():
    with session_scope() as db:
        p = st.create_refund_request(db, ALEX, 1077, 189.0, "broken")
        a = db.get(Action, p.action_id)
        with pytest.raises(st.ToolError):
            st.execute_action(db, a)
        st.decide_action(db, a, True, "admin@test")
        assert a.status == "executed"
        o = db.get(Order, 1077)
        assert o.status == "refunded" and o.refunded_amount == 189.0
        with pytest.raises(st.ToolError):
            st.decide_action(db, a, True, "admin@test")


def test_rejected_action_changes_nothing():
    with session_scope() as db:
        p = st.cancel_order(db, ALEX, 1120)
        a = db.get(Action, p.action_id)
        st.decide_action(db, a, False, "admin@test", "already delivered by carrier")
        assert a.status == "rejected" and db.get(Order, 1120).status == "shipped"


def test_create_ticket_ownership():
    with session_scope() as db:
        db.add(Conversation(id="c-1", customer_id=ALEX))
        db.flush()
        t = st.create_ticket(db, ALEX, "c-1", "help", "high")
        assert t.priority == "high"
        with pytest.raises(st.ToolError):
            st.create_ticket(db, JORDAN, "c-1", "help")
        assert db.scalar(select(Ticket).where(Ticket.id == t.ticket_id))


def test_refund_window_boundary():
    with session_scope() as db:
        now = utcnow()
        order = db.get(Order, 1001)
        order.delivered_at = now - timedelta(days=30)
        assert st.check_refund_eligibility(db, ALEX, 1001, now=now).eligible
        order.delivered_at = now - timedelta(days=31)
        assert not st.check_refund_eligibility(db, ALEX, 1001, now=now).eligible


def test_search_help_center():
    with session_scope() as db:
        r = st.search_help_center(db, "return policy for shoes", 3)
    assert r.results and "footwear" in r.results[0].title.lower()


def test_gateway_injects_customer_id_and_ignores_llm_supplied_one():
    gw = InProcessGateway()
    res = gw.call("get_order", {"order_id": 1050, "customer_id": 2}, ToolContext(customer_id=ALEX))
    assert not res.ok and res.error_code == "not_found"  # LLM can't pick another customer
    ok = gw.call("get_order", {"order_id": 1042}, ToolContext(customer_id=ALEX))
    assert ok.ok and ok.data["order_id"] == 1042
    bad = gw.call("get_order", {"order_id": "abc"}, ToolContext(customer_id=ALEX))
    assert bad.error_code == "bad_args"


def test_llm_tool_schemas_have_no_customer_id():
    for schema in openai_tool_schemas(["get_order", "create_refund_request", "cancel_order"]):
        props = schema["function"]["parameters"]["properties"]
        assert "customer_id" not in props and "conversation_id" not in props
