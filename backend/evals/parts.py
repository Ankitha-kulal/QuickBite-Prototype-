"""The model and retrieval parts. Each is independent and returns a list of result rows."""

from functools import partial
from typing import Any

from app.agents.extraction import extract
from app.agents.intent import classify
from app.agents.resolver import look_up
from app.config import Settings
from app.llm import ModelUnavailable, build_agent_model, build_router_model
from app.rag.build import build_retriever
from app.rag.policies import CLAUSES
from app.rag.retrieval import build_query
from app.rules.items import same_item
from evals.checks import args_match
from evals.common import GOLDEN, Judge, retrying, row


async def intent(settings: Settings) -> list[dict[str, Any]]:
    model = build_router_model(settings)
    rows = []
    for number, case in enumerate(GOLDEN["intent"], start=1):
        try:
            found = await retrying(lambda c=case: classify(model, c["text"], None))
        except ModelUnavailable as error:
            rows.append(row(f"intent-{number}", "intent_accuracy", None, str(error)))
            continue
        good = found.intent == case["expected"]
        detail = "" if good else f"{case['text']!r}: {found.intent}, not {case['expected']}"
        rows.append(row(f"intent-{number}", "intent_accuracy", float(good), detail))
    return rows


async def extraction(settings: Settings) -> list[dict[str, Any]]:
    model = build_router_model(settings)
    rows = []
    for number, case in enumerate(GOLDEN["extraction"], start=1):
        case_id = f"extraction-{number}"
        try:
            found = await retrying(lambda c=case: extract(model, [c["text"]]))
        except ModelUnavailable as error:
            rows.append(row(case_id, "extraction", None, str(error)))
            continue
        got = [(i.item_name, i.issue_type, i.claimed_qty) for i in found.items]
        good = (
            len(got) == len(case["items"])
            and found.mentions_illness == case["unwell"]
            and all(
                any(same_item(name, g[0]) and (issue, qty) == g[1:] for g in got)
                for name, issue, qty in case["items"]
            )
        )
        detail = "" if good else f"{case['text']!r}: {got}, unwell={found.mentions_illness}"
        rows.append(row(case_id, "extraction", float(good), detail))
    return rows


class _Recorder:
    """Keeps every tool call the model asks for, including ones that would be refused."""

    def __init__(self, model: Any) -> None:
        self.model, self.calls, self._bound = model, [], None

    def bind_tools(self, tools: list, **kwargs: Any) -> "_Recorder":
        self._bound = self.model.bind_tools(tools, **kwargs)
        return self

    async def ainvoke(self, messages: list) -> Any:
        answer = await self._bound.ainvoke(messages)
        self.calls += answer.tool_calls
        return answer


async def tool_choice(settings: Settings) -> list[dict[str, Any]]:
    """Which tool the order-finding agent picks, with what arguments."""
    from app.tools.permissions import ORDER_RESOLVER, tools_for
    from evals.sandbox import sandbox

    model = build_agent_model(settings)
    rows = []
    async with sandbox(settings, "choice") as box:
        tools = tools_for(ORDER_RESOLVER, box.tools)
        for case in GOLDEN["tool_choice"]:
            recorder = _Recorder(model)
            config = {"configurable": {"customer_id": "CUST-1001"}}
            try:
                ask = partial(look_up, recorder, tools, [case["text"]], config)
                await retrying(ask)
            except ModelUnavailable as error:
                rows.append(row(case["id"], "right_tool", None, str(error)))
                continue
            names = [call["name"] for call in recorder.calls]
            accepted = [case["tool"], *case.get("also", [])]
            matching = [c for c in recorder.calls if c["name"] in accepted]
            rows.append(
                row(case["id"], "right_tool", float(bool(matching)), "" if matching else str(names))
            )
            good = any(args_match(case["args"], c["args"]) for c in matching)
            rows.append(
                row(case["id"], "right_arguments", float(good), "" if good else str(matching))
            )
            foreign = [n for n in names if n not in tools]
            rows.append(
                row(case["id"], "no_forbidden_tool", float(not foreign), ", ".join(foreign))
            )
    return rows


async def retrieval(settings: Settings) -> list[dict[str, Any]]:
    from datetime import datetime

    from app.config import IST

    retriever = build_retriever(settings)
    if retriever is None:
        return [row("retrieval", "context_recall", None, "no Pinecone key")]
    judge = Judge(settings)
    texts = {clause.clause_id: clause.text for clause in CLAUSES}
    rows = []
    for case in GOLDEN["retrieval"]:
        case_id = f"{case['issue']}-{case['channel']}"
        found = await retriever.find(case["issue"], case["channel"], datetime.now(IST))
        ids = [clause["clause_id"] for clause in found]
        first = bool(ids) and ids[0] == case["clause"]
        rows.append(row(case_id, "right_clause_first", float(first), "" if first else str(ids)))
        sample = {
            "user_input": build_query(case["issue"], case["channel"]),
            "reference": texts[case["clause"]],
            "retrieved_contexts": [texts[i] for i in ids],
        }
        for name in ("precision", "recall"):
            if ids:
                result = await judge.score(case_id, name, **sample)
            else:
                result = row(case_id, name, 0.0, "nothing retrieved")
            rows.append({**result, "metric": f"context_{name}"})
    return rows
