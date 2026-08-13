"""Eligibility per item, then routing. Pure functions over facts from the services."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from app.rules.catalog import AUTO_LIMIT_MINOR, Rule
from app.rules.items import find_line

Decision = Literal["auto", "human", "escalate"]


@dataclass(frozen=True)
class OrderFacts:
    channel: str
    status: str
    # When the customer got the food: delivery time, or the kiosk sale.
    received_at: datetime | None
    # {name: (quantity, unit price actually paid, in paise)}
    lines: dict[str, tuple[int, int]]
    total_minor: int


@dataclass
class ItemResult:
    item_name: str
    checks: list[dict[str, Any]]
    max_refund_minor: int
    clause_id: str | None

    @property
    def passed(self) -> bool:
        return all(check["passed"] for check in self.checks)

    def as_dict(self) -> dict[str, Any]:
        return {
            "item_name": self.item_name,
            "checks": self.checks,
            "max_refund_minor": self.max_refund_minor,
            "clause_id": self.clause_id,
        }


@dataclass
class Routing:
    decision: Decision
    priority: Literal["normal", "high"]
    # Computed from the rules. Not a refund, and not a promise of one.
    amount_minor: int
    reasons: list[str] = field(default_factory=list)


def evaluate(
    items: list[dict[str, Any]],
    order: OrderFacts,
    rules: dict[str, Rule],
    refunded: list[str],
    duplicated: list[str],
    now: datetime,
) -> list[ItemResult]:
    """`rules` maps issue type to the rule of the retrieved clause. `refunded` and `duplicated`
    are item names from other cases on this order."""
    names = list(order.lines)
    used: dict[str, int] = {}
    results = []
    for item in items:
        line = find_line(item["item_name"], names)
        rule = rules.get(item["issue_type"])
        quantity, unit_price = order.lines[line] if line else (0, 0)
        # Two claims about one line share its quantity.
        claimed = item["claimed_qty"] + used.get(line or "", 0)
        in_time = (
            rule is not None
            and order.received_at is not None
            and now - order.received_at <= timedelta(hours=rule.report_window_hours)
        )
        checks = {
            "item_on_order": line is not None,
            "quantity_within_order": line is not None and claimed <= quantity,
            "within_report_window": in_time,
            "not_already_refunded": not (line and find_line(line, refunded)),
            "no_duplicate_case": not (line and find_line(line, duplicated)),
            "order_paid": order.status != "cancelled" and order.total_minor > 0,
            "policy_found": rule is not None,
        }
        amount = 0
        if all(checks.values()):
            used[line] = claimed
            amount = min(unit_price * item["claimed_qty"], rule.max_refund_minor)
        results.append(
            ItemResult(
                item_name=line or item["item_name"],
                checks=[{"name": name, "passed": passed} for name, passed in checks.items()],
                max_refund_minor=amount,
                clause_id=rule.clause_id if rule else None,
            )
        )
    return results


def route(
    results: list[ItemResult],
    items: list[dict[str, Any]],
    *,
    ownership: str,
    unwell: bool,
    signals: list[str],
    total_minor: int,
) -> Routing:
    """Anything short of a clean case goes to a person."""
    amount = min(sum(result.max_refund_minor for result in results), total_minor)
    spoiled = any(item["issue_type"] == "spoiled" for item in items)
    if unwell or spoiled:
        reasons = (["illness_mentioned"] if unwell else []) + (["food_safety"] if spoiled else [])
        return Routing("human", "high", amount, reasons + signals)
    if any(result.clause_id is None for result in results):
        return Routing("escalate", "normal", amount, ["no_applicable_policy", *signals])

    reasons = list(signals)
    if ownership != "verified":
        reasons.append("receipt_only")
    failed = {c["name"] for r in results for c in r.checks if not c["passed"]}
    reasons += [f"failed_{name}" for name in sorted(failed)]
    if amount > AUTO_LIMIT_MINOR:
        reasons.append("above_auto_limit")
    if amount <= 0 and not failed:
        reasons.append("no_refundable_amount")
    if reasons:
        return Routing("human", "normal", amount, reasons)
    return Routing("auto", "normal", amount)
