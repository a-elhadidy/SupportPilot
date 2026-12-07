"""API tests with FastAPI's TestClient: auth, roles, SSE chat, admin flows, limits."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app

from .conftest import sse_events


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def login(client, email, password):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def alex(client):
    return login(client, "alex@example.com", "customer123")


@pytest.fixture
def admin(client):
    return login(client, "admin@nilegear.example", "admin123")


def send(client, headers, message, conversation_id=None):
    r = client.post("/api/chat", json={"message": message, "conversation_id": conversation_id}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    events = sse_events(r.text)
    conv = next(e["id"] for e in events if e["type"] == "conversation")
    final = next((e for e in events if e["type"] in ("message", "notice")), None)
    return conv, final, events


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["db_ok"]


def test_login_wrong_password(client):
    assert client.post("/api/auth/login", json={"email": "alex@example.com", "password": "nope"}).status_code == 401


def test_roles_enforced(client, alex, admin):
    assert client.get("/api/conversations").status_code == 401
    assert client.get("/api/conversations", headers=alex).status_code == 403
    assert client.get("/api/conversations", headers=admin).status_code == 200
    assert client.post("/api/chat", json={"message": "hi"}, headers=admin).status_code == 403
    assert client.get("/api/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_chat_sse_stream(client, alex):
    conv, final, events = send(client, alex, "Where is my order #1042?")
    types = [e["type"] for e in events]
    assert types[0] == "conversation" and types[-1] == "done"
    assert "step" in types and "token" in types
    assert final["content"].startswith("Order #1042")
    assert "".join(e["text"] for e in events if e["type"] == "token") == final["content"]
    h = client.get(f"/api/chat/{conv}", headers=alex).json()
    assert [m["role"] for m in h["messages"]] == ["user", "assistant"]


def test_customer_cannot_read_others_conversation(client, alex):
    conv, _, _ = send(client, alex, "hi")
    jordan = login(client, "jordan@example.com", "customer123")
    assert client.get(f"/api/chat/{conv}", headers=jordan).status_code == 404
    r = client.post("/api/chat", json={"message": "hi", "conversation_id": conv}, headers=jordan)
    assert r.status_code == 404


def test_customer_orders(client, alex):
    orders = client.get("/api/orders", headers=alex).json()
    ids = {o["order_id"] for o in orders}
    assert {1042, 1077, 1001} <= ids and 1050 not in ids


def test_refund_approval_end_to_end(client, alex, admin):
    conv, final, events = send(client, alex, "Refund my order #1077, the item arrived broken.")
    assert final["status"] == "waiting_approval"
    assert any(e["type"] == "approval" for e in events)

    inbox = client.get("/api/conversations?status=waiting_approval", headers=admin).json()
    assert inbox["counts"]["waiting_approval"] == 1
    assert inbox["items"][0]["pending_actions"] == 1
    detail = client.get(f"/api/conversations/{conv}", headers=admin).json()
    action = detail["actions"][0]
    assert action["status"] == "pending" and action["payload"]["eligibility"]["eligible"]
    assert detail["state"]["next"] == ["await_approval"]
    assert any(e["name"] == "check_refund_eligibility" for e in detail["events"])

    r = client.post(f"/api/actions/{action['id']}/decision", json={"decision": "approve"}, headers=admin)
    assert r.status_code == 200 and r.json()["action"]["status"] == "executed"
    assert client.post(f"/api/actions/{action['id']}/decision", json={"decision": "approve"},
                       headers=admin).status_code == 409

    h = client.get(f"/api/chat/{conv}", headers=alex).json()
    assert h["status"] == "ai" and "approved your refund" in h["messages"][-1]["content"]
    order = next(o for o in client.get("/api/orders", headers=alex).json() if o["order_id"] == 1077)
    assert order["status"] == "refunded"


def test_takeover_and_reply(client, alex, admin):
    conv, final, _ = send(client, alex, "I want to talk to a human")
    assert final["status"] == "handed_off"
    assert client.post(f"/api/conversations/{conv}/takeover", headers=admin).json()["status"] == "human"
    client.post(f"/api/conversations/{conv}/reply", json={"message": "Hi Alex, Sam here."}, headers=admin)
    _, notice, _ = send(client, alex, "hi Sam", conv)
    assert notice["type"] == "notice"  # AI stays quiet while a human owns the chat
    msgs = client.get(f"/api/chat/{conv}", headers=alex).json()["messages"]
    assert any(m["role"] == "agent" and "Sam here" in m["content"] for m in msgs)
    assert client.post(f"/api/conversations/{conv}/status", json={"status": "resolved"},
                       headers=admin).json()["status"] == "resolved"


def test_memories_view_and_delete(client, admin):
    mems = client.get("/api/customers/1/memories", headers=admin).json()
    assert mems
    assert client.delete(f"/api/customers/1/memories/{mems[0]['id']}", headers=admin).json()["ok"]
    assert len(client.get("/api/customers/1/memories", headers=admin).json()) == len(mems) - 1


def test_article_upsert_reindexes(client, admin, alex):
    r = client.post("/api/articles", json={
        "title": "Ski rental", "category": "services",
        "body": "## Ski rental\nWe rent skis at our Denver store for $35 per day, helmets included."},
        headers=admin)
    assert r.status_code == 200
    art = client.get(f"/api/articles/{r.json()['id']}", headers=admin).json()
    assert art["index_status"] == "indexed" and art["chunks"] == 1
    _, final, _ = send(client, alex, "Do you rent skis? How much per day?")
    assert "$35" in final["content"] and final["citations"][0]["title"] == "Ski rental"


def test_analytics(client, alex, admin):
    send(client, alex, "Where is my order #1042?")
    conv, _, _ = send(client, alex, "talk to a human please")
    client.post("/api/feedback", json={"conversation_id": conv, "rating": 1}, headers=alex)
    a = client.get("/api/analytics", headers=admin).json()
    t = a["totals"]
    assert t["conversations"] == 2 and t["handoff_rate"] == 0.5 and t["automated_resolution_rate"] == 0.5
    assert t["csat"] == 1.0 and len(a["series"]) == 14


def test_input_limits(client, alex):
    assert client.post("/api/chat", json={"message": "x" * 5000}, headers=alex).status_code == 413
    assert client.post("/api/chat", json={"message": ""}, headers=alex).status_code == 422


def test_rate_limit(client, alex, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "rate_limit_per_minute", 2)
    send(client, alex, "hi")
    send(client, alex, "hi")
    assert client.post("/api/chat", json={"message": "hi"}, headers=alex).status_code == 429
