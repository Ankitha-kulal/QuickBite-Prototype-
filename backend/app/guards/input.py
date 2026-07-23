"""Basic checks on what the customer typed."""

import unicodedata

MAX_TEXT_LENGTH = 2000
_ALLOWED_CONTROLS = "\n\r\t"


def clean_text(value: str) -> str:
    """Trim the text. Raises ValueError for characters that are not text."""
    if any(
        unicodedata.category(char) in ("Cc", "Cs") and char not in _ALLOWED_CONTROLS
        for char in value
    ):
        raise ValueError("text contains control characters")
    return value.strip()
