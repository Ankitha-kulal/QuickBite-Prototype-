from typing import Literal

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from app.models.services import ORDER_ID_PATTERN, CaseIssue, Summary
from app.tools.client import ServiceClient, ToolResult
from app.tools.context import customer_id_from, investigation_id_from, op_id_from


class SupportHandoffArgs(BaseModel):
    summary: Summary


class RegisterCaseArgs(BaseModel):
    order_id: str
    items: list[CaseIssue]
    priority: Literal["normal", "high"] = "normal"
    receipt_no: str | None = None
    store: str | None = None


class OrderCasesArgs(BaseModel):
    order_id: str = Field(pattern=ORDER_ID_PATTERN)


class AssessmentArgs(BaseModel):
    case_id: str = Field(pattern=r"^CS-[0-9]+$")
    status: Literal["pending_review", "auto_approved", "resolved", "rejected"]
    priority: Literal["normal", "high"]
    amount_minor: int = Field(strict=True, ge=0)


def build_support_tools(client: ServiceClient) -> list[BaseTool]:
    async def list_order_cases(order_id: str, config: RunnableConfig) -> ToolResult:
        return await client.request(
            "GET",
            "/support/cases",
            customer_id=customer_id_from(config),
            params={"order_id": order_id},
        )

    async def record_assessment(
        case_id: str, status: str, priority: str, amount_minor: int, config: RunnableConfig
    ) -> ToolResult:
        return await client.request(
            "POST",
            f"/support/cases/{case_id}/assessment",
            customer_id=customer_id_from(config),
            op_id=op_id_from(config),
            json={"status": status, "priority": priority, "amount_minor": amount_minor},
            not_found_label="Case",
        )

    async def register_case(
        order_id: str,
        items: list[CaseIssue],
        config: RunnableConfig,
        priority: str = "normal",
        receipt_no: str | None = None,
        store: str | None = None,
    ) -> ToolResult:
        return await client.request(
            "POST",
            "/support/cases",
            customer_id=customer_id_from(config),
            op_id=op_id_from(config),
            json={
                "investigation_id": investigation_id_from(config),
                "order_id": order_id,
                "items": [CaseIssue.model_validate(i).model_dump() for i in items],
                "priority": priority,
                "receipt_no": receipt_no,
                "store": store,
            },
        )

    async def create_support_handoff(summary: str, config: RunnableConfig) -> ToolResult:
        return await client.request(
            "POST",
            "/support/handoffs",
            customer_id=customer_id_from(config),
            json={"summary": summary},
        )

    return [
        StructuredTool.from_function(
            coroutine=list_order_cases,
            name="list_order_cases",
            args_schema=OrderCasesArgs,
            description=(
                "List the customer's complaint cases on one order, with status and item names.\n"
                "Use when: checking whether an item was already complained about or refunded.\n"
                "Do not use when: you do not have a verified order id; or you want to open a case."
            ),
        ),
        StructuredTool.from_function(
            coroutine=record_assessment,
            name="record_assessment",
            args_schema=AssessmentArgs,
            description=(
                "Store on a case its status and amount. This writes data.\n"
                "Use when: the rules have run for the case, or its refund or rejection is final.\n"
                "Do not use when: you want to refund money (this does not); or the amount did "
                "not come from the rule engine."
            ),
        ),
        StructuredTool.from_function(
            coroutine=register_case,
            name="register_case",
            args_schema=RegisterCaseArgs,
            description=(
                "Open a complaint case for items of one order. This writes data.\n"
                "Use when: the order is verified from tool results and the customer's "
                "confirmation (or proven by a kiosk receipt) and the problem items are known.\n"
                "Do not use when: the order is unconfirmed or guessed; no item problem has been "
                "described; or the customer only asks a question. It does not approve a refund."
            ),
        ),
        StructuredTool.from_function(
            coroutine=create_support_handoff,
            name="create_support_handoff",
            args_schema=SupportHandoffArgs,
            description=(
                "Hand the conversation to a human support agent with a short summary of the "
                "problem.\n"
                "Use when: the customer asks for a person, there is a food safety concern, or the "
                "problem cannot be resolved with the other tools.\n"
                "Do not use when: another tool can answer the question; or a handoff for the same "
                "problem already exists in this conversation. Never include phone numbers, email "
                "addresses, postal addresses or card details in the summary."
            ),
        ),
    ]
