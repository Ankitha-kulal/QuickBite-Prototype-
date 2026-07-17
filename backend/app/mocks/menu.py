"""Menu of the mock orders service. Prices are integer paise."""

MENU: dict[str, int] = {
    "Paneer Wrap": 18900,
    "Peri Peri Fries": 9900,
    "Coke (300 ml)": 6000,
    "Chicken Biryani": 32900,
    "Classic Veg Burger": 22900,
    "Masala Fries": 11900,
    "Family Feast Meal": 124900,
}

_BY_FOLDED_NAME = {name.casefold(): name for name in MENU}


def canonical_name(name: str) -> str | None:
    """The menu spelling of `name` (case-insensitive exact match), or None."""
    return _BY_FOLDED_NAME.get(" ".join(name.split()).casefold())
