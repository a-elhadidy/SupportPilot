"""Database tables (spec section 6, plus users, customer memories and an event log)."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DDL, ForeignKey, Integer, Numeric, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .config import get_settings
from .db import Base, Embedding


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    orders: Mapped[list[Order]] = relationship(back_populates="customer")


class User(Base):
    """A login. Customers have role=customer and a customer_id; staff have role=admin."""

    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20), default="customer")
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), nullable=True)


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(60), index=True)
    price: Mapped[float] = mapped_column(Numeric(10, 2, asdecimal=False))


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    # processing | shipped | delivered | cancelled | refunded | partially_refunded
    status: Mapped[str] = mapped_column(String(30), index=True)
    total: Mapped[float] = mapped_column(Numeric(10, 2, asdecimal=False))
    refunded_amount: Mapped[float] = mapped_column(Numeric(10, 2, asdecimal=False), default=0.0)
    shipping_address: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    delivered_at: Mapped[datetime | None] = mapped_column(nullable=True)

    customer: Mapped[Customer] = relationship(back_populates="orders")
    items: Mapped[list[OrderItem]] = relationship(back_populates="order", cascade="all, delete-orphan")
    shipment: Mapped[Shipment | None] = relationship(back_populates="order", uselist=False)


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Numeric(10, 2, asdecimal=False))

    order: Mapped[Order] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()


class Shipment(Base):
    __tablename__ = "shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True)
    carrier: Mapped[str] = mapped_column(String(40))
    tracking_no: Mapped[str] = mapped_column(String(60))
    # label_created | in_transit | out_for_delivery | delivered | returned
    status: Mapped[str] = mapped_column(String(30))
    eta: Mapped[datetime | None] = mapped_column(nullable=True)

    order: Mapped[Order] = relationship(back_populates="shipment")


class HelpArticle(Base):
    __tablename__ = "help_articles"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(60), default="general")
    body: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    # queued | indexing | indexed | failed
    index_status: Mapped[str] = mapped_column(String(20), default="queued")
    indexed_at: Mapped[datetime | None] = mapped_column(nullable=True)

    chunks: Mapped[list[ArticleChunk]] = relationship(back_populates="article",
                                                      cascade="all, delete-orphan")


class ArticleChunk(Base):
    __tablename__ = "article_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("help_articles.id", ondelete="CASCADE"),
                                            index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    heading: Mapped[str] = mapped_column(String(200), default="")
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list | None] = mapped_column(Embedding(get_settings().embedding_dim),
                                                   nullable=True)
    embedder: Mapped[str] = mapped_column(String(60), default="")
    # On Postgres a generated `tsv tsvector` column + GIN index is added below.

    article: Mapped[HelpArticle] = relationship(back_populates="chunks")


event.listen(Base.metadata, "before_create",
             DDL("CREATE EXTENSION IF NOT EXISTS vector").execute_if(dialect="postgresql"))
event.listen(ArticleChunk.__table__, "after_create", DDL(
    "ALTER TABLE article_chunks ADD COLUMN IF NOT EXISTS tsv tsvector "
    "GENERATED ALWAYS AS (to_tsvector('english', coalesce(heading,'') || ' ' || text)) STORED; "
    "CREATE INDEX IF NOT EXISTS ix_article_chunks_tsv ON article_chunks USING gin (tsv); "
    "CREATE INDEX IF NOT EXISTS ix_article_chunks_embedding ON article_chunks "
    "USING hnsw (embedding vector_cosine_ops)").execute_if(dialect="postgresql"))


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    # ai | waiting_approval | handed_off | human | resolved
    status: Mapped[str] = mapped_column(String(30), default="ai", index=True)
    intent: Mapped[str | None] = mapped_column(String(30), nullable=True)
    sentiment: Mapped[str | None] = mapped_column(String(20), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    assignee: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(nullable=True)

    customer: Mapped[Customer] = relationship()
    messages: Mapped[list[Message]] = relationship(back_populates="conversation",
                                                   order_by="Message.id")


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # user | assistant | agent (human) | system
    content: Mapped[str] = mapped_column(Text)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 6, asdecimal=False), default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    meta: Mapped[dict] = mapped_column(default=dict)  # citations, intent, steps
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class Action(Base):
    """A proposed write (refund, cancellation, address change). Agents only create these."""

    __tablename__ = "actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"),
                                                        nullable=True, index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    type: Mapped[str] = mapped_column(String(30))  # refund | cancel_order | update_address
    payload_json: Mapped[dict] = mapped_column(default=dict)
    # pending | approved | rejected | executed | failed
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    requires_approval: Mapped[bool] = mapped_column(default=True)
    decided_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Ticket(Base):
    __tablename__ = "tickets"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    summary: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(10), default="normal")  # low|normal|high
    assignee: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | closed
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Feedback(Base):
    __tablename__ = "feedback"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"), nullable=True)
    rating: Mapped[int] = mapped_column(Integer)  # 1 = thumbs up, 0 = thumbs down
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class CustomerMemory(Base):
    """Long-term facts about a customer, loaded at the start of every chat."""

    __tablename__ = "customer_memories"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    fact: Mapped[str] = mapped_column(String(300))
    source: Mapped[str] = mapped_column(String(60), default="agent")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Event(Base):
    """Timeline of agent steps and tool calls, shown in the admin conversation view."""

    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # node | tool | critic | approval | handoff
    name: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
