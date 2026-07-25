from datetime import datetime, timedelta

import pytest
from conftest import add_order, as_customer, tool_config
from httpx import AsyncClient
from sqlalchemy.orm import Session, sessionmaker

from app.config import IST
from app.db.seed import DEMO_CUSTOMER_ID as OWNER
from app.db.seed import KIOSK_ORDER_ID
from app.db.seed import OTHER_CUSTOMER_ID as STRANGER
from app.models.tables import KioskOrder


async def search(api: AsyncClient, item: str, customer_id: str = OWNER, **params: int) -> list[str]:
    response = await api.get(
        "/mock/orders/search", headers=as_customer(customer_id), params={"item": item, **params}
    )
    assert response.status_code == 200, response.text
    return [order["order_id"] for order in response.json()["orders"]]


def days_ago(days: int) -> datetime:
    return datetime.now(IST) - timedelta(days=days)


async def test_returns_every_matching_order_of_this_customer(
    api: AsyncClient, db: sessionmaker[Session]
) -> None:
    # More than the default page of recent orders: search must not truncate.
    for days in range(2, 10):
        add_order(db, f"QB-7000{days}", OWNER, ["Paneer Wrap"], days_ago(days))
    add_order(db, "QB-90001", STRANGER, ["Paneer Wrap"])

    found = await search(api, "Paneer Wrap")

    assert set(found) == {"QB-58213", *(f"QB-7000{days}" for days in range(2, 10))}
    assert await search(api, "Paneer Wrap", STRANGER) == ["QB-90001"]


async def test_results_are_newest_first_and_name_the_matched_items(
    api: AsyncClient, db: sessionmaker[Session]
) -> None:
    add_order(db, "QB-70001", OWNER, ["Masala Fries", "Coke (300 ml)"], days_ago(5))

    response = await api.get(
        "/mock/orders/search", headers=as_customer(OWNER), params={"item": "  FRIES "}
    )

    orders = response.json()["orders"]
    placed = [datetime.fromisoformat(o["placed_at"]) for o in orders]
    assert placed == sorted(placed, reverse=True)
    assert {o["order_id"]: [i["name"] for i in o["matched_items"]] for o in orders} == {
        "QB-58213": ["Peri Peri Fries"],
        "QB-70001": ["Masala Fries"],
    }


async def test_lookback_window(api: AsyncClient, db: sessionmaker[Session]) -> None:
    add_order(db, "QB-70029", OWNER, ["Chicken Biryani"], days_ago(29))
    add_order(db, "QB-70031", OWNER, ["Chicken Biryani"], days_ago(31))

    default = await search(api, "biryani")
    wider = await search(api, "biryani", lookback_days=60)

    assert "QB-70029" in default and "QB-70031" not in default
    assert {"QB-70029", "QB-70031"} <= set(wider)


async def test_kiosk_orders_count_only_once_linked(
    api: AsyncClient, db: sessionmaker[Session]
) -> None:
    assert await search(api, "Classic Veg Burger") == []

    with db.begin() as session:
        session.get(KioskOrder, KIOSK_ORDER_ID).customer_id = OWNER

    assert await search(api, "Classic Veg Burger") == [KIOSK_ORDER_ID]
    assert await search(api, "Classic Veg Burger", STRANGER) == []


@pytest.mark.parametrize("item", ["%", "_", "sushi"])
async def test_no_match_is_an_empty_list(api: AsyncClient, item: str) -> None:
    assert await search(api, item) == []


@pytest.mark.parametrize("params", [{"item": "   "}, {"item": "wrap", "lookback_days": 0}])
async def test_invalid_search_is_rejected(api: AsyncClient, params: dict) -> None:
    response = await api.get("/mock/orders/search", headers=as_customer(OWNER), params=params)

    assert response.status_code == 422


async def test_search_tool(tools: dict) -> None:
    result = await tools["search_order_items"].ainvoke(
        {"item": "family feast"}, config=tool_config(OWNER)
    )

    assert result["lookback_days"] == 30
    assert [o["order_id"] for o in result["orders"]] == ["QB-58190"]
