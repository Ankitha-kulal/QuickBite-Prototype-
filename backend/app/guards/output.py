"""Grounding guard (hard rule 6).

A reply may only state an order id, case or reference id, amount, clock time or duration that is
present in the tool results or stored state passed in as `facts`.
"""

import re
from collections.abc import Iterator
from typing import Any

_IDENTIFIER = re.compile(r"\b[A-Z]{1,4}-[A-Z0-9]*\d[A-Z0-9]*\b", re.IGNORECASE)
_NUMBERED = re.compile(
    r"\b(?:order|case|ticket|reference|receipt)\s*(?:id|number|no\.?)?\s*[:#]?\s*(\d{3,})\b",
    re.IGNORECASE,
)
_NUMBER = r"(\d[\d,]*(?:\.\d{1,2})?)"
_RUPEES = re.compile(rf"(?:₹|\bRs\.?|\bINR)\s*{_NUMBER}", re.IGNORECASE)
_RUPEES_AFTER = re.compile(rf"\b{_NUMBER}\s*(?:rupees?|INR)\b", re.IGNORECASE)
_PAISE = re.compile(r"\b(\d[\d,]*)\s*paise\b", re.IGNORECASE)
_CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})(?:\s*([ap])\.?m\b\.?)?", re.IGNORECASE)
_DURATION = re.compile(r"\b\d+\s*(?:minutes?|mins?|hours?|hrs?|days?)\b", re.IGNORECASE)

FALLBACK_REPLY = (
    "I could not confirm those details, so I will not state them. "
    "Please ask again, or ask to talk to a support agent."
)


def _walk(value: Any, key: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(value, dict):
        for name, item in value.items():
            yield from _walk(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item, key)
    else:
        yield key, value


def _rupees_to_paise(number: str) -> int:
    rupees, _, paise = number.replace(",", "").partition(".")
    return int(rupees) * 100 + int(paise.ljust(2, "0") or 0)


def ungrounded_claims(reply: str, facts: list[dict[str, Any]]) -> list[str]:
    """The kinds of claim in `reply` that no fact supports."""
    # Text quoted from the customer's photo is labelled as theirs, so it is not our claim.
    for key, value in _walk(facts):
        if key == "photo_quote":
            reply = reply.replace(value, " ")
    ids: set[str] = set()
    amounts: set[int] = set()
    clocks: set[tuple[int, int]] = set()
    durations: set[str] = set()
    for key, value in _walk(facts):
        if isinstance(value, int) and key.endswith("_minor"):
            amounts.add(value)
        elif isinstance(value, str):
            if key.endswith(("_id", "_no")):
                ids.add(value.upper())
            if key.endswith("_at") and (match := re.search(r"T(\d{2}):(\d{2})", value)):
                clocks.add((int(match[1]), int(match[2])))
            durations.update(found.lower() for found in _DURATION.findall(value))

    problems = []
    if any(found.upper() not in ids for found in _IDENTIFIER.findall(reply)) or any(
        not any(number in known for known in ids) for number in _NUMBERED.findall(reply)
    ):
        problems.append("identifier")

    stated = [_rupees_to_paise(n) for n in _RUPEES.findall(reply) + _RUPEES_AFTER.findall(reply)]
    stated += [int(n.replace(",", "")) for n in _PAISE.findall(reply)]
    if any(amount not in amounts for amount in stated):
        problems.append("amount")

    for hour_text, minute_text, meridiem in _CLOCK.findall(reply):
        hour, minute = int(hour_text), int(minute_text)
        if meridiem:
            hour = hour % 12 + (12 if meridiem.lower() == "p" else 0)
        if (hour, minute) not in clocks:
            problems.append("time")
            break

    if any(found.lower() not in durations for found in _DURATION.findall(reply)):
        problems.append("duration")
    return problems
