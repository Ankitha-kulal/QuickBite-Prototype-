"""Stand-ins for the model. No test calls a real provider."""

import json
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from app.rag.store import Hit


class ScriptedModel(BaseChatModel):
    """Returns (or raises) the scripted answers in order, and records every call."""

    script: list[Any] = Field(default_factory=list)
    calls: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: list[Any], **kwargs: Any) -> Any:
        return self.bind(tools=[tool.name for tool in tools])

    def tool_call(self, name: str, **args: Any) -> None:
        call = {"name": name, "args": args, "id": f"call-{len(self.script)}-{len(self.calls)}"}
        self.script.append(AIMessage(content="", tool_calls=[call]))

    def lookup(self, name: str = "list_recent_orders", **args: Any) -> None:
        """The resolver agent makes one call and then stops."""
        self.tool_call(name, **args)
        self.script.append("done")

    def extraction(self, *items: str, unwell: bool = False, issue: str = "missing") -> None:
        issues = [
            {"item_name": n, "issue_type": issue, "claimed_qty": 1, "customer_note": None}
            for n in items
        ]
        self.script.append(json.dumps({"items": issues, "mentions_illness": unwell}))

    def pending(self, kind: str, confirmation: str = "none") -> None:
        self.script.append(json.dumps({"kind": kind, "confirmation": confirmation}))

    def intent(self, name: str, confidence: float = 0.95) -> None:
        self.script.append(json.dumps({"intent": name, "confidence": confidence}))

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> ChatResult:
        self.calls.append({"messages": messages, **kwargs})
        assert self.script, "the model was called more often than the test expected"
        answer = self.script.pop(0)
        if isinstance(answer, Exception):
            raise answer
        message = answer if isinstance(answer, AIMessage) else AIMessage(content=answer)
        return ChatResult(generations=[ChatGeneration(message=message)])


class MemoryStore:
    """In-memory VectorStore. Ranks by shared words; applies the same filters."""

    def __init__(self) -> None:
        self.records: dict[str, tuple[dict[str, Any], dict]] = {}
        self.queries: list[str] = []
        self.score: float | None = None  # force the rerank score
        self.fail = False

    async def upsert(self, ids: list[str], metadata: list[dict], sparse: list[dict]) -> None:
        self.records.update(zip(ids, zip(metadata, sparse, strict=True), strict=True))

    def _matching(self, filter: dict) -> list[Hit]:
        if self.fail:
            raise ConnectionError("down")
        ops = {
            "$eq": lambda value, wanted: value == wanted,
            "$in": lambda value, wanted: any(
                v in wanted for v in (value if isinstance(value, list) else [value])
            ),
            "$lte": lambda value, wanted: value <= wanted,
            "$gt": lambda value, wanted: value > wanted,
        }
        return [
            Hit(record_id, metadata)
            for record_id, (metadata, _) in self.records.items()
            if all(
                ops[op](metadata[field], wanted)
                for field, condition in filter.items()
                for op, wanted in condition.items()
            )
        ]

    async def dense_search(self, query: str, filter: dict, top_k: int) -> list[Hit]:
        self.queries.append(query)
        return self._matching(filter)[:top_k]

    async def sparse_search(self, vector: dict, filter: dict, top_k: int) -> list[Hit]:
        weights = dict(zip(vector["indices"], vector["values"], strict=True))

        def score(hit: Hit) -> float:
            stored = self.records[hit.id][1]
            pairs = zip(stored["indices"], stored["values"], strict=True)
            return sum(weights.get(i, 0) * v for i, v in pairs)

        return sorted(self._matching(filter), key=score, reverse=True)[:top_k]

    async def rerank(self, query: str, documents: list[str]) -> list[tuple[int, float]]:
        score = 0.9 if self.score is None else self.score
        return [(i, score - i / 100) for i in range(len(documents))]
