"""Load development data: `python -m app.db.seed`.

Safe to re-run. It resets the seeded rows, moving their dates to be relative to now, and leaves
other data alone.
"""

from datetime import datetime, time, timedelta

from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session, selectinload

from app.config import IST, get_settings
from app.db.faq_content import FAQS
from app.mocks.menu import MENU
from app.models.tables import Customer, Faq, FaqChunk, KioskOrder, Order, OrderItem

DEMO_CUSTOMER_ID = "CUST-1001"
# Owns no orders: use it to check that the demo customer's orders are hidden from others.
OTHER_CUSTOMER_ID = "CUST-2002"
IN_PROGRESS_ORDER_ID = "QB-58231"
KIOSK_ORDER_ID = "K-7741"


def _total(names: list[str]) -> int:
    return sum(MENU[name] for name in names)


def _seed_customers(session: Session) -> None:
    for customer_id, name, number in (
        (DEMO_CUSTOMER_ID, "Demo Customer", 1),
        (OTHER_CUSTOMER_ID, "Second Customer", 2),
    ):
        session.merge(
            Customer(
                id=customer_id,
                name=name,
                phone=f"+91000000000{number}",
                email=f"customer{number}@example.com",
                address="Sample address",
            )
        )
    session.flush()


def _seed_orders(session: Session, now: datetime) -> None:
    today = now.date()
    # As the spec says "Today 1:05 PM", this is in the future if seeded earlier in the day.
    lunch = datetime.combine(today, time(13, 5), IST)
    last_night = datetime.combine(today - timedelta(days=1), time(20, 42), IST)
    orders = [
        # id, status, placed_at, eta_at, delivered_at, items
        (
            "QB-58213",
            "delivered",
            lunch,
            None,
            lunch + timedelta(minutes=35),
            ["Paneer Wrap", "Peri Peri Fries", "Coke (300 ml)"],
        ),
        (
            "QB-58190",
            "delivered",
            last_night,
            None,
            last_night + timedelta(minutes=38),
            ["Family Feast Meal"],
        ),
        (
            IN_PROGRESS_ORDER_ID,
            "out_for_delivery",
            now - timedelta(minutes=15),
            now + timedelta(minutes=20),
            None,
            ["Chicken Biryani"],
        ),
    ]
    for order_id, status, placed_at, eta_at, delivered_at, names in orders:
        session.execute(delete(OrderItem).where(OrderItem.order_id == order_id))
        session.merge(
            Order(
                id=order_id,
                customer_id=DEMO_CUSTOMER_ID,
                channel="app",
                status=status,
                placed_at=placed_at,
                eta_at=eta_at,
                delivered_at=delivered_at,
                total_minor=_total(names),
            )
        )
        session.flush()
        session.add_all(
            OrderItem(order_id=order_id, name=name, quantity=1, unit_price_minor=MENU[name])
            for name in names
        )

    kiosk_items = ["Classic Veg Burger", "Masala Fries"]
    session.merge(
        KioskOrder(
            id=KIOSK_ORDER_ID,
            receipt_no="R-30981",
            store="Indiranagar",
            customer_id=None,
            status="delivered",
            ordered_at=now - timedelta(hours=3),
            items=[
                {"name": name, "quantity": 1, "unit_price_minor": MENU[name]}
                for name in kiosk_items
            ],
            total_minor=_total(kiosk_items),
        )
    )


def _seed_faqs(session: Session) -> None:
    for seed_faq in FAQS:
        faq = session.scalar(
            select(Faq).options(selectinload(Faq.chunks)).where(Faq.slug == seed_faq.slug)
        )
        if faq is None:
            faq = Faq(slug=seed_faq.slug, chunks=[])
            session.add(faq)
        faq.title = seed_faq.title
        faq.category = seed_faq.category

        existing = {chunk.chunk_index: chunk for chunk in faq.chunks}
        chunks = []
        for index, content in enumerate(seed_faq.chunks):
            chunk = existing.get(index) or FaqChunk(chunk_index=index)
            if chunk.content != content:
                chunk.content = content
                chunk.embedding = None  # stale once the text changes
            chunks.append(chunk)
        faq.chunks = chunks


def seed(session: Session, now: datetime | None = None) -> None:
    """Write the seed data in the caller's transaction."""
    now = (now or datetime.now(IST)).astimezone(IST)
    _seed_customers(session)
    _seed_orders(session, now)
    _seed_faqs(session)
    session.flush()


def main() -> None:
    engine = create_engine(get_settings().database_url)
    with Session(engine) as session, session.begin():
        seed(session)
    engine.dispose()
    chunks = sum(len(faq.chunks) for faq in FAQS)
    print(
        f"Seeded 2 customers, 3 app orders, 1 kiosk order, {len(FAQS)} FAQs ({chunks} chunks). "
        "Embeddings are not computed yet."
    )


if __name__ == "__main__":
    main()
