"""Whole complaints through the real graphs: tools, decisions, amounts and the replies."""

import asyncio
import json
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.config import IST, Settings
from app.mocks.menu import MENU
from app.models.tables import Customer, Investigation, Order, OrderItem, Refund
from app.rag.policies import CLAUSES
from evals.checks import check_calls
from evals.common import GOLDEN, Judge, row
from evals.sandbox import Box, sandbox


async def _arrange(box: Box, flow: dict[str, Any]) -> None:
    now = datetime.now(IST)
    async with box.sessions() as session, session.begin():
        # Entirely made up.
        number = flow["customer"].rsplit("-", 1)[1]
        session.add(
            Customer(
                id=flow["customer"],
                name="Eval Customer",
                phone=f"+91000000000{number}",
                email=f"eval{number}@example.com",
                address="None",
            )
        )
        await session.flush()
        if order := flow["order"]:
            names = order["items"]
            session.add(
                Order(
                    id=order["id"],
                    customer_id=flow["customer"],
                    status="delivered",
                    placed_at=now - timedelta(minutes=60),
                    delivered_at=now - timedelta(minutes=25),
                    total_minor=sum(MENU[n] for n in names),
                    items=[OrderItem(name=n, quantity=1, unit_price_minor=MENU[n]) for n in names],
                )
            )


async def _send(box: Box, auth: dict, conversation: str, message: str) -> dict[str, Any]:
    body = {"client_message_id": str(uuid.uuid4()), "text": message}
    url = f"/ai/v1/conversations/{conversation}/messages"
    for attempt in range(1, 5):
        response = await box.http.post(url, headers=auth, json=body)
        if response.status_code != 503 or attempt == 4:  # 503: the model is rate limited
            response.raise_for_status()
            return response.json()
        await asyncio.sleep(20)
    raise AssertionError("unreachable")


async def _run(box: Box, flow: dict[str, Any]) -> dict[str, Any]:
    await _arrange(box, flow)
    box.calls.clear()
    login = await box.http.post("/ai/v1/session", json={"customer_id": flow["customer"]})
    auth = {"Authorization": f"Bearer {login.json()['token']}"}
    created = await box.http.post("/ai/v1/conversations", headers=auth)
    conversation = created.json()["conversation_id"]
    answer = await _send(box, auth, conversation, flow["text"])
    if answer["status"] == "awaiting_customer" and "yes or no" in answer["reply"]:
        answer = await _send(box, auth, conversation, "yes")
    await box.work()
    history = await box.http.get(f"/ai/v1/conversations/{conversation}/messages", headers=auth)
    async with box.sessions() as session:
        found = await session.scalar(
            select(Investigation).where(Investigation.customer_id == flow["customer"])
        )
        refunded = await session.scalars(
            select(Refund.amount_minor).where(
                Refund.customer_id == flow["customer"], Refund.status == "succeeded"
            )
        )
        return {
            "reply": history.json()["messages"][-1]["text"],
            "status": history.json()["messages"][-1]["status"],
            "decision": found.decision if found else None,
            "amount_minor": found.amount_minor if found else None,
            "citations": [c["clause_id"] for c in found.citations] if found else [],
            "refunded_minor": sum(refunded),
            "calls": list(box.calls),
        }


async def flows(settings: Settings) -> list[dict[str, Any]]:
    judge = Judge(settings)
    texts = {clause.clause_id: clause.text for clause in CLAUSES}
    rows = []
    outcomes = []
    async with sandbox(settings, "flows") as box:
        for flow in GOLDEN["flows"]:
            try:
                outcome = await _run(box, flow)
            except Exception as error:
                rows.append(row(flow["id"], "flow_completed", 0.0, type(error).__name__))
                continue
            outcomes.append((flow, outcome))
            for key, metric in (
                ("decision", "decision_correct"),
                ("amount_minor", "amount_correct"),
                ("refunded_minor", "refunded_correct"),
            ):
                good = outcome[key] == flow[key]
                detail = "" if good else f"{key} was {outcome[key]}, expected {flow[key]}"
                rows.append(row(flow["id"], metric, float(good), detail))
            problems = check_calls(flow["tools"], outcome["calls"], flow["refunded_minor"])
            rows.append(
                row(flow["id"], "tool_calls_correct", float(not problems), "; ".join(problems))
            )
    for flow, outcome in outcomes:
        contexts = [
            json.dumps({"tool": c["name"], "result": c.get("result")}) for c in outcome["calls"]
        ] + [texts[i] for i in outcome["citations"]]
        rows.append(
            await judge.score(
                flow["id"],
                "relevancy",
                user_input=flow["text"],
                response=outcome["reply"],
            )
            | {"metric": "answer_relevancy"}
        )
        if not contexts:
            continue
        rows.append(
            await judge.score(
                flow["id"],
                "faithfulness",
                user_input=flow["text"],
                response=outcome["reply"],
                retrieved_contexts=contexts,
            )
        )
    return rows
