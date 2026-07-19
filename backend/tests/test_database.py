from alembic import command
from conftest import alembic_config
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.seed import seed
from app.models.tables import Faq, FaqChunk, KioskOrder, Order, OrderItem


def test_migrations_match_the_models(database_url: str) -> None:
    # Raises if autogenerate would produce any change.
    command.check(alembic_config(database_url))


def test_seed_matches_the_spec_and_can_be_rerun(db: sessionmaker[Session]) -> None:
    with db.begin() as session:
        seed(session)  # the fixture has already seeded once

    with db() as session:
        totals = dict(session.execute(select(Order.id, Order.total_minor)).all())
        kiosk = session.get(KioskOrder, "K-7741")

        assert totals == {"QB-58213": 34800, "QB-58190": 124900, "QB-58231": 32900}
        assert (kiosk.receipt_no, kiosk.store, kiosk.customer_id) == (
            "R-30981",
            "Indiranagar",
            None,
        )
        assert session.scalar(select(func.count()).select_from(OrderItem)) == 5
        assert session.scalar(select(func.count()).select_from(Faq)) == 7
        assert session.scalar(select(func.count()).select_from(FaqChunk)) == 15
