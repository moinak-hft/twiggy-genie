"""Conservative shortcuts for unambiguous requests. No writes or access to eval cases."""

import re

from .intent import ALLERGIES, FOODS, Intent


def separate_kitchen(text, restaurants):
    """A word in a restaurant name need not describe its cuisine or the dish."""
    for restaurant in restaurants:
        match = re.search(r"\b" + re.escape(restaurant.name.casefold()) + r"\b", text)
        if match:
            return text[: match.start()] + "kitchen" + text[
                match.end() :
            ], restaurant.name
    named = re.match(r"(?:please )?(?:order|get me food) from ([^,]+)", text)
    if named:
        return text[: named.start(1)] + "kitchen" + text[named.end(1) :], named[1][:100]
    return text, ""


def conflict_in_request(text, excluded):
    """Catch direct ingredient requests, without matching exclusions like 'no egg'."""
    match = re.fullmatch(
        r"(?:(?:please )?(?:order|add|show me|get me|i want|i'd like) )?"
        r"(?:a |some |an )?(eggs?|prawns?|shrimp|peanuts?|cashews?)"
        r"(?: (?:fried rice|rice|curry|noodles|biryani|salad|toast|dosa))?(?: please)?",
        text,
    )
    if match:
        return next(
            (key for key in sorted(excluded) if re.fullmatch(ALLERGIES[key], match[1])),
            None,
        )
    return None


def resolved(text: str, wish: Intent) -> bool:
    """Skip model parsing only for familiar requests with no unexplained terms."""
    if re.fullmatch(
        r"(?:please )?(?:order|get me food) from kitchen(?:,? (?:whatever they recommend|please))?",
        text,
    ):
        return True
    if wish.kind != "search" or not (wish.dish or wish.cuisine or wish.heat != "any"):
        return False
    # Unknown modifiers such as "crispy" or "light" still go through the model.
    rest = re.sub(
        r"\b(?:" + "|".join((*FOODS, *ALLERGIES.values())) + r")s?\b", " ", text
    )
    rest = re.sub(
        r"\b(?:order|a|the|me|some|show|find|want|i|am|that|arrives?|in|under|within|minutes?|rupees|veg|vegetarian|jain|spicy|food|something|mild|no|without|allergic to|free|chinese|desserts?|please|for|office|and)\b",
        " ",
        rest,
    )
    for value in (
        wish.quantity,
        wish.minutes,
        wish.budget,
        (wish.budget + 1 if wish.budget else None),
    ):
        if value:
            rest = re.sub(rf"\b{value}\b", " ", rest)
    if wish.quantity > 1:
        rest = re.sub(r"\b(?:two|three|four|five|six|ten)\b", " ", rest)
    return not rest.strip(" ,₹.-")
