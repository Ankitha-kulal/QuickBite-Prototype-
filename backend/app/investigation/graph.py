"""The investigation graph: evidence -> policy -> rules -> routing. One thread per investigation.

It decides and records. It moves no money: review and refunds are in app.resolution.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import ValidationError

from app.config import IST
from app.investigation.vision import MAX_IMAGES, PhotoReading, cross_check, read_photo
from app.llm import ModelUnavailable
from app.rag.retrieval import PolicyRetriever
from app.rules.catalog import FREQUENT_REFUNDS, FREQUENT_REFUNDS_DAYS, RULES
from app.rules.engine import OrderFacts, evaluate, route
from app.tools.permissions import INVESTIGATOR, tools_for
from app.tracing import span

logger = logging.getLogger("app.investigation")


class ServiceError(Exception):
    """A service call failed. The job is retried."""


class InvestigationState(TypedDict, total=False):
    # Input.
    case_id: str
    order_id: str
    ownership: str
    proof: dict[str, str] | None
    items: list[dict[str, Any]]
    unwell: bool
    photos: list[dict[str, Any]]  # {"path", "reading": from intake, or None}
    # Gathered and decided.
    order: dict[str, Any]
    refunded: list[str]
    duplicated: list[str]
    signals: list[str]
    observations: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    rules: dict[str, str]  # issue type -> clause id
    eligibility: list[dict[str, Any]]
    decision: str
    priority: str
    amount_minor: int
    reasons: list[str]


@dataclass
class Dependencies:
    tools: dict[str, BaseTool]
    retriever: PolicyRetriever | None
    vision_model: BaseChatModel | None


def _checked(result: dict[str, Any]) -> dict[str, Any]:
    if error := result.get("error"):
        raise ServiceError(error["code"])
    return result


def order_facts(order: dict[str, Any]) -> OrderFacts:
    lines: dict[str, tuple[int, int]] = {}
    for item in order["items"]:
        quantity, _ = lines.get(item["name"], (0, 0))
        lines[item["name"]] = (quantity + item["quantity"], item["unit_price_minor"])
    received = order.get("delivered_at")
    if order["channel"] == "kiosk":
        received = order["placed_at"]
    return OrderFacts(
        channel=order["channel"],
        status=order["status"],
        received_at=datetime.fromisoformat(received) if received else None,
        lines=lines,
        total_minor=order["total_minor"],
    )


def build_investigation_graph(
    deps: Dependencies, checkpointer: BaseCheckpointSaver
) -> CompiledStateGraph:
    tools = tools_for(INVESTIGATOR, deps.tools)

    async def fetch_order(state: InvestigationState, config: RunnableConfig) -> dict[str, Any]:
        if proof := state.get("proof"):
            return _checked(await tools["match_kiosk_order"].ainvoke(proof, config=config))
        args = {"order_id": state["order_id"]}
        return _checked(await tools["get_order_details"].ainvoke(args, config=config))

    async def look_at_photos(
        state: InvestigationState, order: dict[str, Any]
    ) -> tuple[list[str], list[dict[str, Any]]]:
        photos = state.get("photos", [])
        if not photos:
            return [], []
        missing = [i["item_name"] for i in state["items"] if i["issue_type"] == "missing"]
        signals = [] if len(photos) <= MAX_IMAGES else ["photo_not_assessed"]
        observations = []
        for photo in photos[:MAX_IMAGES]:
            path = photo["path"]
            try:
                if photo["reading"]:
                    reading = PhotoReading.model_validate(photo["reading"])
                elif deps.vision_model is None:
                    signals.append("photo_not_assessed")
                    continue
                else:
                    content = await asyncio.to_thread(Path(path).read_bytes)
                    with span("vision_read", inputs={"attachment_id": Path(path).name}) as run:
                        reading = await read_photo(deps.vision_model, content)
                        run.end(outputs=reading.model_dump())
            except (ModelUnavailable, OSError, ValidationError) as error:
                logger.warning("photo not assessed", extra={"error_type": type(error).__name__})
                signals.append("photo_not_assessed")
                continue
            signals += cross_check(reading, order, missing)
            observations.append({"attachment_id": Path(path).name, **reading.model_dump()})
        return signals, observations

    async def gather_evidence(
        state: InvestigationState, config: RunnableConfig
    ) -> InvestigationState:
        order = await fetch_order(state, config)
        cases_call = tools["list_order_cases"].ainvoke(
            {"order_id": order["order_id"]}, config=config
        )
        refunds_call = tools["list_refunds"].ainvoke({}, config=config)
        cases, refunds, photos = await asyncio.gather(
            cases_call, refunds_call, look_at_photos(state, order)
        )
        others = [c for c in _checked(cases)["cases"] if c["case_id"] != state["case_id"]]
        since = datetime.now(IST) - timedelta(days=FREQUENT_REFUNDS_DAYS)
        recent = [
            r
            for r in _checked(refunds)["refunds"]
            if datetime.fromisoformat(r["created_at"]) >= since
        ]
        signals, observations = photos
        if len(recent) >= FREQUENT_REFUNDS:
            signals = [*signals, "frequent_refunds"]
        return {
            "order": order,
            "refunded": [n for c in others if c["status"] == "resolved" for n in c["item_names"]],
            "duplicated": [
                n
                for c in others
                if c["status"] not in ("resolved", "rejected", "closed")
                for n in c["item_names"]
            ],
            "signals": sorted(set(signals)),
            "observations": observations,
        }

    async def retrieve_policy(state: InvestigationState) -> InvestigationState:
        order = state["order"]
        citations: dict[str, dict[str, Any]] = {}
        rules: dict[str, str] = {}
        signals = list(state["signals"])
        for issue_type in sorted({item["issue_type"] for item in state["items"]}):
            found = []
            if deps.retriever is not None:
                try:
                    found = await deps.retriever.find(
                        issue_type,
                        order["channel"],
                        datetime.fromisoformat(order["placed_at"]),
                    )
                except Exception as error:  # any search failure means: a person decides
                    logger.warning(
                        "policy search failed", extra={"error_type": type(error).__name__}
                    )
                    signals.append("policy_search_failed")
            # The numbers come from the rule catalog, never from the retrieved text.
            for clause in found:
                rule = RULES.get(clause["clause_id"])
                if rule and rule.issue_type == issue_type:
                    rules[issue_type] = rule.clause_id
                    citations[rule.clause_id] = clause
                    break
        return {
            "rules": rules,
            "citations": list(citations.values()),
            "signals": sorted(set(signals)),
        }

    async def validate_and_route(state: InvestigationState) -> InvestigationState:
        facts = order_facts(state["order"])
        rules = {issue: RULES[clause] for issue, clause in state["rules"].items()}
        with span(
            "rule_checks",
            inputs={
                "items": state["items"],
                "rules": state["rules"],
                "ownership": state["ownership"],
                "signals": state["signals"],
                "already_refunded": state["refunded"],
                "open_on_other_cases": state["duplicated"],
            },
        ) as run:
            results = evaluate(
                state["items"],
                facts,
                rules,
                state["refunded"],
                state["duplicated"],
                datetime.now(IST),
            )
            routing = route(
                results,
                state["items"],
                ownership=state["ownership"],
                unwell=state["unwell"],
                signals=state["signals"],
                total_minor=facts.total_minor,
            )
            run.end(
                outputs={
                    "eligibility": [result.as_dict() for result in results],
                    "decision": routing.decision,
                    "amount_minor": routing.amount_minor,
                    "reasons": routing.reasons,
                }
            )
        return {
            "eligibility": [result.as_dict() for result in results],
            "decision": routing.decision,
            "priority": routing.priority,
            "amount_minor": routing.amount_minor,
            "reasons": routing.reasons,
        }

    builder = StateGraph(InvestigationState)
    builder.add_node("gather_evidence", gather_evidence)
    builder.add_node("retrieve_policy", retrieve_policy)
    builder.add_node("validate_and_route", validate_and_route)
    builder.add_edge(START, "gather_evidence")
    builder.add_edge("gather_evidence", "retrieve_policy")
    builder.add_edge("retrieve_policy", "validate_and_route")
    builder.add_edge("validate_and_route", END)
    return builder.compile(checkpointer=checkpointer)
