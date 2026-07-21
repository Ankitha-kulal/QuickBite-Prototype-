import re
from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from app.models.services import ORDER_ID_PATTERN, NewOrderItem
from app.tools.client import ServiceClient, ToolResult, not_found
from app.tools.context import customer_id_from, op_id_from

OrderId = Annotated[str, Field(description="Order id exactly as given, for example QB-58213.")]


class ListRecentOrdersArgs(BaseModel):
    limit: int = Field(5, ge=1, le=20, description="How many orders to return, newest first.")


class OrderIdArgs(BaseModel):
    order_id: OrderId


class SearchOrderItemsArgs(BaseModel):
    item: str = Field(min_length=1, max_length=120, description="Item name or part of it.")
    lookback_days: int = Field(30, ge=1, le=365, description="How far back to search.")


class MatchKioskOrderArgs(BaseModel):
    receipt_no: str = Field(min_length=1, description="Receipt number printed on the receipt.")
    store: str = Field(min_length=1, description="Name of the store where the kiosk was.")


class CreateOrderArgs(BaseModel):
    items: list[NewOrderItem] = Field(
        min_length=1, max_length=20, description="Menu item names and quantities."
    )


def build_order_tools(client: ServiceClient) -> list[BaseTool]:
    async def list_recent_orders(config: RunnableConfig, limit: int = 5) -> ToolResult:
        return await client.request(
            "GET", "/orders", customer_id=customer_id_from(config), params={"limit": limit}
        )

    async def get_order_details(order_id: str, config: RunnableConfig) -> ToolResult:
        customer_id = customer_id_from(config)
        # Anything that is not an order id must not reach the URL path.
        if not re.fullmatch(ORDER_ID_PATTERN, order_id):
            return not_found()
        return await client.request("GET", f"/orders/{order_id}", customer_id=customer_id)

    async def search_order_items(
        item: str, config: RunnableConfig, lookback_days: int = 30
    ) -> ToolResult:
        return await client.request(
            "GET",
            "/orders/search",
            customer_id=customer_id_from(config),
            params={"item": item, "lookback_days": lookback_days},
        )

    async def match_kiosk_order(receipt_no: str, store: str, config: RunnableConfig) -> ToolResult:
        return await client.request(
            "POST",
            "/orders/kiosk/match",
            customer_id=customer_id_from(config),
            json={"receipt_no": receipt_no, "store": store},
        )

    async def create_order(items: list[NewOrderItem], config: RunnableConfig) -> ToolResult:
        return await client.request(
            "POST",
            "/orders",
            customer_id=customer_id_from(config),
            op_id=op_id_from(config),
            json={"items": [NewOrderItem.model_validate(i).model_dump() for i in items]},
        )

    async def get_tracking(order_id: str, config: RunnableConfig) -> ToolResult:
        customer_id = customer_id_from(config)
        if not re.fullmatch(ORDER_ID_PATTERN, order_id):
            return not_found()
        return await client.request("GET", f"/orders/{order_id}/tracking", customer_id=customer_id)

    return [
        StructuredTool.from_function(
            coroutine=list_recent_orders,
            name="list_recent_orders",
            args_schema=ListRecentOrdersArgs,
            description=(
                "List the customer's most recent orders with items, status and totals in paise.\n"
                "Use when: the customer refers to a recent order without giving its id, such as "
                "'my last order', or asks to see their orders.\n"
                "Do not use when: you already have the order id (use get_order_details); the "
                "customer identifies an order by an item in it (use search_order_items); or they "
                "have a kiosk receipt (use match_kiosk_order)."
            ),
        ),
        StructuredTool.from_function(
            coroutine=get_order_details,
            name="get_order_details",
            args_schema=OrderIdArgs,
            description=(
                "Get one order's items, prices in paise, status and timestamps.\n"
                "Use when: you have an order id from the customer or an earlier tool result and "
                "need what was in the order or what it cost.\n"
                "Do not use when: you do not know the order id (never guess one); or the customer "
                "only asks where the order is or when it will arrive (use get_tracking)."
            ),
        ),
        StructuredTool.from_function(
            coroutine=search_order_items,
            name="search_order_items",
            args_schema=SearchOrderItemsArgs,
            description=(
                "Find every one of the customer's orders that contains an item, within the "
                "lookback window (default 30 days).\n"
                "Use when: the customer identifies an order by what was in it, such as 'the order "
                "with the paneer wrap'. If several orders match, ask which one they mean.\n"
                "Do not use when: you already have the order id; or the customer is asking about "
                "the menu, prices or availability rather than a past order."
            ),
        ),
        StructuredTool.from_function(
            coroutine=match_kiosk_order,
            name="match_kiosk_order",
            args_schema=MatchKioskOrderArgs,
            description=(
                "Find an in-store kiosk order from its receipt number and store name.\n"
                "Use when: the customer ordered at a kiosk and has given both the receipt number "
                "and the store.\n"
                "Do not use when: the order was placed in the app; or either value is missing "
                "(ask for it, never guess it)."
            ),
        ),
        StructuredTool.from_function(
            coroutine=create_order,
            name="create_order",
            args_schema=CreateOrderArgs,
            description=(
                "Place a new order. This writes data and starts preparation.\n"
                "Use when: the customer has explicitly confirmed the exact items and quantities "
                "they want to order now.\n"
                "Do not use when: the customer is browsing, asking about prices or has not "
                "confirmed; or you are handling a problem with an earlier order."
            ),
        ),
        StructuredTool.from_function(
            coroutine=get_tracking,
            name="get_tracking",
            args_schema=OrderIdArgs,
            description=(
                "Get an order's current status, estimated arrival time and delivery time.\n"
                "Use when: the customer asks where their order is, whether it was delivered or "
                "when it will arrive, and you know the order id.\n"
                "Do not use when: you need items or amounts (use get_order_details); or you do "
                "not know the order id (use list_recent_orders first)."
            ),
        ),
    ]
