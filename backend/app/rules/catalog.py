"""Limits per policy clause. Money is integer paise.

PLACEHOLDER VALUES: nobody has approved these. They mirror the placeholder clauses in
app/rag/policies.py. Refunds are made on them against the mock payments service only: replace or
approve them before any real money moves.
"""

from dataclasses import dataclass

# Above this total a person decides.
AUTO_LIMIT_MINOR = 30000
# This many refunds in the period is a risk signal.
FREQUENT_REFUNDS = 3
FREQUENT_REFUNDS_DAYS = 30


@dataclass(frozen=True)
class Rule:
    clause_id: str
    issue_type: str
    report_window_hours: int
    max_refund_minor: int
    version: int = 1


RULES: dict[str, Rule] = {
    rule.clause_id: rule
    for rule in (
        Rule("PH-MISSING-1", "missing", 24, 150000),
        Rule("PH-WRONG-1", "wrong", 24, 150000),
        Rule("PH-DAMAGED-1", "damaged", 24, 150000),
        Rule("PH-SPOILED-1", "spoiled", 24, 150000),
        Rule("PH-COLD-1", "cold", 2, 30000),
        Rule("PH-DELAY-1", "delayed", 24, 0),
    )
}
