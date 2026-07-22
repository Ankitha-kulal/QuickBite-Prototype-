from conftest import as_customer, tool_config
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.seed import DEMO_CUSTOMER_ID as OWNER
from app.models.tables import AuditLog, OutboxMessage

ITEMS = [{"name": "paneer wrap", "quantity": 2}, {"name": "Coke (300 ml)", "quantity": 1}]


async def test_create_order_prices_from_the_menu_and_is_idempotent(tools: dict) -> None:
    config = tool_config(OWNER, "order-1")
    first = await tools["create_order"].ainvoke({"items": ITEMS}, config=config)
    again = await tools["create_order"].ainvoke({"items": list(reversed(ITEMS))}, config=config)
    recent = await tools["list_recent_orders"].ainvoke({"limit": 20}, config=tool_config(OWNER))

    assert first == again
    assert first["total_minor"] == 2 * 18900 + 6000
    assert first["status"] == "placed"
    assert [o["order_id"] for o in recent["orders"]].count(first["order_id"]) == 1
    assert len(recent["orders"]) == 4


async def test_create_order_rejects_unknown_items_without_using_the_key(
    api: AsyncClient,
) -> None:
    headers = as_customer(OWNER, "order-1")
    rejected = await api.post(
        "/mock/orders", headers=headers, json={"items": [{"name": "Sushi", "quantity": 1}]}
    )
    accepted = await api.post("/mock/orders", headers=headers, json={"items": ITEMS})

    assert rejected.status_code == 422
    assert rejected.json() == {"detail": "Unknown menu item: Sushi"}
    assert accepted.status_code == 200


async def test_create_order_rejects_a_caller_supplied_price(api: AsyncClient) -> None:
    response = await api.post(
        "/mock/orders",
        headers=as_customer(OWNER, "order-1"),
        json={"items": [{"name": "Paneer Wrap", "quantity": 1, "unit_price_minor": 1}]},
    )

    assert response.status_code == 422


async def test_op_id_cannot_be_shared_between_operations(api: AsyncClient) -> None:
    headers = as_customer(OWNER, "shared-key")
    await api.post("/mock/orders", headers=headers, json={"items": ITEMS})
    response = await api.post("/mock/payments/refunds", headers=headers, json={"amount_minor": 100})

    assert response.status_code == 409


async def test_support_handoff_is_queued_and_audit_has_no_summary(
    tools: dict, db: sessionmaker[Session]
) -> None:
    summary = "Customer says the food arrived cold."
    result = await tools["create_support_handoff"].ainvoke(
        {"summary": summary}, config=tool_config(OWNER)
    )

    with db() as session:
        message = session.scalars(select(OutboxMessage)).one()
        audit = session.scalars(select(AuditLog)).one()
        assert result == {"handoff_id": message.payload["handoff_id"], "status": "queued"}
        assert message.status == "pending"
        assert message.payload["customer_id"] == OWNER
        assert message.payload["summary"] == summary
        assert summary not in str(audit.details)
