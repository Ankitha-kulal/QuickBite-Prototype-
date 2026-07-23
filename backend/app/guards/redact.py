"""Remove PII from text before it is logged, checkpointed or sent to a model.

Emails, card numbers and phone numbers can be recognised. Postal addresses cannot be matched
reliably, so free text is never logged at all.
"""

import re

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_CARD = re.compile(r"(?<![\w-])(?:\d[ -]?){12,18}\d(?![\w-])")
_PHONE = re.compile(
    r"(?<![\w-])(?:\+\d{1,3}[ -]?)?"
    r"(?:\d{5}[ -]?\d{5}|\(?\d{3,5}\)?[ -]?\d{3}[ -]?\d{3,4})"  # 5+5 is the Indian mobile form
    r"(?![\w-])"
)


def redact(value: str) -> str:
    value = _EMAIL.sub("[email]", value)
    value = _CARD.sub("[card]", value)
    return _PHONE.sub("[phone]", value)
