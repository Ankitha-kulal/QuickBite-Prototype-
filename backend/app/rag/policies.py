"""PLACEHOLDER policy clauses, drafted for development. THEY ARE NOT APPROVED POLICY.

The owner of the product must rewrite or approve them (and app/rules/catalog.py, which holds the
numbers). After editing, run `python -m app.rag.ingest`.
"""

from dataclasses import dataclass
from datetime import datetime

from app.config import IST

REGION = "IN"
_FROM = int(datetime(2025, 1, 1, tzinfo=IST).timestamp())
_TO = int(datetime(2030, 1, 1, tzinfo=IST).timestamp())
ALL_TYPES = ("missing", "wrong", "damaged", "spoiled", "cold", "delayed")


@dataclass(frozen=True)
class Clause:
    clause_id: str
    title: str
    text: str
    complaint_types: tuple[str, ...]
    channels: tuple[str, ...] = ("app", "kiosk")
    version: int = 1
    approval_status: str = "placeholder"

    @property
    def record_id(self) -> str:
        return f"{self.clause_id}-v{self.version}"

    def metadata(self) -> dict:
        return {
            "clause_id": self.clause_id,
            "title": self.title,
            "text": self.text,
            "version": self.version,
            "region": REGION,
            "outlet_scope": "ALL",
            "complaint_types": list(self.complaint_types),
            "channels": list(self.channels),
            "effective_from": _FROM,
            "effective_to": _TO,
            "approval_status": self.approval_status,
        }


CLAUSES: tuple[Clause, ...] = (
    Clause(
        "PH-MISSING-1",
        "[Placeholder] Missing items",
        "Missing item: an item that was paid for on an app or kiosk order but was not received. "
        "Report it within 24 hours of receiving the order. The most that can be refunded is what "
        "was paid for the missing units.",
        ("missing",),
    ),
    Clause(
        "PH-WRONG-1",
        "[Placeholder] Wrong items",
        "Wrong item: a different item or variant was received instead of the one ordered. Report "
        "it within 24 hours of receiving the order. The most that can be refunded is what was "
        "paid for the item that was ordered.",
        ("wrong",),
    ),
    Clause(
        "PH-DAMAGED-1",
        "[Placeholder] Damaged items",
        "Damaged item: food that arrived spilled, crushed, leaking or in broken packaging. Report "
        "it within 24 hours of receiving the order, with a photo where possible. The most that "
        "can be refunded is what was paid for the damaged units.",
        ("damaged",),
    ),
    Clause(
        "PH-SPOILED-1",
        "[Placeholder] Food safety",
        "Spoiled or unsafe food: food that smells or looks spoiled, contains a foreign object, or "
        "made someone unwell. Report it within 24 hours. A person reviews every such complaint.",
        ("spoiled",),
    ),
    Clause(
        "PH-COLD-1",
        "[Placeholder] Cold food",
        "Cold food: food meant to be hot that arrived cold. Report it within 2 hours of "
        "receiving the order. The most that can be refunded is what was paid for the item, up "
        "to Rs 300.",
        ("cold",),
    ),
    Clause(
        "PH-DELAY-1",
        "[Placeholder] Late orders",
        "Late order: an order delivered well after the estimated time. Report it within 24 "
        "hours. There is no automatic refund for lateness; a person decides.",
        ("delayed",),
    ),
)
