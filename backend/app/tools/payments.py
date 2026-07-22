import re

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from app.models.services import OP_ID_PATTERN, AmountMinor
from app.tools.client import ServiceClient, ToolResult, not_found
from app.tools.context import customer_id_from, op_id_from


class RefundArgs(BaseModel):
    amount_minor: AmountMinor


class RefundStatusArgs(BaseModel):
    op_id: str = Field(description="Operation id of an existing refund, from an earlier result.")


def build_payment_tools(client: ServiceClient) -> list[BaseTool]:
    async def refund(amount_minor: int, config: RunnableConfig) -> ToolResult:
        return await client.request(
            "POST",
            "/payments/refunds",
            customer_id=customer_id_from(config),
            op_id=op_id_from(config),
            json={"amount_minor": amount_minor},
        )

    async def get_refund_status(op_id: str, config: RunnableConfig) -> ToolResult:
        customer_id = customer_id_from(config)
        if not re.fullmatch(OP_ID_PATTERN, op_id):
            return not_found("Refund")
        return await client.request(
            "GET",
            f"/payments/refunds/{op_id}",
            customer_id=customer_id,
            not_found_label="Refund",
        )

    async def list_refunds(config: RunnableConfig) -> ToolResult:
        return await client.request(
            "GET", "/payments/refunds", customer_id=customer_id_from(config)
        )

    return [
        StructuredTool.from_function(
            coroutine=list_refunds,
            name="list_refunds",
            description=(
                "List the customer's past refunds with amounts in paise and dates.\n"
                "Use when: checking how often this customer has been refunded.\n"
                "Do not use when: you want one refund's status (use get_refund_status); or you "
                "want to refund money."
            ),
        ),
        StructuredTool.from_function(
            coroutine=refund,
            name="refund",
            args_schema=RefundArgs,
            description=(
                "Send money back to the customer. The amount is in integer paise.\n"
                "Use when: a refund for this customer has already been approved and the exact "
                "amount comes from a tool result or stored case state.\n"
                "Do not use when: the customer has only asked for a refund; the amount is a guess "
                "or an estimate; or you want to check an existing refund (use get_refund_status)."
            ),
        ),
        StructuredTool.from_function(
            coroutine=get_refund_status,
            name="get_refund_status",
            args_schema=RefundStatusArgs,
            description=(
                "Look up the amount and status of a refund that was already started.\n"
                "Use when: the customer asks about an existing refund and its operation id is in "
                "a tool result or stored state.\n"
                "Do not use when: you have no operation id (never invent one); or you want to "
                "start a refund."
            ),
        ),
    ]
