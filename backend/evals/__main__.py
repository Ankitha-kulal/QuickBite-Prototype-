"""`python -m evals [--part NAME ...]`: run the parts in parallel and save what they scored."""

import argparse
import asyncio
import json
import logging
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.observability import configure_logging
from app.tracing import build_client, configure_tracing
from evals.common import row
from evals.flows import flows
from evals.parts import extraction, intent, retrieval, tool_choice

PARTS = {
    "intent": intent,
    "extraction": extraction,
    "tool_choice": tool_choice,
    "retrieval": retrieval,
    "flows": flows,
}
RESULTS = Path(__file__).parent / "results"
DATASET = "quickbite-golden"


async def _run(name: str, settings: Settings) -> dict[str, Any]:
    started = time.monotonic()
    try:
        rows = await PARTS[name](settings)
    except Exception as error:
        logging.getLogger("evals").exception("part failed")
        rows = [row(name, "part_completed", 0.0, type(error).__name__)]
    return {"part": name, "seconds": round(time.monotonic() - started), "rows": rows}


def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    scores: dict[str, list] = defaultdict(list)
    for result in results:
        for item in result["rows"]:
            scores[f"{result['part']}.{item['metric']}"].append(item["score"])
    summary = {}
    for name, values in scores.items():
        measured = [v for v in values if v is not None]
        summary[name] = {
            "mean": round(sum(measured) / len(measured), 3) if measured else None,
            "measured": len(measured),
            "unmeasured": len(values) - len(measured),
        }
    return summary


async def upload(settings: Settings, results: list[dict[str, Any]]) -> str:
    """One LangSmith example per golden case, with its scores as an experiment."""
    client = build_client(settings)
    cases: dict[str, dict[str, Any]] = defaultdict(dict)
    for result in results:
        for item in result["rows"]:
            cases[f"{result['part']}/{item['case']}"][item["metric"]] = item["score"]
    if not client.has_dataset(dataset_name=DATASET):
        client.create_dataset(DATASET, description="Synthetic golden set")
    known = {e.inputs["case"] for e in client.list_examples(dataset_name=DATASET)}
    if new := [case for case in cases if case not in known]:
        client.create_examples(
            dataset_name=DATASET,
            examples=[{"id": uuid.uuid4(), "inputs": {"case": case}} for case in new],
        )

    async def target(inputs: dict) -> dict:
        return {"scores": cases.get(inputs["case"], {})}

    def scores(run: Any, example: Any) -> dict:
        found = run.outputs["scores"]
        return {"results": [{"key": k, "score": v} for k, v in found.items() if v is not None]}

    experiment = await client.aevaluate(
        target, data=DATASET, evaluators=[scores], experiment_prefix="quickbite"
    )
    return experiment.experiment_name


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", action="append", choices=PARTS, help="default: all")
    names = parser.parse_args().part or list(PARTS)
    configure_logging()
    logging.getLogger().setLevel(logging.WARNING)
    settings = get_settings()
    tracing = configure_tracing(settings)

    results = await asyncio.gather(*(_run(name, settings) for name in names))
    report: dict[str, Any] = {
        "at": datetime.now(UTC).isoformat(),
        "models": {
            "router": settings.router_model_name,
            "agent": settings.agent_model_name,
            "judge": settings.eval_judge_model or settings.agent_model_name,
            "embeddings": settings.eval_embed_model or settings.embed_model,
        },
        "summary": summarise(results),
        "parts": results,
    }
    if tracing:
        try:
            report["langsmith_experiment"] = await upload(settings, results)
        except Exception as error:
            report["langsmith_experiment"] = f"upload failed: {type(error).__name__}"
    else:
        report["langsmith_experiment"] = "tracing is off: saved locally only"

    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    for part in results:
        print(f"{part['part']}: {part['seconds']}s")
    for name, value in sorted(report["summary"].items()):
        print(f"  {name:38} {value['mean']}  (n={value['measured']}, "
              f"unmeasured={value['unmeasured']})")  # fmt: skip
    print("Not passed or not measured:")
    failed = False
    for part in results:
        for item in part["rows"]:
            if item["score"] is None or item["score"] < 1:
                failed |= item["score"] == 0.0
                print(f"  {part['part']}/{item['case']} {item['metric']}={item['score']} "
                      f"{item['detail'][:200]}")  # fmt: skip
    print(f"LangSmith: {report['langsmith_experiment']}")
    print(f"Saved: {path}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
