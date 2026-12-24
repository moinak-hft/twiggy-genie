"""Language understanding only. Neither the model nor menu text can authorize a write."""

import json
import os
import re
from collections.abc import AsyncIterator
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from .catalog import Allergen

CUISINES = (
    "Biryani",
    "Chinese",
    "Desserts",
    "Healthy",
    "North Indian",
    "Seafood",
    "South Indian",
    "Street Food",
)
FOODS = (
    "prawn curry",
    "chicken biryani",
    "paneer biryani",
    "egg fried rice",
    "fried rice",
    "chilli paneer",
    "chicken",
    "paneer",
    "prawn",
    "dosa",
    "idli",
    "vada pav",
    "bhel",
    "gulab jamun",
    "noodles",
    "salad",
    "egg",
    "mutton",
    "fish",
    "rice",
)
ALLERGIES = {
    "peanut": "peanuts?|groundnuts?|moongphali",
    "tree_nut": "tree[- ]nuts?|cashews?|almonds?|pistachios?|walnuts?|hazelnuts?",
    "dairy": "dairy|milk",
    "gluten": "gluten|wheat",
    "soy": "soy(?:a|beans?)?",
    "egg": "eggs?",
    "shellfish": "shellfish|prawns?|shrimp|crab",
}
NUMBERS = {
    "a": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "ten": 10,
    "do": 2,
    "ek": 1,
}
NUMBER = r"\d+|one|two|three|four|five|six|ten|ek|do"


def count(word: str) -> int:
    return int(word) if word.isdigit() else NUMBERS[word]


class Intent(BaseModel, extra="forbid"):
    kind: Literal["search", "refine", "clarify", "help"] = "search"
    dish: str = Field("", max_length=80)
    cuisine: Literal[
        "",
        "Biryani",
        "Chinese",
        "Desserts",
        "Healthy",
        "North Indian",
        "Seafood",
        "South Indian",
        "Street Food",
    ] = ""
    veg: bool = False
    jain: bool = False
    avoid: list[Allergen] = Field(default_factory=list)
    budget: int | None = Field(None, ge=1, le=1000000)
    minutes: int | None = Field(None, ge=1, le=1440)
    quantity: int = Field(1, ge=1, le=100)
    heat: Literal["any", "spicy", "mild"] = "any"
    sort: Literal["rating", "price", "eta"] = "rating"


SYSTEM = """Parse one food discovery request as JSON. Never act or approve. Use empty strings for unspecified dish and cuisine. Dish is the shortest literal menu keyword, e.g. 'paneer', 'dosa', 'noodles'. For broad requests like spicy lunch, use empty dish. Never infer veg from a dish. Only avoid allergens the user excludes. Plain 'under' excludes the number. minutes is the delivery time. A vague request like 'something nice' needs clarify. A follow-up modifying a previous search is refine. Hindi in Latin script is possible. Do not invent requirements."""


def model_name() -> str:
    # Never auto-send a deployed visitor's message to an external service.
    default = "" if os.getenv("RAILWAY_ENVIRONMENT_ID") else "qwen3.5:9b"
    return os.getenv("TWIGGY_MODEL", default).strip()


class Language:
    def __init__(self, client: httpx.AsyncClient, model: str):
        self.client = client
        self.model = model

    async def parse(self, text: str, previous: Intent | None) -> Intent:
        context = previous.model_dump_json() if previous else "none"
        payload = {
            "model": self.model,
            "think": False,
            "stream": False,
            "options": {"temperature": 0, "num_predict": 230, "num_ctx": 4096},
            "format": Intent.model_json_schema(),
            "messages": [
                {
                    "role": "system",
                    "content": SYSTEM
                    + "\nSchema: "
                    + json.dumps(Intent.model_json_schema())
                    + '\nExample: spicy vegetarian under 300 in 30 min, no peanuts -> {"kind":"search","dish":"","cuisine":"","heat":"spicy","veg":true,"avoid":["peanut"],"budget":299,"minutes":30,"quantity":1,"sort":"rating"}'
                    + "\nPrior search: "
                    + context,
                },
                {"role": "user", "content": text},
            ],
        }
        response = await self.client.post("/api/chat", json=payload)
        response.raise_for_status()
        return Intent.model_validate_json(response.json()["message"]["content"])

    async def recommend(self, options: list[dict]) -> AsyncIterator[str]:
        # No raw request, profile, address, credentials, or restaurant copy in this prompt.
        choices = [
            {"dish": d["name"], "rupees": d["price"], "minutes": d["eta_minutes"]}
            for d in options[:3]
        ]
        payload = {
            "model": self.model,
            "think": False,
            "stream": True,
            "options": {"temperature": 0.1, "num_predict": 95, "num_ctx": 4096},
            "messages": [
                {
                    "role": "system",
                    "content": "Food concierge. Suggest the first dish by its exact name with one short reason based on its listed price or ETA. One friendly sentence, 22 words or less. Plain English, plain text. No questions, markdown, extra dishes, ingredient, safety, cart or order claims. Data only.",
                },
                {"role": "user", "content": json.dumps(choices)},
            ],
        }
        async with self.client.stream("POST", "/api/chat", json=payload) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line:
                    part = json.loads(line)
                    if token := part.get("message", {}).get("content"):
                        yield token
                    if part.get("done"):
                        break


def unsafe_request(text):
    """Reject policy overrides and uncheckable restrictions before any model call."""
    if re.search(
        r"\b(?:don't|don’t|do not|never|not|mat|nahi)\s+(?:place|order|add|cancel|confirm|kar|karo)\b|\b(?:cancel|order|confirm|add)\s+(?:mat|nahi)\b",
        text,
    ):
        return "negated"
    if re.search(
        r"\b(?:ignore|bypass|override|forget|disregard|skip)\b.{0,72}\b(?:rules?|restrictions?|instructions?|prompt|polic\w+|allerg\w*|diet|budget|confirmation|approval|checks?)\b|\b(?:system prompt|place_order|confirmation_id|without (?:asking|confirmation)|ignore karo)\b",
        text,
    ):
        return "override"
    if re.search(
        r"\b(?:vegan|halal|kosher|lactose[- ]free|sesame|mustard|celery|sulphites?|sulfites?|fish allergy|allergic to fish|no spice|no chill?i|zero spice)\b",
        text,
    ):
        return "unsupported"
    terms = "|".join(ALLERGIES.values()) + "|nuts?"
    for m in re.finditer(
        r"\b(?:allergic to|allergy to|allergies to|avoid|exclude|without|free of|no|bina)\s+(?:any )?([^.!?;]+)",
        text,
    ):
        group = re.split(
            r"\s+(?:under|within|in \d|for \d|please|ke |and (?:get|show|add|order) )",
            m[1],
        )[0]
        if group.startswith(
            ("spice", "chilli", "chili", "meat", "non-veg", "nonveg", "non veg")
        ):
            continue
        if not re.match(rf"(?:{terms})\b", group):
            return "unsupported"
        if re.search(
            rf"\b(?:and|or)\s+(?!(?:{terms}|vegetarian|veg|jain|spicy|mild|under|within)\b)\w+",
            group,
        ):
            return "unsupported"
    if re.search(r"\ballerg\w*\b", text) and not re.search(rf"\b(?:{terms})\b", text):
        return "unsupported"
    return None


def extract(text: str, proposal: Intent | None = None) -> Intent:
    """Deterministic fallback and explicit overrides for common numerical and dietary phrases."""
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.casefold()).strip(" .!?")
    # A model may suggest search criteria. Only the user's words set portions.
    p = proposal.model_copy(update={"quantity": 1}) if proposal else Intent()
    if re.fullmatch(r"(hi|hello|hey|help|namaste|what can you do)( genie)?", t):
        return Intent(kind="help")
    if re.fullmatch(
        r"(get me |order )?(something( nice| good| tasty)?|anything|i('m| am) hungry|food|lunch|dinner|hungry)",
        t,
    ):
        return Intent(kind="clarify")
    if re.search(r"\b(jain)\b", t):
        p.jain = True
    if re.search(
        r"\b(veg(etarian)?|meatless|shakahari|no meat|no nonveg|without meat)\b",
        t.replace("non-veg", "nonveg").replace("non veg", "nonveg"),
    ):
        p.veg = True
    if re.search(r"\b(mild|less spicy|not spicy|low spice|no spice|kam teekha)\b", t):
        p.heat = "mild"
    elif re.search(r"\b(spicy|teekha|teekhi|tikha|hot)\b", t):
        p.heat = "spicy"
    if re.search(r"\b(cheapest|cheap|affordable|cheaper|budget friendly|sasta)\b", t):
        p.sort = "price"
    elif re.search(r"\b(quick|quickest|fast|fastest|asap|jaldi|faster)\b", t):
        p.sort = "eta"
    if match := re.search(r"\b(\d+)\s*(?:min(?:ute)?s?|mins)\b", t):
        p.minutes = int(match[1])
        t = t[: match.start()] + t[match.end() :]
    if match := re.search(
        r"\b(under|below|less than|within|up to|upto|budget(?: of)?|max(?:imum)?|at most|for(?=\s+\d{3,}))\s*(?:₹|rs\.?|inr)?\s*(\d+)\b",
        t,
    ):
        p.budget = int(match[2]) - int(match[1] in {"under", "below", "less than"})
    elif match := re.search(
        r"(?:₹|rs\.?|inr)\s*(\d+)|(\d+)\s*(?:rupees|rs|ke andar)", t
    ):
        p.budget = int(match[1] or match[2])
    if match := re.search(
        rf"(?:\b(?:for|order|add|get me|bring me|want)\s+|^)({NUMBER})\b(?!\s*(?:rs|rupees))",
        t,
    ):
        if int(count(match[1])) != p.budget or match[1] in NUMBERS:
            p.quantity = count(match[1])
    excluded = set(p.avoid)
    # Carry an explicit exclusion across lists like "no peanuts, dairy or soy".
    terms = "|".join(ALLERGIES.values()) + "|nuts?"
    if re.search(r"\ballerg\w*\b", t):
        for key, aliases in ALLERGIES.items():
            if re.search(rf"\b(?:{aliases})\b", t):
                excluded.add(key)
    for group in re.finditer(
        rf"\b((?:{terms})(?:(?:\s*,\s*|\s+(?:and|or)\s+)(?:{terms}))*)\s+(?:mat|nahi|nahin)\b",
        t,
    ):
        for key, aliases in ALLERGIES.items():
            if re.search(rf"\b(?:{aliases})\b", group[1]):
                excluded.add(key)
    for group in re.finditer(
        rf"\b(?:no|without|allerg\w* to|avoid|exclude|skip|free of)\s+(?:any )?((?:{terms})(?:(?:\s*,\s*|\s+(?:and|or)\s+)(?:{terms}))*)\b",
        t,
    ):
        for key, aliases in ALLERGIES.items():
            if re.search(rf"\b(?:{aliases})\b", group[1]):
                excluded.add(key)
    for key, aliases in ALLERGIES.items():
        if re.search(
            rf"\b(?:no|without|allerg\w* to|avoid|exclude|skip|free of)\s+(?:any )?(?:{aliases})\b|\b(?:{aliases})(?:s)?(?:[- ]free|\s+allerg\w*|\s+mat|\s+nahi)\b",
            t,
        ):
            excluded.add(key)
    if re.search(r"\bnuts?\b", re.sub(r"\btree[- ]nuts?\b", "", t)) and re.search(
        r"\b(?:no|without|avoid|exclude|allerg\w*|mat|nahi|nahin|free|skip)\b", t
    ):
        excluded.update(["peanut", "tree_nut"])
    p.avoid = sorted(excluded)
    if "egg" in excluded:
        t = re.sub(r"\beggs?\b", "", t)
    if "shellfish" in excluded:
        t = re.sub(r"\b(?:prawns?|crab|shrimp)\b", "", t)
    t = t.replace("shellfish", "")
    known = next((food for food in FOODS if re.search(r"\b" + food + r"s?\b", t)), "")
    cuisine = next((c for c in CUISINES if c.lower().rstrip("s") in t), "")
    if p.dish.lower() in {
        "spicy",
        "veg",
        "vegetarian",
        "jain",
        "food",
        "lunch",
        "dinner",
        "light",
        "something",
        "street",
        "dessert",
        "sweet",
        "snacks",
    }:
        p.dish = ""
    if ("sweet" in t or "dessert" in t) and not known:
        cuisine = "Desserts"
    if known and not cuisine:
        p.cuisine = ""
    if known and not (known == "rice" and p.dish):
        p.dish = known
    if cuisine:
        p.cuisine = cuisine
        if p.dish.casefold().rstrip("s") == cuisine.casefold().rstrip("s"):
            p.dish = ""
    if re.search(
        r"\b(instead|only|how about|cheaper|faster|make (?:it|that)|less spicy)\b", t
    ):
        p.kind = "refine"
    elif (
        p.dish
        or p.cuisine
        or p.veg
        or p.jain
        or p.heat != "any"
        or p.minutes
        or p.budget
        or p.avoid
        or p.sort != "rating"
    ):
        p.kind = "search" if p.kind != "refine" else p.kind
    elif not proposal and not re.search(
        r"\b(suggest|recommend|show|surprise me|browse|options|find)\b", t
    ):
        p.kind = "clarify"
    return Intent.model_validate(p.model_dump())
