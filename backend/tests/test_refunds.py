import asyncio

import pytest
from conftest import as_customer, tool_config
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.seed import DEMO_CUSTOMER_ID as OWNER
from app.db.seed import OTHER_CUSTOMER_ID as STRANGER
from app.models.tables import AuditLog, ToolExecution

URL = "/mock/payments/refunds"


def counts(db: sessionmaker[Session]) -> tuple[int, int]:
    """(ledger rows, refund audit entries)"""
    with db() as session:
        executions = session.scalar(select(func.count()).select_from(ToolExecution))
        audits = session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "refund.initiated")
        )
    return executions, audits


async def test_repeating_a_refund_returns_the_first_result(
    api: AsyncClient, db: sessionmaker[Session]
) -> None:
    headers = as_customer(OWNER, "refund-1")
    first = await api.post(URL, headers=headers, json={"amount_minor": 9900})
    second = await api.post(URL, headers=headers, json={"amount_minor": 9900})

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert first.json()["amount_minor"] == 9900
    assert "idempotent-replayed" not in first.headers
    assert second.headers["idempotent-replayed"] == "true"
    assert counts(db) == (1, 1)


async def test_concurrent_requests_refund_only_once(
    api: AsyncClient, db: sessionmaker[Session]
) -> None:
    headers = as_customer(OWNER, "refund-race")
    responses = await asyncio.gather(
        *(api.post(URL, headers=headers, json={"amount_minor": 9900}) for _ in range(10))
    )

    assert {r.status_code for r in responses} == {200}
    assert len({r.json()["refund_id"] for r in responses}) == 1
    assert sum("idempotent-replayed" not in r.headers for r in responses) == 1
    assert counts(db) == (1, 1)


async def test_different_op_ids_are_different_refunds(
    api: AsyncClient, db: sessionmaker[Session]
) -> None:
    first = await api.post(URL, headers=as_customer(OWNER, "a"), json={"amount_minor": 100})
    second = await api.post(URL, headers=as_customer(OWNER, "b"), json={"amount_minor": 100})

    assert first.json()["refund_id"] != second.json()["refund_id"]
    assert counts(db) == (2, 2)


async def test_reusing_an_op_id_with_another_amount_conflicts(
    api: AsyncClient, db: sessionmaker[Session]
) -> None:
    headers = as_customer(OWNER, "refund-1")
    await api.post(URL, headers=headers, json={"amount_minor": 9900})
    changed = await api.post(URL, headers=headers, json={"amount_minor": 18900})
    status = await api.get(f"{URL}/refund-1", headers=as_customer(OWNER))

    assert changed.status_code == 409
    assert status.json()["amount_minor"] == 9900
    assert counts(db) == (1, 1)


async def test_another_customer_cannot_replay_or_read_a_refund(api: AsyncClient) -> None:
    await api.post(URL, headers=as_customer(OWNER, "refund-1"), json={"amount_minor": 9900})

    replay = await api.post(
        URL, headers=as_customer(STRANGER, "refund-1"), json={"amount_minor": 9900}
    )
    foreign = await api.get(f"{URL}/refund-1", headers=as_customer(STRANGER))
    missing = await api.get(f"{URL}/no-such-op", headers=as_customer(STRANGER))

    assert replay.status_code == 409
    assert replay.json() == {"detail": "Idempotency key already used"}
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()


@pytest.mark.parametrize("amount", [99.0, 99.5, "9900", 0, -100])
async def test_amount_must_be_a_positive_integer(
    api: AsyncClient, db: sessionmaker[Session], amount: object
) -> None:
    response = await api.post(
        URL, headers=as_customer(OWNER, "refund-1"), json={"amount_minor": amount}
    )

    assert response.status_code == 422
    assert counts(db) == (0, 0)


async def test_idempotency_key_is_required(api: AsyncClient) -> None:
    response = await api.post(URL, headers=as_customer(OWNER), json={"amount_minor": 9900})

    assert response.status_code == 422


async def test_refund_tool_is_idempotent(tools: dict, db: sessionmaker[Session]) -> None:
    config = tool_config(OWNER, "refund-tool-1")
    first = await tools["refund"].ainvoke({"amount_minor": 6000}, config=config)
    second = await tools["refund"].ainvoke({"amount_minor": 6000}, config=config)
    status = await tools["get_refund_status"].ainvoke(
        {"op_id": "refund-tool-1"}, config=tool_config(OWNER)
    )

    assert first == second == status
    assert counts(db) == (1, 1)
