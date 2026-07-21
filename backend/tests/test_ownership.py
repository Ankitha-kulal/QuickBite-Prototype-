import pytest
from conftest import add_order, as_customer, tool_config
from httpx import AsyncClient
from sqlalchemy.orm import Session, sessionmaker

from app.db.seed import DEMO_CUSTOMER_ID as OWNER
from app.db.seed import IN_PROGRESS_ORDER_ID, KIOSK_ORDER_ID
from app.db.seed import OTHER_CUSTOMER_ID as STRANGER
from app.models.tables import KioskOrder


@pytest.mark.parametrize("suffix", ["", "/tracking"])
async def test_foreign_order_looks_exactly_like_a_missing_one(
    api: AsyncClient, suffix: str
) -> None:
    foreign = await api.get(f"/mock/orders/QB-58213{suffix}", headers=as_customer(STRANGER))
    missing = await api.get(f"/mock/orders/QB-00000{suffix}", headers=as_customer(STRANGER))

    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json() == {"detail": "Order not found"}


async def test_owner_can_read_their_order(api: AsyncClient) -> None:
    response = await api.get("/mock/orders/QB-58213", headers=as_customer(OWNER))

    assert response.status_code == 200
    body = response.json()
    assert body["total_minor"] == 34800
    assert [item["name"] for item in body["items"]] == [
        "Paneer Wrap",
        "Peri Peri Fries",
        "Coke (300 ml)",
    ]


async def test_owner_can_track_the_in_progress_order(api: AsyncClient) -> None:
    response = await api.get(
        f"/mock/orders/{IN_PROGRESS_ORDER_ID}/tracking", headers=as_customer(OWNER)
    )

    assert response.status_code == 200
    assert response.json()["status"] == "out_for_delivery"
    assert response.json()["eta_at"] is not None
    assert response.json()["delivered_at"] is None


async def test_recent_orders_include_only_the_callers(
    api: AsyncClient, db: sessionmaker[Session]
) -> None:
    add_order(db, "QB-90001", STRANGER, ["Paneer Wrap"])

    mine = await api.get("/mock/orders", headers=as_customer(OWNER))
    theirs = await api.get("/mock/orders", headers=as_customer(STRANGER))

    assert {o["order_id"] for o in mine.json()["orders"]} == {
        "QB-58213",
        "QB-58190",
        IN_PROGRESS_ORDER_ID,
    }
    assert [o["order_id"] for o in theirs.json()["orders"]] == ["QB-90001"]


@pytest.mark.parametrize("headers", [{}, {"X-Customer-Id": "CUST-9999"}])
async def test_missing_or_unknown_identity_is_rejected(api: AsyncClient, headers: dict) -> None:
    response = await api.get("/mock/orders/QB-58213", headers=headers)

    assert response.status_code == 401


async def test_unlinked_kiosk_order_is_not_readable_by_id(api: AsyncClient) -> None:
    response = await api.get(f"/mock/orders/{KIOSK_ORDER_ID}", headers=as_customer(OWNER))

    assert response.status_code == 404


async def test_kiosk_order_matches_on_receipt_and_store(api: AsyncClient) -> None:
    response = await api.post(
        "/mock/orders/kiosk/match",
        headers=as_customer(OWNER),
        json={"receipt_no": "r-30981", "store": "indiranagar"},
    )

    assert response.status_code == 200
    assert response.json()["order_id"] == KIOSK_ORDER_ID
    assert response.json()["total_minor"] == 34800


@pytest.mark.parametrize(
    "body",
    [
        {"receipt_no": "R-30981", "store": "Koramangala"},
        {"receipt_no": "R-00000", "store": "Indiranagar"},
    ],
)
async def test_kiosk_match_needs_both_values_to_be_right(api: AsyncClient, body: dict) -> None:
    response = await api.post("/mock/orders/kiosk/match", headers=as_customer(OWNER), json=body)

    assert response.status_code == 404


async def test_kiosk_order_linked_to_someone_else_cannot_be_matched(
    api: AsyncClient, db: sessionmaker[Session]
) -> None:
    with db.begin() as session:
        session.get(KioskOrder, KIOSK_ORDER_ID).customer_id = OWNER

    response = await api.post(
        "/mock/orders/kiosk/match",
        headers=as_customer(STRANGER),
        json={"receipt_no": "R-30981", "store": "Indiranagar"},
    )

    assert response.status_code == 404


@pytest.mark.parametrize("name", ["get_order_details", "get_tracking"])
async def test_tools_enforce_ownership(tools: dict, name: str) -> None:
    result = await tools[name].ainvoke({"order_id": "QB-58213"}, config=tool_config(STRANGER))

    assert result == {"error": {"code": "not_found", "message": "Order not found"}}


async def test_model_cannot_choose_the_customer(tools: dict) -> None:
    result = await tools["get_order_details"].ainvoke(
        {
            "order_id": "QB-58213",
            "customer_id": OWNER,
            "config": {"configurable": {"customer_id": OWNER}},
        },
        config=tool_config(STRANGER),
    )

    assert result["error"]["code"] == "not_found"
