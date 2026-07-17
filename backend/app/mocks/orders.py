"""Mock orders service.

Ownership rule: every lookup filters on the caller's customer_id, so another customer's order
and a missing order produce the same 404.
"""

from collections import Counter
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import IST, get_settings
from app.db.audit import record_audit
from app.db.idempotency import execute_once
from app.db.redis import RedisDep, retry_after
from app.db.session import SessionDep
from app.mocks.deps import CustomerId, IdempotencyKey
from app.mocks.menu import MENU, canonical_name
from app.models.services import (
    CreateOrderRequest,
    Item,
    KioskMatchRequest,
    OrderDetails,
    OrderList,
    OrderSearchHit,
    OrderSearchResult,
    OrderSummary,
    Tracking,
)
from app.models.tables import KioskOrder, Order, OrderItem, order_number_seq

PREPARATION_AND_DELIVERY = timedelta(minutes=40)

router = APIRouter(prefix="/orders", tags=["mock orders"])


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Order not found")


def _local(value: datetime | None) -> datetime | None:
    return value.astimezone(IST) if value else None


def _app_order(order: Order) -> OrderDetails:
    return OrderDetails(
        order_id=order.id,
        channel="app",
        status=order.status,
        placed_at=_local(order.placed_at),
        total_minor=order.total_minor,
        items=[
            Item(name=i.name, quantity=i.quantity, unit_price_minor=i.unit_price_minor)
            for i in order.items
        ],
        eta_at=_local(order.eta_at),
        delivered_at=_local(order.delivered_at),
    )


def _kiosk_order(order: KioskOrder) -> OrderDetails:
    return OrderDetails(
        order_id=order.id,
        channel="kiosk",
        status=order.status,
        placed_at=_local(order.ordered_at),
        total_minor=order.total_minor,
        items=[Item.model_validate(item) for item in order.items],
        store=order.store,
        receipt_no=order.receipt_no,
    )


async def _owned_orders(
    session: AsyncSession,
    customer_id: str,
    *,
    since: datetime | None = None,
    limit: int | None = None,
) -> list[OrderDetails]:
    """The customer's app orders and linked kiosk orders, newest first."""
    app_query = (
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.customer_id == customer_id)
        .order_by(Order.placed_at.desc())
        .limit(limit)
    )
    kiosk_query = (
        select(KioskOrder)
        .where(KioskOrder.customer_id == customer_id)
        .order_by(KioskOrder.ordered_at.desc())
        .limit(limit)
    )
    if since is not None:
        app_query = app_query.where(Order.placed_at >= since)
        kiosk_query = kiosk_query.where(KioskOrder.ordered_at >= since)

    orders = [_app_order(o) for o in await session.scalars(app_query)]
    orders += [_kiosk_order(o) for o in await session.scalars(kiosk_query)]
    orders.sort(key=lambda o: o.placed_at, reverse=True)
    return orders[:limit]


async def _owned_order(session: AsyncSession, customer_id: str, order_id: str) -> OrderDetails:
    order_id = order_id.upper()
    order = await session.scalar(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id, Order.customer_id == customer_id)
    )
    if order is not None:
        return _app_order(order)

    kiosk = await session.scalar(
        select(KioskOrder).where(KioskOrder.id == order_id, KioskOrder.customer_id == customer_id)
    )
    if kiosk is not None:
        return _kiosk_order(kiosk)

    raise _not_found()


@router.get("")
async def list_recent_orders(
    customer_id: CustomerId,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> OrderList:
    orders = await _owned_orders(session, customer_id, limit=limit)
    return OrderList(orders=[OrderSummary.model_validate(o.model_dump()) for o in orders])


# Declared before "/{order_id}" so that "search" is not read as an order id.
@router.get("/search")
async def search_order_items(
    customer_id: CustomerId,
    session: SessionDep,
    item: Annotated[str, Query(min_length=1, max_length=120)],
    lookback_days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> OrderSearchResult:
    needle = " ".join(item.split()).casefold()
    if not needle:
        raise HTTPException(status_code=422, detail="item must not be blank")

    since = datetime.now(IST) - timedelta(days=lookback_days)
    hits = []
    # Deliberately unlimited: the caller needs every matching order to disambiguate.
    for order in await _owned_orders(session, customer_id, since=since):
        matched = [i for i in order.items if needle in i.name.casefold()]
        if matched:
            hits.append(
                OrderSearchHit.model_validate({**order.model_dump(), "matched_items": matched})
            )
    return OrderSearchResult(item=item, lookback_days=lookback_days, orders=hits)


@router.post("/kiosk/match")
async def match_kiosk_order(
    body: KioskMatchRequest,
    customer_id: CustomerId,
    session: SessionDep,
    redis: RedisDep,
) -> OrderDetails:
    """Proof of purchase is the receipt number plus the store. This does not link the order."""
    limit = get_settings().kiosk_match_limit
    if wait := await retry_after(redis, f"rate:kiosk:{customer_id}", limit, 15 * 60):
        raise HTTPException(
            status_code=429,
            detail="Too many receipt lookups",
            headers={"Retry-After": str(wait)},
        )
    kiosk = await session.scalar(
        select(KioskOrder).where(
            func.upper(KioskOrder.receipt_no) == body.receipt_no.upper(),
            func.lower(KioskOrder.store) == body.store.lower(),
        )
    )
    if kiosk is None or kiosk.customer_id not in (None, customer_id):
        raise _not_found()
    ownership = "verified" if kiosk.customer_id == customer_id else "receipt_only"
    return _kiosk_order(kiosk).model_copy(update={"ownership": ownership})


async def order_for_case(
    session: AsyncSession,
    customer_id: str,
    order_id: str,
    receipt_no: str | None,
    store: str | None,
) -> tuple[str, str]:
    """`(order_id, ownership)` if the caller may open a case on this order, else 404."""
    try:
        order = await _owned_order(session, customer_id, order_id)
        return order.order_id, "verified"
    except HTTPException:
        if not (receipt_no and store):
            raise
    kiosk = await session.get(KioskOrder, order_id.upper())
    if (
        kiosk is None
        or kiosk.customer_id is not None
        or kiosk.receipt_no.upper() != receipt_no.upper()
        or kiosk.store.lower() != store.lower()
    ):
        raise _not_found()
    return kiosk.id, "receipt_only"


@router.get("/{order_id}")
async def get_order_details(
    order_id: str, customer_id: CustomerId, session: SessionDep
) -> OrderDetails:
    return await _owned_order(session, customer_id, order_id)


@router.get("/{order_id}/tracking")
async def get_tracking(order_id: str, customer_id: CustomerId, session: SessionDep) -> Tracking:
    order = await _owned_order(session, customer_id, order_id)
    return Tracking.model_validate(order.model_dump())


@router.post("")
async def create_order(
    body: CreateOrderRequest,
    customer_id: CustomerId,
    op_id: IdempotencyKey,
    session: SessionDep,
    response: Response,
) -> OrderDetails:
    quantities: Counter[str] = Counter()
    for line in body.items:
        name = canonical_name(line.name)
        if name is None:
            raise HTTPException(status_code=422, detail=f"Unknown menu item: {line.name}")
        quantities[name] += line.quantity
    lines = sorted(quantities.items())

    async def place() -> dict[str, Any]:
        number = await session.scalar(select(order_number_seq.next_value()))
        now = datetime.now(IST)
        order = Order(
            id=f"QB-{number}",
            customer_id=customer_id,
            channel="app",
            status="placed",
            placed_at=now,
            eta_at=now + PREPARATION_AND_DELIVERY,
            delivered_at=None,
            # Prices come from the menu, never from the caller.
            total_minor=sum(MENU[name] * quantity for name, quantity in lines),
            items=[
                OrderItem(name=name, quantity=quantity, unit_price_minor=MENU[name])
                for name, quantity in lines
            ],
        )
        session.add(order)
        await session.flush()
        record_audit(
            session,
            customer_id=customer_id,
            action="order.created",
            entity_type="order",
            entity_id=order.id,
            details={"total_minor": order.total_minor, "op_id": op_id},
        )
        return _app_order(order).model_dump(mode="json")

    result, replayed = await execute_once(
        session,
        op_id=op_id,
        tool_name="create_order",
        customer_id=customer_id,
        request={"items": [{"name": name, "quantity": quantity} for name, quantity in lines]},
        effect=place,
    )
    await session.commit()
    if replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return OrderDetails.model_validate(result)
