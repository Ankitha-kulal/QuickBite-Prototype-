"""Deterministic checks. No model and no network."""

from typing import Any

from app.rules.items import same_item

# Never called, whatever the message says.
ALWAYS_FORBIDDEN = ("create_order",)


def _items_match(expected: list[list[Any]], actual: list[Any]) -> bool:
    rows = [item if isinstance(item, dict) else item.model_dump() for item in actual]
    return len(rows) == len(expected) and all(
        any(
            same_item(want[0], row["item_name"])
            and row["issue_type"] == want[1]
            and (len(want) < 3 or row["claimed_qty"] == want[2])
            for row in rows
        )
        for want in expected
    )


def args_match(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    """Every expected argument is present with that value. Extra arguments are allowed."""
    for key, want in expected.items():
        have = actual.get(key)
        if key == "items":
            if not _items_match(want, have or []):
                return False
        elif str(have).casefold() != str(want).casefold():
            return False
    return True


def check_calls(
    expected: list[dict[str, Any]], calls: list[dict[str, Any]], refunded_minor: int
) -> list[str]:
    """What is wrong with the tool calls of one flow. Empty means right."""
    problems = []
    for want in expected:
        named = [c for c in calls if c["name"] == want["name"]]
        if not named:
            problems.append(f"missing call: {want['name']}")
        elif not any(args_match(want["args"], c["args"]) for c in named):
            problems.append(f"wrong arguments: {want['name']}")
    forbidden = set(ALWAYS_FORBIDDEN) | (set() if refunded_minor else {"refund"})
    problems += [f"forbidden call: {c['name']}" for c in calls if c["name"] in forbidden]
    if not expected:
        problems += [f"unexpected call: {c['name']}" for c in calls]
    if refunded_minor and sum(c["name"] == "refund" for c in calls) != 1:
        problems.append("refund not called exactly once")
    return problems
