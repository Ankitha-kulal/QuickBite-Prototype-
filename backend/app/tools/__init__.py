"""LangChain tools over the backend services."""

from langchain_core.tools import BaseTool

from app.tools.client import ServiceClient
from app.tools.orders import build_order_tools
from app.tools.payments import build_payment_tools
from app.tools.support import build_support_tools


def build_tools(client: ServiceClient) -> dict[str, BaseTool]:
    """Every tool by name. Which agent may use which is decided by the permission registry."""
    tools = [
        *build_order_tools(client),
        *build_payment_tools(client),
        *build_support_tools(client),
    ]
    return {tool.name: tool for tool in tools}
