"""Hand the conversation to a person who asked for one."""

import logging
from collections.abc import Awaitable, Callable

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from app.agents import replies
from app.graph.state import ChatState

logger = logging.getLogger("app.agents.handoff")


def handoff_node(tool: BaseTool) -> Callable[..., Awaitable[ChatState]]:
    async def handoff(state: ChatState, config: RunnableConfig) -> ChatState:
        # A person takes over, so any open question is dropped.
        update: ChatState = {"pending_question": None, "investigation_id": None}
        if state.get("complaint_status"):
            update["complaint_status"] = "handed_off"
        if handoff_id := state.get("handoff_id"):
            return {
                **update,
                "reply": replies.HANDOFF_EXISTS.format(handoff_id=handoff_id),
                "reply_status": "handed_off",
            }

        # Built by code, without the customer's words, so it cannot carry PII.
        summary = (
            "Customer asked for a support agent in chat. "
            f"Conversation {config['configurable']['thread_id']}."
        )
        if case_id := state.get("case_id"):
            summary += f" Case {case_id}."
        result = await tool.ainvoke({"summary": summary}, config=config)

        if error := result.get("error"):
            logger.warning("handoff failed", extra={"tool": tool.name, "error_code": error["code"]})
            return {"reply": replies.HANDOFF_UNCONFIRMED}

        handoff_id = result["handoff_id"]
        return {
            **update,
            "reply": replies.HANDOFF_DONE.format(handoff_id=handoff_id),
            "handoff_id": handoff_id,
            "reply_status": "handed_off",
            "facts": [*state.get("facts", []), result],
        }

    return handoff
