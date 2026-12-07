"""Seed the fictional "Nile Gear" store: 50 customers, 300 orders, products, shipments,
26 help-center articles, demo logins and a few customer memories.

    python -m app.seed            # create tables (SQLite) + seed if empty + index articles
    python -m app.seed --reset    # drop everything first

All data is fake. A handful of orders are hand-made so demos and evals are predictable:

  customer 1 (Alex Rivera, alex@example.com / customer123)
    #1042  shipped, in transit            -> "where is my order #1042?"
    #1001  delivered 10 days ago, $34.99  -> refund eligible, under threshold (auto-approved)
    #1077  delivered 5 days ago, $189.00  -> refund eligible, over threshold (human approval)
    #1003  delivered 60 days ago, $79.99  -> outside the 30-day window (not eligible)
    #1101  processing, $69.98             -> cancellation allowed
    #1120  shipped, $144.97               -> cancelling needs human approval
  customer 2 (Jordan Lee, jordan@example.com / customer123)
    #1050  delivered                      -> used to test that Alex cannot see it
  admin: admin@nilegear.example / admin123
"""
from __future__ import annotations

import argparse
import random
import re
from datetime import timedelta
from pathlib import Path

import bcrypt
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import Base, get_engine, init_db, session_scope
from .models import Customer, CustomerMemory, HelpArticle, Order, OrderItem, Product, Shipment, User, utcnow

ARTICLES_DIR = Path(__file__).parent / "data" / "help_articles"

PRODUCTS = [
    ("Velocity Road Running Shoe", "footwear", 119.99), ("TrailBlaze GTX Trail Shoe", "footwear", 149.99),
    ("Sprint Spike Track Shoe", "footwear", 89.99), ("Striker FG Football Boot", "footwear", 99.00),
    ("CourtPro Tennis Shoe", "footwear", 109.00), ("Recovery Slide", "footwear", 29.99),
    ("Merino Running Socks (3-pack)", "apparel", 24.99), ("AeroDry Running Tee", "apparel", 34.99),
    ("Thermal Base Layer Top", "apparel", 49.99), ("StormShell Rain Jacket", "apparel", 159.00),
    ("Flex Training Shorts", "apparel", 39.99), ("Compression Leggings", "apparel", 59.99),
    ("Pro Cycling Bib Shorts", "apparel", 129.00), ("Swim Jammer", "apparel", 44.99),
    ("Nile Gear Pro Tennis Racket", "equipment", 189.00), ("Graphite Squash Racket", "equipment", 79.99),
    ("Match Football Size 5", "equipment", 39.99), ("Indoor Basketball", "equipment", 34.99),
    ("Adjustable Dumbbells 24kg", "equipment", 299.00), ("Yoga Mat 6mm", "equipment", 39.99),
    ("Resistance Band Set", "equipment", 24.99), ("Kettlebell 16kg", "equipment", 64.99),
    ("Speed Jump Rope", "equipment", 14.99), ("Foam Roller", "equipment", 29.99),
    ("Trail 29er Mountain Bike", "bikes", 1249.00), ("Urban Commuter Bike", "bikes", 699.00),
    ("Kids Balance Bike", "bikes", 129.00), ("Aero Road Helmet", "bikes", 149.00),
    ("Bike Repair Kit", "bikes", 34.99), ("LED Bike Light Set", "bikes", 44.99),
    ("Insulated Water Bottle 750ml", "accessories", 24.99), ("Hydration Vest 5L", "accessories", 89.99),
    ("GPS Sports Watch", "accessories", 249.00), ("Gym Duffel Bag", "accessories", 59.99),
    ("Swim Goggles", "accessories", 19.99), ("Mouthguard", "accessories", 14.99),
    ("Sweatband Set", "accessories", 9.99), ("Running Cap", "accessories", 24.99),
    ("Energy Gel Box (12)", "accessories", 29.99), ("Headlamp 400 lumen", "accessories", 39.99),
]

FIRST = ["Alex", "Jordan", "Sam", "Taylor", "Morgan", "Casey", "Riley", "Jamie", "Avery", "Quinn",
         "Drew", "Reese", "Skyler", "Cameron", "Dakota", "Emerson", "Finley", "Harper", "Kai", "Logan",
         "Mason", "Noa", "Parker", "Rowan", "Sage"]
LAST = ["Rivera", "Lee", "Patel", "Nguyen", "Garcia", "Kim", "Okafor", "Silva", "Novak", "Haddad",
        "Schmidt", "Rossi", "Tanaka", "Dubois", "Kowalski", "Hassan", "Murphy", "Costa", "Larsen", "Ali"]
STREETS = ["Oak St", "Maple Ave", "Pine Rd", "Cedar Ln", "Elm St", "Lakeview Dr", "Hill St", "River Rd"]
CITIES = ["Austin, TX", "Denver, CO", "Portland, OR", "Chicago, IL", "Boston, MA", "Atlanta, GA",
          "Seattle, WA", "Phoenix, AZ"]
CARRIERS = ["UPS", "FedEx", "USPS"]

DEMO_PASSWORD = "customer123"
ADMIN_EMAIL, ADMIN_PASSWORD = "admin@nilegear.example", "admin123"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=8)).decode()


def parse_article(path: Path) -> dict:
    raw = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.*)", raw, re.S)
    meta, body = (m.group(1), m.group(2)) if m else ("", raw)
    fields = dict(line.split(":", 1) for line in meta.splitlines() if ":" in line)
    return {"slug": path.stem, "title": fields.get("title", path.stem).strip(),
            "category": fields.get("category", "general").strip(), "body": body.strip()}


def _tracking(rng: random.Random, carrier: str) -> str:
    if carrier == "UPS":
        return "1Z" + "".join(rng.choices("0123456789ABCDEFGHJKLMNPRSTUVWXYZ", k=16))
    if carrier == "FedEx":
        return "".join(rng.choices("0123456789", k=12))
    return "9400" + "".join(rng.choices("0123456789", k=18))


def _add_order(db: Session, rng: random.Random, products: list[Product], *, oid: int, customer: Customer,
               status: str, days_ago: int, items: list[tuple[int, int]] | None = None,
               delivered_days_ago: int | None = None, shipment_status: str | None = None) -> Order:
    now = utcnow()
    if items is None:
        picks = rng.sample(products, k=rng.choice([1, 1, 2, 2, 3]))
        items = [(p.id, rng.choice([1, 1, 1, 2])) for p in picks]
    by_id = {p.id: p for p in products}
    total = round(sum(by_id[pid].price * qty for pid, qty in items), 2)
    order = Order(id=oid, customer_id=customer.id, status=status, total=total,
                  shipping_address=f"{rng.randint(10, 999)} {rng.choice(STREETS)}, {rng.choice(CITIES)}",
                  created_at=now - timedelta(days=days_ago, hours=rng.randint(0, 20)))
    if status in ("delivered", "refunded", "partially_refunded"):
        dd = delivered_days_ago if delivered_days_ago is not None else max(days_ago - rng.randint(2, 5), 0)
        order.delivered_at = now - timedelta(days=dd)
    if status == "refunded":
        order.refunded_amount = total
    for pid, qty in items:
        order.items.append(OrderItem(product_id=pid, qty=qty, price=by_id[pid].price))
    db.add(order)
    if status in ("shipped", "delivered", "refunded", "partially_refunded"):
        carrier = rng.choice(CARRIERS)
        sstatus = shipment_status or ("delivered" if status != "shipped" else
                                      rng.choice(["label_created", "in_transit", "in_transit",
                                                  "out_for_delivery"]))
        eta = None if sstatus == "delivered" else now + timedelta(days=rng.randint(1, 4))
        db.add(Shipment(order_id=oid, carrier=carrier, tracking_no=_tracking(rng, carrier),
                        status=sstatus, eta=eta))
    return order


def seed(db: Session, n_customers: int = 50, n_orders: int = 300) -> dict:
    if db.scalar(select(Customer.id).limit(1)) is not None:
        return {"seeded": False}
    rng = random.Random(42)

    products = [Product(id=i + 1, name=n, category=c, price=p) for i, (n, c, p) in enumerate(PRODUCTS)]
    db.add_all(products)

    customers: list[Customer] = []
    names: set[str] = set()
    for i in range(n_customers):
        if i == 0:
            first, last = "Alex", "Rivera"
        elif i == 1:
            first, last = "Jordan", "Lee"
        else:
            while True:
                first, last = rng.choice(FIRST), rng.choice(LAST)
                if f"{first} {last}" not in names:
                    break
        names.add(f"{first} {last}")
        email = f"{first}.{last}".lower() + ("" if i < 2 else f"{i}") + "@example.com"
        if i == 0:
            email = "alex@example.com"
        if i == 1:
            email = "jordan@example.com"
        customers.append(Customer(id=i + 1, name=f"{first} {last}", email=email,
                                  created_at=utcnow() - timedelta(days=rng.randint(60, 900))))
    db.add_all(customers)
    db.flush()

    alex, jordan = customers[0], customers[1]
    pid = {p.name: p.id for p in products}
    fixed = [
        dict(oid=1042, customer=alex, status="shipped", days_ago=3, shipment_status="in_transit",
             items=[(pid["Velocity Road Running Shoe"], 1), (pid["Insulated Water Bottle 750ml"], 1)]),
        dict(oid=1001, customer=alex, status="delivered", days_ago=14, delivered_days_ago=10,
             items=[(pid["AeroDry Running Tee"], 1)]),
        dict(oid=1077, customer=alex, status="delivered", days_ago=8, delivered_days_ago=5,
             items=[(pid["Nile Gear Pro Tennis Racket"], 1)]),
        dict(oid=1003, customer=alex, status="delivered", days_ago=66, delivered_days_ago=60,
             items=[(pid["Graphite Squash Racket"], 1)]),
        dict(oid=1101, customer=alex, status="processing", days_ago=0,
             items=[(pid["Compression Leggings"], 1), (pid["Sweatband Set"], 1)]),
        dict(oid=1120, customer=alex, status="shipped", days_ago=2, shipment_status="label_created",
             items=[(pid["Hydration Vest 5L"], 1), (pid["Energy Gel Box (12)"], 1), (pid["Running Cap"], 1)]),
        dict(oid=1150, customer=alex, status="cancelled", days_ago=40,
             items=[(pid["Yoga Mat 6mm"], 1)]),
        dict(oid=1050, customer=jordan, status="delivered", days_ago=12, delivered_days_ago=9,
             items=[(pid["GPS Sports Watch"], 1)]),
        dict(oid=1051, customer=jordan, status="shipped", days_ago=1, shipment_status="in_transit",
             items=[(pid["Swim Goggles"], 2)]),
    ]
    fixed_ids = {f["oid"] for f in fixed}
    for f in fixed:
        _add_order(db, rng, products, **f)  # type: ignore[arg-type]

    statuses = ["delivered"] * 60 + ["shipped"] * 15 + ["processing"] * 10 + ["cancelled"] * 5 + \
        ["refunded"] * 6 + ["partially_refunded"] * 4
    oid = 1000
    made = len(fixed)
    while made < n_orders:
        oid += 1
        if oid in fixed_ids:
            continue
        status = rng.choice(statuses)
        days = {"processing": rng.randint(0, 1), "shipped": rng.randint(1, 4)}.get(status, rng.randint(5, 200))
        cust = rng.choice(customers[2:])
        o = _add_order(db, rng, products, oid=oid, customer=cust, status=status, days_ago=days)
        if status == "partially_refunded":
            o.refunded_amount = round(o.total / 2, 2)
        made += 1

    db.add_all([
        User(email=alex.email, name=alex.name, password_hash=hash_password(DEMO_PASSWORD),
             role="customer", customer_id=alex.id),
        User(email=jordan.email, name=jordan.name, password_hash=hash_password(DEMO_PASSWORD),
             role="customer", customer_id=jordan.id),
        User(email=ADMIN_EMAIL, name="Sam (Support)", password_hash=hash_password(ADMIN_PASSWORD),
             role="admin"),
    ])
    db.add_all([
        CustomerMemory(customer_id=alex.id, fact="Prefers email updates over SMS", source="seed"),
        CustomerMemory(customer_id=alex.id, fact="Order #1150 was cancelled and refunded in full",
                       source="seed"),
    ])
    for path in sorted(ARTICLES_DIR.glob("*.md")):
        db.add(HelpArticle(**parse_article(path)))
    db.flush()
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        # Explicit ids were used above; move the sequences past them.
        from sqlalchemy import text

        for table in ("customers", "products", "orders"):
            db.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), (SELECT MAX(id) FROM {table}))"))
    return {"seeded": True, "customers": len(customers), "orders": made, "products": len(products)}


def run(reset: bool = False, index: bool = True) -> dict:
    if reset:
        Base.metadata.drop_all(get_engine())
    init_db()
    with session_scope() as db:
        result = seed(db)
    if index:
        from .rag.indexer import reindex_all

        result["indexed_chunks"] = reindex_all()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--no-index", action="store_true")
    args = parser.parse_args()
    print(run(reset=args.reset, index=not args.no_index))
