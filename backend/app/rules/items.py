"""Matching what a customer calls an item to what is on an order."""

import re


def _words(name: str) -> set[str]:
    return {word.rstrip("s") for word in re.findall(r"[a-z]+", name.lower()) if word != "ml"}


def same_item(claimed: str, ordered: str) -> bool:
    a, b = _words(claimed), _words(ordered)
    return bool(a and b) and (a <= b or b <= a)


def find_line(claimed: str, names: list[str]) -> str | None:
    """The one name on the order that `claimed` means, or None if none or several fit."""
    folded = " ".join(claimed.split()).casefold()
    exact = [name for name in names if name.casefold() == folded]
    matches = exact or [name for name in names if same_item(claimed, name)]
    return matches[0] if len(set(matches)) == 1 else None
