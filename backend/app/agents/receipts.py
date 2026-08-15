"""Read photos sent at intake and compare a receipt with the order records.

What the vision model reads is a claim. It is checked in code against the services, which enforce
ownership, and it never verifies an order by itself: the customer still confirms an order of their
own, and an unlinked kiosk receipt reveals nothing about the order.
"""

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from app.agents import replies
from app.investigation.vision import MAX_IMAGES, PhotoReading, printed_paise, read_photo
from app.llm import ModelUnavailable
from app.models.services import ORDER_ID_PATTERN
from app.tracing import span

logger = logging.getLogger("app.agents.receipts")

Outcome = Literal[
    "none",  # no receipt: nothing to match
    "own_order",  # matches an order of the customer's own; they still confirm it
    "receipt_only",  # matches an unlinked kiosk order
    "no_match",
    "mismatch",
    "unreadable",
]
# These stop an order being proposed in the same turn: the customer is asked to type the details.
FAILED: tuple[Outcome, ...] = ("no_match", "mismatch", "unreadable")

_NUMBER = re.compile(r"[A-Za-z0-9][A-Za-z0-9/-]{0,23}")
_FOREIGN_MONEY = re.compile(r"[$€£¥]|\b(?:USD|EUR|GBP|AED|SGD)\b", re.IGNORECASE)
_DATE_FORMATS = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y",
                 "%b %d %Y", "%B %d %Y", "%d/%m/%y", "%d-%b-%Y", "%d-%b-%y")  # fmt: skip


@dataclass
class Examined:
    outcome: Outcome = "none"
    note: str = ""  # what to tell the customer
    question: str | None = None  # what to ask when the receipt could not be used
    order: dict[str, Any] | None = None  # own_order
    proof: dict[str, str] | None = None  # receipt_only
    facts: list[dict[str, Any]] = field(default_factory=list)
    # {attachment_id: reading, or None if it could not be read}
    readings: dict[str, dict[str, Any] | None] = field(default_factory=dict)


def printed_date(text: str | None) -> date | None:
    """The date on a receipt, day before month, or None if it cannot be told."""
    words = re.sub(r"[,]", " ", text or "").split()
    for size in (3, 1):
        for start in range(len(words) - size + 1):
            candidate = " ".join(words[start : start + size])
            for pattern in _DATE_FORMATS:
                try:
                    return datetime.strptime(candidate, pattern).date()
                except ValueError:
                    continue
    return None


def _number(reading: PhotoReading) -> str | None:
    value = (reading.receipt_no or "").strip().lstrip("#").strip()
    return value.upper() if _NUMBER.fullmatch(value) else None


def _store(reading: PhotoReading) -> str | None:
    value = re.sub(r"(?i)quick\s*bite|\b(?:store|outlet|branch)\b", " ", reading.store or "")
    value = " ".join(re.sub(r"[^A-Za-z0-9 ]", " ", value).split())
    return value[:80] or None


def _is_ours(reading: PhotoReading) -> bool:
    merchant = re.sub(r"[^a-z]", "", (reading.merchant_name or "").lower())
    if merchant and "quickbite" not in merchant:
        return False
    return not _FOREIGN_MONEY.search(reading.total_text or "")


def _clean(text: str | None, allowed: str, limit: int) -> str:
    """Text from an image, cut down to plain characters before it is repeated."""
    return " ".join(re.sub(rf"[^{allowed}]", " ", text or "").split())[:limit].strip()


_WORDS = r"A-Za-z0-9&'().,\- "
_MONEY = r"0-9A-Za-z$€£¥₹., "


def _listing(reading: PhotoReading) -> str:
    """The whole receipt as read, for a customer whose receipt matched nothing."""
    items = []
    for line in reading.lines[:10]:
        if name := _clean(line.name, _WORDS, 40):
            quantity = line.quantity if line.quantity and 0 < line.quantity < 1000 else None
            items.append(f"{quantity} x {name}" if quantity else name)
    rows = [
        ("Business", _clean(reading.merchant_name, _WORDS, 40)),
        ("Store", _clean(reading.store, _WORDS, 60)),
        ("Date and time", _clean(reading.date_text, r"0-9A-Za-z/:.,\- ", 40)),
        ("Items", ", ".join(items)),
        ("Total", _clean(reading.total_text, _MONEY, 20)),
    ]
    listed = "".join(f"- {label}: {value}\n" for label, value in rows if value)
    return replies.PHOTO_SAYS.format(listed=listed) if listed else ""


def _summary(reading: PhotoReading) -> str:
    """The number and total, for a receipt that did match."""
    parts = []
    if number := _number(reading):
        parts.append(f"number {number}")
    if total := _clean(reading.total_text, _MONEY, 20):
        parts.append(f"total {total}")
    return replies.RECEIPT_READ.format(details=", ".join(parts)) if parts else ""


def _differences(reading: PhotoReading, order: dict[str, Any]) -> list[str]:
    different = []
    total = printed_paise(reading.total_text)
    if total is not None and total != order["total_minor"]:
        different.append("total")
    printed = printed_date(reading.date_text)
    if printed and printed != datetime.fromisoformat(order["placed_at"]).date():
        different.append("date")
    return different


async def _match(
    reading: PhotoReading,
    tools: dict[str, BaseTool],
    config: RunnableConfig,
    result: Examined,
) -> None:
    number, store = _number(reading), _store(reading)
    read = _summary(reading)

    def quoting(text: str) -> str:
        # The output guard lets through exactly this text, which is labelled as the photo's.
        if text:
            result.facts.append({"photo_quote": text})
        return text

    def unusable(outcome: Outcome, note: str, question: str) -> None:
        result.outcome, result.note, result.question = outcome, note, question

    def not_found() -> None:
        first = (
            replies.RECEIPT_NOT_FOUND.format(number=number) if number else replies.RECEIPT_NO_MATCH
        )
        note = quoting(first) + quoting(_listing(reading))
        unusable("no_match", note, replies.ASK_RESEND)

    if not _is_ours(reading):
        return not_found()
    if number is None:
        return unusable("unreadable", quoting(read) + replies.RECEIPT_UNREADABLE, replies.ASK_TYPED)

    order, unlinked = None, False
    if re.fullmatch(ORDER_ID_PATTERN, number):
        found = await tools["get_order_details"].ainvoke({"order_id": number}, config=config)
        order = None if "error" in found else found
    if order is None:
        if store is None:
            return unusable(
                "unreadable", quoting(read) + replies.RECEIPT_NO_STORE, replies.ASK_TYPED
            )
        found = await tools["match_kiosk_order"].ainvoke(
            {"receipt_no": number, "store": store}, config=config
        )
        if error := found.get("error"):
            logger.info("receipt not matched", extra={"error_code": error["code"]})
            if error["code"] == "not_found":
                return not_found()
            return unusable(
                "unreadable", quoting(read) + replies.RECEIPT_UNCHECKED, replies.ASK_TYPED
            )
        order, unlinked = found, found.get("ownership") == "receipt_only"

    if different := _differences(reading, order):
        if unlinked:  # saying which field differs would reveal the order
            return not_found()
        note = replies.RECEIPT_MISMATCH.format(what=" and ".join(different))
        return unusable("mismatch", quoting(read) + note, replies.ASK_ORDER)

    read = quoting(read)
    if unlinked:
        result.outcome, result.note = "receipt_only", read + replies.RECEIPT_MATCHES_KIOSK
        result.proof = {
            "order_id": order["order_id"],
            "receipt_no": order["receipt_no"],
            "store": order["store"],
        }
    else:
        result.outcome, result.note = "own_order", read + replies.RECEIPT_MATCHES_OWN
        result.order = order


async def examine(
    vision: BaseChatModel | None,
    upload_dir: str,
    attachment_ids: list[str],
    tools: dict[str, BaseTool],
    config: RunnableConfig,
) -> Examined:
    """Read each new photo. The first receipt is matched against the records."""
    result = Examined()
    receipt: PhotoReading | None = None
    failed = False
    other = None
    for attachment_id in attachment_ids[:MAX_IMAGES]:
        reading = None
        if vision is not None:
            try:
                content = await asyncio.to_thread((Path(upload_dir) / attachment_id).read_bytes)
                with span("vision_read", inputs={"attachment_id": attachment_id}) as run:
                    reading = await read_photo(vision, content)
                    run.end(outputs=reading.model_dump())
            except (ModelUnavailable, OSError) as error:
                logger.warning("photo not read", extra={"error_type": type(error).__name__})
        result.readings[attachment_id] = reading.model_dump() if reading else None
        if reading is None or (reading.kind == "other" and reading.image_quality != "good"):
            failed = True
        elif reading.kind == "receipt":
            receipt = receipt or reading
        elif reading.kind == "other":
            other = reading

    if receipt is not None:
        await _match(receipt, tools, config, result)
    elif failed:
        result.outcome, result.note = "unreadable", replies.PHOTO_UNREADABLE
        result.question = replies.ASK_TYPED
    elif other is not None:
        result.note = replies.PHOTO_NOT_RECEIPT
    if attachment_ids:
        logger.info("photo examined", extra={"intent": result.outcome})
    return result
