"""Supervisor graph: route one customer message and produce one reply.

start -> a question pending? -> read reply -> answer: complaint
                                            | thanks, cancel, human
                                            | topic switch: classify
      -> classify -> complaint | handoff | unavailable | small talk
every branch -> output guard

The complaint graph runs on its own thread, one per investigation.
"""

import asyncio
import contextvars
import logging
import re
import uuid

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import var_child_runnable_config
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from app.agents import replies
from app.agents.complaint import build_complaint_graph
from app.agents.handoff import handoff_node
from app.agents.intent import classify
from app.agents.pending import bare_reply, read_reply
from app.agents.receipts import examine
from app.graph.state import ChatState
from app.guards.output import FALLBACK_REPLY, ungrounded_claims
from app.llm import ModelUnavailable
from app.tools.permissions import ORDER_RESOLVER, SUPERVISOR, tools_for

logger = logging.getLogger("app.graph")

CONFIDENCE_THRESHOLD = 0.6
UNAVAILABLE_INTENTS = ("order_status", "menu_order", "general_question")

# An unmistakable request for a person. Used before the model, while a complaint question is
# pending, and when the model cannot be reached.
_HUMAN_REQUEST = re.compile(
    r"^\W*(?:human|agent|support)(?:\s+please)?\W*$"
    r"|\b(?:talk|speak|chat|connect|transfer)\b.{0,30}?"
    r"\b(?:human|real person|someone|support|customer care|an agent|support agent)\b",
    re.IGNORECASE,
)


def wants_human(text: str) -> bool:
    return _HUMAN_REQUEST.search(text) is not None


async def _on_own_thread(graph: CompiledStateGraph, graph_input: object, config: dict) -> None:
    """Run a graph from inside a node without it becoming a subgraph of the caller."""
    context = contextvars.copy_context()
    context.run(var_child_runnable_config.set, None)
    await asyncio.create_task(graph.ainvoke(graph_input, config=config), context=context)


def build_graph(
    router_model: BaseChatModel | None,
    agent_model: BaseChatModel | None,
    tools: dict[str, BaseTool],
    checkpointer: BaseCheckpointSaver,
    vision_model: BaseChatModel | None = None,
    upload_dir: str = "",
) -> CompiledStateGraph:
    """The models are None when no provider is configured."""
    complaints = build_complaint_graph(
        router_model, agent_model, tools, checkpointer, vision_model, upload_dir
    )
    lookup_tools = tools_for(ORDER_RESOLVER, tools)

    async def read_pending_node(state: ChatState) -> ChatState:
        text = state["text"]
        if wants_human(text):
            return {"pending_kind": "talk_to_human"}
        if state.get("attachment_ids"):
            # A photo is an answer whatever the words say.
            said = bare_reply(text)
            confirmation = said if said in ("yes", "no") else "none"
            return {"pending_kind": "answer", "confirmation": confirmation}
        if router_model is None:
            raise ModelUnavailable("no model is configured")
        reply = await read_reply(router_model, state["pending_question"], text)
        logger.info("pending reply", extra={"intent": reply.kind})
        return {"pending_kind": reply.kind, "confirmation": reply.confirmation}

    async def classify_node(state: ChatState) -> ChatState:
        text = state["text"]
        try:
            if router_model is None:
                raise ModelUnavailable("no model is configured")
            decision = await classify(router_model, text, state.get("intent"))
        except ModelUnavailable:
            if wants_human(text):
                return {"intent": "talk_to_human"}
            raise
        intent = decision.intent if decision.confidence >= CONFIDENCE_THRESHOLD else "unclear"
        logger.info("classified", extra={"intent": intent})
        return {"intent": intent}

    async def complaint_node(state: ChatState, config: RunnableConfig) -> ChatState:
        configurable = config["configurable"]
        investigation_id = state.get("investigation_id")
        resuming = investigation_id is not None
        if not resuming:
            # Derived from the message, so a retry continues the same investigation.
            seed = uuid.uuid5(uuid.UUID(configurable["thread_id"]), configurable["turn_id"])
            investigation_id = f"INV-{seed.hex[:20]}"
        own = {
            "configurable": {
                "thread_id": investigation_id,
                "customer_id": configurable["customer_id"],
            }
        }

        snapshot = await complaints.aget_state(own)
        text = state["text"] or "(photo attached)"
        attachments = state.get("attachment_ids", [])
        if resuming and snapshot.interrupts:
            answer = {
                "text": text,
                "confirmation": state.get("confirmation"),
                "attachment_ids": attachments,
            }
            await _on_own_thread(complaints, Command(resume=answer), own)
        elif not snapshot.values:
            start = {"texts": [text], "attachment_ids": attachments}
            await _on_own_thread(complaints, start, own)
        elif snapshot.next and not snapshot.interrupts:
            await _on_own_thread(complaints, None, own)  # an earlier attempt failed part way

        snapshot = await complaints.aget_state(own)
        result = snapshot.values
        waiting = bool(snapshot.interrupts)
        logger.info("complaint step", extra={"intent": result["status"]})
        readings = result.get("readings", {})
        # A new case carries its photos in the job; an existing one has them added.
        linked = result.get("case_id") if not result.get("job") else None
        return {
            "photo_records": {"case_id": result.get("case_id"), "readings": readings},
            "add_photos_to": linked if readings else None,
            "reply": result["reply"],
            "reply_status": result["status"],
            "complaint_status": result["status"],
            "case_id": result.get("case_id"),
            "investigation_id": investigation_id if waiting else None,
            "pending_question": result["question"] if waiting else None,
            "asked": result["question"] if waiting else None,
            "job": result.get("job"),
            "facts": [*state.get("facts", []), *result.get("facts", [])],
        }

    async def add_photo_node(state: ChatState, config: RunnableConfig) -> ChatState:
        asked_for = state.get("evidence_for")
        case_id = asked_for or state["case_id"]
        seen = await examine(
            vision_model, upload_dir, state["attachment_ids"], lookup_tools, config
        )
        reply = seen.note + replies.PHOTO_ADDED.format(case_id=case_id)
        update: ChatState = {}
        if asked_for:
            reply += replies.EVIDENCE_SENT
            update = {"reply_status": "awaiting_review", "complaint_status": "awaiting_review"}
        return {
            **update,
            "reply": reply,
            "add_photos_to": case_id,
            "photo_records": {"case_id": case_id, "readings": seen.readings},
            "facts": [*state.get("facts", []), *seen.facts, {"case_id": case_id}],
        }

    async def remind_node(state: ChatState) -> ChatState:
        polite = state.get("pending_kind") == "thanks"
        prefix = replies.YOU_ARE_WELCOME if polite else replies.STILL_NEEDED
        return {
            "reply": prefix + state["pending_question"],
            "asked": state["pending_question"],
        }

    async def cancel_node(state: ChatState) -> ChatState:
        return {
            "reply": replies.CANCELLED,
            "pending_question": None,
            "investigation_id": None,
            "complaint_status": None,
        }

    async def unavailable_node(state: ChatState) -> ChatState:
        notice = {"code": "feature_unavailable", "message": replies.FEATURE_UNAVAILABLE}
        return {"reply": notice["message"], "notice": notice}

    async def smalltalk_node(state: ChatState) -> ChatState:
        return {"reply": replies.CLARIFY if state["intent"] == "unclear" else replies.GREETING}

    async def guard_node(state: ChatState) -> ChatState:
        update: ChatState = {}
        if problems := ungrounded_claims(state["reply"], state.get("facts", [])):
            logger.error("ungrounded reply blocked", extra={"ungrounded": problems})
            update = {"reply": FALLBACK_REPLY, "notice": None, "asked": None}
        if state.get("reply_status") is None:
            update["reply_status"] = state.get("complaint_status") or "answered"
        return update

    def route_start(state: ChatState) -> str:
        if state.get("pending_question"):
            return "read_pending"
        if not state.get("attachment_ids") or wants_human(state["text"]):
            return "classify"
        if state.get("evidence_for"):
            return "add_photo"
        # A photo without words belongs to the case in progress; otherwise it starts a complaint.
        return "add_photo" if state.get("case_id") and not state["text"] else "complaint"

    def route_pending(state: ChatState) -> str:
        return {
            "answer": "complaint",
            "thanks": "remind",
            "cancel": "cancel",
            "talk_to_human": "handoff",
            "topic_switch": "classify",
        }[state["pending_kind"]]

    def route_intent(state: ChatState) -> str:
        intent = state["intent"]
        if intent == "complaint":
            return "complaint"
        if intent == "talk_to_human":
            return "handoff"
        if intent in UNAVAILABLE_INTENTS:
            return "unavailable"
        return "remind" if state.get("pending_question") else "smalltalk"

    handoff_tool = tools_for(SUPERVISOR, tools)["create_support_handoff"]
    branches = ["complaint", "handoff", "unavailable", "smalltalk", "remind"]

    builder = StateGraph(ChatState)
    builder.add_node("read_pending", read_pending_node)
    builder.add_node("classify", classify_node)
    builder.add_node("complaint", complaint_node)
    builder.add_node("handoff", handoff_node(handoff_tool))
    builder.add_node("unavailable", unavailable_node)
    builder.add_node("smalltalk", smalltalk_node)
    builder.add_node("remind", remind_node)
    builder.add_node("cancel", cancel_node)
    builder.add_node("add_photo", add_photo_node)
    builder.add_node("guard", guard_node)
    builder.add_conditional_edges(
        START, route_start, ["read_pending", "classify", "complaint", "add_photo"]
    )
    builder.add_conditional_edges(
        "read_pending", route_pending, ["complaint", "remind", "cancel", "handoff", "classify"]
    )
    builder.add_conditional_edges("classify", route_intent, branches)
    for branch in [*branches, "cancel", "add_photo"]:
        builder.add_edge(branch, "guard")
    builder.add_edge("guard", END)
    return builder.compile(checkpointer=checkpointer)


def turn_input(text: str, attachment_ids: list[str] | None = None) -> ChatState:
    """Graph input for a new message: clears the previous turn's results."""
    return {
        "text": text,
        "attachment_ids": attachment_ids or [],
        "evidence_for": None,
        "job": None,
        "add_photos_to": None,
        "photo_records": None,
        "reply": "",
        "reply_status": None,
        "notice": None,
        "asked": None,
        "pending_kind": None,
        "confirmation": None,
    }
