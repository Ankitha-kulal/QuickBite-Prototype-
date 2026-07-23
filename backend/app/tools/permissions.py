"""Which agent may use which tool (hard rule 4).

`create_order` is bound to no agent: this version handles complaints only. `refund` belongs to the
resolution code alone, which no model drives.
"""

from collections.abc import Mapping

from langchain_core.tools import BaseTool

SUPERVISOR = "supervisor"
# The model that finds which order a complaint is about. Read-only.
ORDER_RESOLVER = "order_resolver"
# Deterministic code that records the complaint. No model chooses these.
CASE_INTAKE = "case_intake"
# Background checks in the worker. Code chooses these; it cannot refund.
INVESTIGATOR = "investigator"

# Code in the worker that carries out an approved decision. The only holder of `refund`.
RESOLUTION = "resolution"

PERMISSIONS: Mapping[str, frozenset[str]] = {
    SUPERVISOR: frozenset({"create_support_handoff"}),
    ORDER_RESOLVER: frozenset(
        {"list_recent_orders", "get_order_details", "search_order_items", "match_kiosk_order"}
    ),
    CASE_INTAKE: frozenset({"register_case", "create_support_handoff"}),
    INVESTIGATOR: frozenset(
        {
            "get_order_details",
            "match_kiosk_order",
            "list_order_cases",
            "list_refunds",
            "record_assessment",
            "create_support_handoff",
        }
    ),
    RESOLUTION: frozenset(
        {"refund", "get_refund_status", "record_assessment", "create_support_handoff"}
    ),
}


def tools_for(agent: str, tools: Mapping[str, BaseTool]) -> dict[str, BaseTool]:
    """The tools `agent` is allowed to use. An unknown agent is a bug and raises KeyError."""
    return {name: tools[name] for name in sorted(PERMISSIONS[agent])}
