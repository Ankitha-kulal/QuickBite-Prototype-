"""Customer-facing texts, all written by code. Values put into them come from tool results."""

from datetime import datetime
from typing import Any

FEATURE_UNAVAILABLE = (
    "Ordering, order tracking and general questions are not available in this version. "
    "I can help with a problem with an order, or connect you to a support agent."
)
GREETING = (
    "Hello. I can help with a problem with an order, or connect you to a support agent. "
    "What happened?"
)
CLARIFY = "I am not sure what you need. Is something wrong with an order you received?"
HANDOFF_DONE = (
    "I have passed this conversation to our support team. Your reference is {handoff_id}."
)
HANDOFF_EXISTS = "Our support team already has this conversation. Your reference is {handoff_id}."
HANDOFF_UNCONFIRMED = (
    "I could not confirm that your request reached our support team. Please ask again in a moment."
)
YOU_ARE_WELCOME = "You are welcome. "
STILL_NEEDED = "I still need an answer for your complaint. "
CANCELLED = "Okay. I have not registered a complaint."

ASK_ISSUE = "Sorry about that. Which item had a problem, and what was wrong with it?"
ASK_ORDER = (
    "I could not match that to an order on your account. Please send the order id, or for a "
    "kiosk order the receipt number and the store name."
)
CONFIRM_ORDER = "Is this about your order {order}? Please reply yes or no."

CASE_REGISTERED = "I have registered your complaint. Your case id is {case_id}."
CASE_LINKED = "You already have a case for this item, and I have linked this to it: {case_id}."
CASE_HANDED_OFF = " Our support team has it now. Your reference is {handoff_id}."
CASE_HANDOFF_FAILED = (
    " I could not confirm that our support team received it. Please ask for a support agent."
)
CHECKING = " I am checking the details now."
PHOTO_ADDED = "I have added your photo to case {case_id}."
RECEIPT_READ = "I read this receipt: {details}. "
RECEIPT_MATCHES_OWN = "It matches an order on your account. "
RECEIPT_MATCHES_KIOSK = "It matches a kiosk order in our records. "
RECEIPT_NO_MATCH = "This receipt matches none of our orders.\n"
RECEIPT_NOT_FOUND = (
    "I could not find order or receipt number {number} in our records. It matches none of our "
    "orders.\n"
)
PHOTO_SAYS = "Here is what I read from your photo. It is not from our records:\n{listed}"
ASK_RESEND = (
    "You can send the photo again, or type the order id, or the receipt number and the store. "
    "I can also connect you to support if you ask."
)
RECEIPT_MISMATCH = (
    "That order number is on your account, but the {what} on the photo does not match our "
    "record, so I have not used the photo. "
)
RECEIPT_UNREADABLE = "I could not read the order or receipt number. "
RECEIPT_NO_STORE = "I could not read the store name. "
RECEIPT_UNCHECKED = "I could not check it just now. "
PHOTO_UNREADABLE = "I could not read your photo. "
PHOTO_NOT_RECEIPT = "Your photo does not show a receipt or food. "
EARLIER_RECEIPT_FAILED = "Your receipt did not match, so please check this carefully. "
ASK_TYPED = "Please type the order or receipt number and the store name."
CHECKED = "I have finished checking case {case_id}. No refund has been made."
NOT_ON_ORDER = " I could not match these to your order: {items}."
CHECK_FAILED = "I could not finish checking case {case_id}. No refund has been made."
WILL_REVIEW = " A support person will review it. Your reference is {handoff_id}."
REFUND_APPROVED = (
    "I have finished checking case {case_id}. A refund of {amount} has been approved and is being "
    "processed."
)
REFUND_DONE = "Your refund of {amount} for case {case_id} has been confirmed."
REFUND_PENDING = (
    "The refund for case {case_id} is not confirmed yet. Our support team is checking it. Your "
    "reference is {handoff_id}."
)
REFUND_REFUSED = (
    "The refund for case {case_id} could not be made. Our support team will review it. Your "
    "reference is {handoff_id}."
)
REVIEW_REJECTED = (
    "Our team reviewed case {case_id}. No refund will be made. You can ask for a support agent if "
    "you disagree."
)
NEED_EVIDENCE = (
    "Our team needs another photo to finish case {case_id}. Please send a photo of the food or the "
    "receipt here."
)
EVIDENCE_SENT = " It has gone back to our team for review."
CASE_UNCONFIRMED = (
    "I could not confirm that your complaint was registered. Please send it again in a moment."
)
UNWELL = " If anyone feels unwell, please get medical help."
GIVE_UP = "I could not identify the order, so I have not registered a case. "


def rupees(amount_minor: int) -> str:
    return f"Rs. {amount_minor // 100:,}.{amount_minor % 100:02d}"


def describe_order(order: dict[str, Any]) -> str:
    """For example: QB-58213 from 26 Dec, 1:05 PM (Paneer Wrap, 2 x Peri Peri Fries)."""
    placed = datetime.fromisoformat(order["placed_at"])
    when = f"{placed.day} {placed:%b}, {placed.hour % 12 or 12}:{placed:%M %p}"
    items = ", ".join(
        f"{i['quantity']} x {i['name']}" if i["quantity"] > 1 else i["name"] for i in order["items"]
    )
    return f"{order['order_id']} from {when} ({items})"
