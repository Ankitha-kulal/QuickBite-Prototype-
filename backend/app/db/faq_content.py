"""Placeholder FAQ and policy text for local development. These are not real policies."""

from typing import NamedTuple


class FaqSeed(NamedTuple):
    slug: str
    title: str
    category: str
    chunks: tuple[str, ...]


FAQS: tuple[FaqSeed, ...] = (
    FaqSeed(
        "refund-policy",
        "Refund policy",
        "refunds",
        (
            "Refunds can be requested for missing items, wrong items, damaged food and quality "
            "problems. Every request is reviewed before a refund is approved.",
            "Approved refunds go back to the original payment method. They usually appear within "
            "5 to 7 business days of approval.",
            "A refund for part of an order is limited to the price paid for the affected items. "
            "The same item in the same order cannot be refunded twice.",
        ),
    ),
    FaqSeed(
        "delivery-times",
        "Delivery times",
        "delivery",
        (
            "Most app orders arrive within 30 to 45 minutes. The estimated arrival time for your "
            "order is shown in order tracking and can change with traffic, weather and kitchen "
            "load.",
            "If your order is past its estimated arrival time, check tracking for the latest "
            "status. If the status has not moved, support can follow up with the store.",
        ),
    ),
    FaqSeed(
        "missing-items",
        "Missing items",
        "order-problems",
        (
            "If something is missing from your order, report it within 24 hours of delivery. Tell "
            "us the order and which items did not arrive.",
            "Check every bag first, because large orders can be packed separately. After review, "
            "the price of a missing item can be refunded.",
        ),
    ),
    FaqSeed(
        "cold-food",
        "Cold food",
        "order-problems",
        (
            "If your food arrived cold, report it within 2 hours of delivery. A photo of the food "
            "and its packaging helps the review.",
            "Cold food reports are reviewed case by case. The outcome can be a full or partial "
            "refund for the affected items, and is not automatic.",
        ),
    ),
    FaqSeed(
        "kiosk-orders",
        "Kiosk orders",
        "kiosk",
        (
            "Orders placed at an in-store kiosk are not automatically linked to your app account, "
            "so they do not appear in your order history.",
            "To get help with a kiosk order, share the receipt number and the name of the store. "
            "Keep your receipt until any problem is resolved.",
        ),
    ),
    FaqSeed(
        "cancellation",
        "Cancellation",
        "orders",
        (
            "An order can be cancelled for a full refund until the kitchen starts preparing it. "
            "Contact support as soon as possible if you want to cancel.",
            "Once preparation has started or the order is out for delivery, it cannot normally be "
            "cancelled. If something is wrong on arrival, report it as an order problem.",
        ),
    ),
    FaqSeed(
        "food-safety",
        "Food safety",
        "food-safety",
        (
            "If you feel ill, have an allergic reaction or find a foreign object in your food, "
            "stop eating and get medical help if symptoms are serious. These reports go to a human "
            "support agent.",
            "Keep the food, packaging and receipt if it is safe to do so. Our kitchens handle "
            "common allergens, so no item can be guaranteed allergen-free.",
        ),
    ),
)
