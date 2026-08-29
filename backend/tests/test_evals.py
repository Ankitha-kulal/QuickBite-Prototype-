"""The evaluation's deterministic parts. No model, network or RAGAS."""

import asyncio

from fakes import MemoryStore, ScriptedModel

from app.config import get_settings
from app.rag.retrieval import PolicyRetriever
from evals import flows, sandbox
from evals.__main__ import summarise
from evals.checks import args_match, check_calls
from evals.common import GOLDEN, row

REFUND = {"name": "refund", "args": {"amount_minor": 6000}}
LOOKUP = {"name": "get_order_details", "args": {"order_id": "EV-1"}}


def test_right_calls_pass_and_wrong_ones_are_named() -> None:
    expected = [LOOKUP, REFUND]

    assert check_calls(expected, [LOOKUP, REFUND], 6000) == []
    assert check_calls(expected, [LOOKUP], 6000) == [
        "missing call: refund",
        "refund not called exactly once",
    ]
    wrong = {"name": "refund", "args": {"amount_minor": 600}}
    assert check_calls(expected, [LOOKUP, wrong], 6000) == ["wrong arguments: refund"]
    assert check_calls([], [REFUND], 0) == ["forbidden call: refund", "unexpected call: refund"]


def test_item_arguments_are_compared_by_item_and_issue() -> None:
    call = {"items": [{"item_name": "Coke (300 ml)", "issue_type": "missing", "claimed_qty": 1}]}

    assert args_match({"items": [["coke", "missing"]]}, call)
    assert not args_match({"items": [["coke", "cold"]]}, call)
    assert not args_match({"items": [["coke", "missing"], ["fries", "missing"]]}, call)


def test_summary_counts_unmeasured_separately() -> None:
    rows = [row("a", "faithfulness", 1.0), row("b", "faithfulness", None, "RateLimit")]

    assert summarise([{"part": "flows", "rows": rows}]) == {
        "flows.faithfulness": {"mean": 1.0, "measured": 1, "unmeasured": 1}
    }


def test_golden_set_is_synthetic() -> None:
    assert all(flow["customer"].startswith("EVAL-") for flow in GOLDEN["flows"])


async def test_flows_harness_runs_beside_another_sandbox(database_url: str, monkeypatch) -> None:
    """Fake models: this proves the harness, and scores nothing about the real ones."""
    router, agent = ScriptedModel(), ScriptedModel()
    store = MemoryStore()
    retriever = PolicyRetriever(store, min_score=0.05, statuses=("placeholder",))
    await retriever.ingest()
    monkeypatch.setattr(sandbox, "build_router_model", lambda settings: router)
    monkeypatch.setattr(sandbox, "build_agent_model", lambda settings: agent)
    monkeypatch.setattr(sandbox, "build_vision_model", lambda settings: None)
    monkeypatch.setattr(sandbox, "build_retriever", lambda settings: retriever)
    settings = get_settings().model_copy(update={"database_url": database_url})
    flow = GOLDEN["flows"][0]
    router.intent("complaint")
    router.extraction("coke")
    agent.lookup("get_order_details", order_id="EV-1")

    async def other() -> None:
        async with sandbox.sandbox(settings, "other"):
            pass

    async with sandbox.sandbox(settings, "harness") as box:
        await asyncio.create_task(other())  # opening and closing one must not affect this one
        outcome = await flows._run(box, flow)

    got = (outcome["decision"], outcome["amount_minor"], outcome["refunded_minor"])
    assert got == ("auto", 6000, 6000)
    assert check_calls(flow["tools"], outcome["calls"], flow["refunded_minor"]) == []
