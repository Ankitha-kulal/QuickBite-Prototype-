"""Complaint intake graph. One thread per investigation.

    read photos -> understand -> (no items: ask) -> resolve -> (order not settled: ask) -> register
    ask pauses with interrupt(); the next answer resumes at read photos.
    After MAX_QUESTIONS the conversation goes to a person instead.

An order counts as verified only if a tool returned it as the customer's and the customer
confirmed it: by saying yes, by typing its id, or by giving its kiosk receipt. Model text never
verifies anything. Every reply is written by code.
"""

import logging
import re
from typing import Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from app.agents import replies
from app.agents.extraction import extract
from app.agents.pending import bare_reply
from app.agents.receipts import FAILED, examine
from app.agents.resolver import look_up, select_order
from app.llm import ModelUnavailable
from app.rules.items import same_item
from app.tools.permissions import CASE_INTAKE, ORDER_RESOLVER, tools_for

logger = logging.getLogger("app.agents.complaint")

MAX_QUESTIONS = 3


class ComplaintState(TypedDict, total=False):
    """References and redacted text only."""

    texts: list[str]  # what the customer said about this complaint
    items: list[dict[str, Any]]
    unwell: bool
    orders: dict[str, dict[str, Any]]  # from tool results
    rejected: list[str]
    candidate: str | None  # order awaiting the customer's yes or no
    order_id: str | None  # settled
    receipt: dict[str, str] | None  # proof for a receipt_only order
    questions: int
    question: str | None
    # Result.
    reply: str
    status: str
    case_id: str | None
    facts: list[dict[str, Any]]
    attachment_ids: list[str]
    job: dict[str, Any] | None  # the investigation to queue
    readings: dict[str, dict[str, Any] | None]  # per photo, from the vision model
    note: str  # what this turn's photos showed, said before the reply
    photo_facts: list[dict[str, Any]]
    photo_order: str | None  # own order a receipt matched, still to be confirmed
    photo_blocked: str | None  # question to ask because this turn's receipt was unusable
    receipt_failed: bool


def _has_claimed_item(order: dict[str, Any], items: list[dict[str, Any]]) -> bool:
    return any(
        claim["item_name"].lower() == "order" or same_item(claim["item_name"], line["name"])
        for claim in items
        for line in order["items"]
    )


def _named_on_order(items: list[dict[str, Any]], order: dict[str, Any]) -> list[dict[str, Any]]:
    """Use the order's spelling of an item, so later complaints about it are recognised."""
    named = []
    for claim in items:
        matches = [
            line["name"] for line in order["items"] if same_item(claim["item_name"], line["name"])
        ]
        named.append({**claim, "item_name": matches[0]} if len(matches) == 1 else claim)
    return named


def _ask(state: ComplaintState, question: str, **update: Any) -> ComplaintState:
    facts = list(state.get("photo_facts", []))
    if candidate := update.get("candidate"):
        order = update["orders"][candidate]
        facts.append({"order_id": order["order_id"], "placed_at": order["placed_at"]})
    return {
        **update,
        "question": question,
        "reply": state.get("note", "") + question,
        "status": "awaiting_customer",
        "facts": facts,
    }


def build_complaint_graph(
    router_model: BaseChatModel | None,
    agent_model: BaseChatModel | None,
    tools: dict[str, BaseTool],
    checkpointer: BaseCheckpointSaver,
    vision_model: BaseChatModel | None,
    upload_dir: str,
) -> CompiledStateGraph:
    read_tools = tools_for(ORDER_RESOLVER, tools)
    intake = tools_for(CASE_INTAKE, tools)

    async def read_photos(state: ComplaintState, config: RunnableConfig) -> ComplaintState:
        readings = state.get("readings", {})
        new = [a for a in state.get("attachment_ids", []) if a not in readings]
        seen = await examine(vision_model, upload_dir, new, read_tools, config)
        update: ComplaintState = {
            "readings": {**readings, **seen.readings},
            "note": seen.note,
            "photo_facts": [*state.get("photo_facts", []), *seen.facts],
            "photo_blocked": seen.question if seen.outcome in FAILED else None,
            "receipt_failed": state.get("receipt_failed", False) or seen.outcome in FAILED,
        }
        if state.get("order_id"):
            return update
        if seen.outcome == "own_order":
            order = seen.order
            update["orders"] = {**state.get("orders", {}), order["order_id"]: order}
            update |= {"photo_order": order["order_id"], "receipt_failed": False}
        elif seen.outcome == "receipt_only":
            update |= {"order_id": seen.proof["order_id"], "receipt": seen.proof}
        return update

    async def understand(state: ComplaintState) -> ComplaintState:
        # A bare yes or no adds nothing to extract.
        if state.get("items") and bare_reply(state["texts"][-1]):
            return {"question": None}
        if router_model is None:
            raise ModelUnavailable("no model is configured")
        found = await extract(router_model, state["texts"])
        items = [
            {**item.model_dump(), "claimed_qty": min(max(item.claimed_qty, 1), 20)}
            for item in found.items[:20]
            if item.item_name.strip()
        ]
        for item in items:
            item["item_name"] = item["item_name"].strip()[:120]
            item["customer_note"] = (item["customer_note"] or "")[:500] or None
        return {
            "items": items or state.get("items", []),
            "unwell": state.get("unwell", False) or found.mentions_illness,
            "question": None,
        }

    async def resolve(state: ComplaintState, config: RunnableConfig) -> ComplaintState:
        if state.get("order_id"):
            return {}
        matched = state.get("photo_order")
        if matched and matched not in state.get("rejected", []):
            question = replies.CONFIRM_ORDER.format(
                order=replies.describe_order(state["orders"][matched])
            )
            return _ask(state, question, orders=state["orders"], candidate=matched)
        if agent_model is None:
            raise ModelUnavailable("no model is configured")
        texts, items = state["texts"], state["items"]
        found = await look_up(agent_model, read_tools, texts, config)
        orders = {**state.get("orders", {}), **found.orders}
        rejected = state.get("rejected", [])

        if found.receipt_only:
            proof = found.receipt_only
            return {"order_id": proof["order_id"], "receipt": proof, "orders": orders}
        if found.receipt_order_id:
            return {"order_id": found.receipt_order_id, "orders": orders}
        said = " ".join(texts).upper()
        typed = [i for i in orders if re.search(rf"(?<![\w-]){re.escape(i)}(?![\w-])", said)]
        if len(typed) == 1:
            return {"order_id": typed[0], "orders": orders}
        if found.rate_limited:
            return {"orders": orders, "questions": MAX_QUESTIONS, "question": replies.ASK_ORDER}

        candidates = [
            order
            for order_id, order in orders.items()
            if order_id not in rejected and _has_claimed_item(order, items)
        ]
        # An unusable receipt is never followed by a proposal as if it had supported one.
        if blocked := state.get("photo_blocked"):
            return _ask(state, blocked, orders=orders, candidate=None)
        if not candidates:
            return _ask(state, replies.ASK_ORDER, orders=orders, candidate=None)
        chosen = candidates[0]["order_id"]
        if len(candidates) > 1:
            chosen = await select_order(router_model, texts, candidates)
        question = replies.CONFIRM_ORDER.format(order=replies.describe_order(orders[chosen]))
        if state.get("receipt_failed"):
            question = replies.EARLIER_RECEIPT_FAILED + question
        return _ask(state, question, orders=orders, candidate=chosen)

    async def ask_issue(state: ComplaintState) -> ComplaintState:
        return _ask(state, state.get("photo_blocked") or replies.ASK_ISSUE)

    async def ask(state: ComplaintState) -> ComplaintState:
        # Runs again from the top on resume, so nothing may happen before interrupt().
        answer = interrupt({"question": state["question"]})
        update: ComplaintState = {
            "texts": [*state["texts"], answer["text"]],
            "attachment_ids": [
                *state.get("attachment_ids", []),
                *answer.get("attachment_ids", []),
            ],
            "questions": state.get("questions", 0) + 1,
        }
        if candidate := state.get("candidate"):
            if answer["confirmation"] == "yes":
                update["order_id"] = candidate
            elif answer["confirmation"] == "no":
                update["rejected"] = [*state.get("rejected", []), candidate]
            update["candidate"] = None
        return update

    async def register(state: ComplaintState, config: RunnableConfig) -> ComplaintState:
        investigation_id = config["configurable"]["thread_id"]
        order_id, receipt = state["order_id"], state.get("receipt")
        note, photo_facts = state.get("note", ""), state.get("photo_facts", [])
        items = state["items"]
        if not receipt:
            items = _named_on_order(items, state["orders"][order_id])
        args: dict[str, Any] = {
            "order_id": order_id,
            "items": items,
            "priority": "high" if state.get("unwell") else "normal",
        }
        if receipt:
            args |= {"receipt_no": receipt["receipt_no"], "store": receipt["store"]}
        keys = {"investigation_id": investigation_id, "op_id": f"case:{investigation_id}"}
        call_config = {"configurable": {**config["configurable"], **keys}}
        case = await intake["register_case"].ainvoke(args, config=call_config)
        if error := case.get("error"):
            logger.warning(
                "case not registered",
                extra={"tool": "register_case", "error_code": error["code"]},
            )
            reply = note + replies.CASE_UNCONFIRMED
            return {"reply": reply, "status": "answered", "facts": photo_facts}

        template = replies.CASE_LINKED if case["duplicate"] else replies.CASE_REGISTERED
        reply = note + template.format(case_id=case["case_id"])
        facts = [{"case_id": case["case_id"]}, *photo_facts]
        unwell = replies.UNWELL if state.get("unwell") else ""
        result: ComplaintState = {"case_id": case["case_id"], "facts": facts}

        if not case["duplicate"]:
            # The api queues this in the same transaction that stores the reply.
            job = {
                "investigation_id": investigation_id,
                "case_id": case["case_id"],
                "order_id": order_id,
                "ownership": case["ownership"],
                "proof": (
                    {"receipt_no": receipt["receipt_no"], "store": receipt["store"]}
                    if receipt
                    else None
                ),
                "items": items,
                "unwell": state.get("unwell", False),
                "attachment_ids": state.get("attachment_ids", []),
            }
            reply += replies.CHECKING + unwell
            return {**result, "reply": reply, "status": "investigating", "job": job}

        # Already being dealt with: a person adds this to it.
        summary = (
            f"Another complaint was added to case {case['case_id']}. Priority {args['priority']}."
        )
        handoff = await intake["create_support_handoff"].ainvoke(
            {"summary": summary}, config=call_config
        )
        if handoff.get("error"):
            status, reply = "answered", reply + replies.CASE_HANDOFF_FAILED
        else:
            status = "handed_off"
            reply += replies.CASE_HANDED_OFF.format(handoff_id=handoff["handoff_id"])
            facts.append(handoff)
        return {**result, "reply": reply + unwell, "status": status}

    async def give_up(state: ComplaintState, config: RunnableConfig) -> ComplaintState:
        summary = (
            "A complaint could not be matched to an order in chat. "
            f"Investigation {config['configurable']['thread_id']}."
        )
        if state.get("unwell"):
            summary += " The customer reports feeling unwell: treat as high priority."
        handoff = await intake["create_support_handoff"].ainvoke(
            {"summary": summary}, config=config
        )
        if handoff.get("error"):
            status, tail, facts = "answered", replies.HANDOFF_UNCONFIRMED, []
        else:
            status, facts = "handed_off", [handoff]
            tail = replies.HANDOFF_DONE.format(handoff_id=handoff["handoff_id"])
        reply = replies.GIVE_UP + tail + (replies.UNWELL if state.get("unwell") else "")
        reply = state.get("note", "") + reply
        facts = [*facts, *state.get("photo_facts", [])]
        return {"reply": reply, "status": status, "question": None, "facts": facts}

    def question_or_give_up(state: ComplaintState) -> str:
        return "give_up" if state.get("questions", 0) >= MAX_QUESTIONS else "ask"

    def after_understand(state: ComplaintState) -> str:
        if state.get("items"):
            return "resolve"
        return "give_up" if state.get("questions", 0) >= MAX_QUESTIONS else "ask_issue"

    def after_resolve(state: ComplaintState) -> str:
        return "register" if state.get("order_id") else question_or_give_up(state)

    builder = StateGraph(ComplaintState)
    builder.add_node("read_photos", read_photos)
    builder.add_node("understand", understand)
    builder.add_node("resolve", resolve)
    builder.add_node("ask_issue", ask_issue)
    builder.add_node("ask", ask)
    builder.add_node("register", register)
    builder.add_node("give_up", give_up)
    builder.add_edge(START, "read_photos")
    builder.add_edge("read_photos", "understand")
    builder.add_conditional_edges(
        "understand", after_understand, ["resolve", "ask_issue", "give_up"]
    )
    builder.add_conditional_edges("resolve", after_resolve, ["register", "ask", "give_up"])
    builder.add_edge("ask_issue", "ask")
    builder.add_edge("ask", "read_photos")
    builder.add_edge("register", END)
    builder.add_edge("give_up", END)
    return builder.compile(checkpointer=checkpointer)
