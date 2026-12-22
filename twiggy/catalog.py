"""Read the pinned competition archive without extracting untrusted files."""

import hashlib
import json
from pathlib import Path
from typing import Literal
from urllib.request import urlopen
from zipfile import ZipFile

from pydantic import BaseModel, Field, field_validator

ARCHIVE = Path(__file__).resolve().parents[1] / "twiggy_genie_v1.zip"
URL = "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip"
DIGEST = "c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f"
Allergen = Literal["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"]
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
City = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]


class Address(BaseModel, extra="forbid", str_strip_whitespace=True):
    label: str = Field(min_length=2, max_length=160)
    lat: float = Field(ge=-90, le=90, strict=True, allow_inf_nan=False)
    lng: float = Field(ge=-180, le=180, strict=True, allow_inf_nan=False)


class Profile(BaseModel, extra="forbid"):
    diet: Diet
    allergens: list[Allergen]
    city: City
    budget: int = Field(default=500, gt=0, strict=True)
    address: Address | None = None

    @field_validator("allergens", mode="before")
    @classmethod
    def normalize(cls, values):
        aliases = {
            "peanuts": "peanut",
            "tree_nuts": "tree_nut",
            "eggs": "egg",
            "milk": "dairy",
            "soya": "soy",
        }
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ValueError("Provide a list of allergen names")
        keys = [v.strip().lower().replace(" ", "_").replace("-", "_") for v in values]
        return sorted({aliases.get(k, k) for k in keys})

    @field_validator("city", mode="before")
    @classmethod
    def city_name(cls, value):
        return value.strip().title() if isinstance(value, str) else value


class Restaurant(BaseModel):
    # Allowlist fields. No raw description reaches a model, tool or client.
    id: str
    name: str
    city: City
    cuisine: str
    lat: float
    lng: float
    rating: float
    is_open: bool


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)  # v1 includes 430 level-zero dishes.
    allergens: list[Allergen]
    price: int = Field(gt=0)
    prep_minutes: int = Field(ge=0)
    rating: float


def verify(data: bytes):
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("Unexpected archive checksum. Check the original v1 ZIP.")


class Catalog:
    def __init__(self):
        if not ARCHIVE.exists():
            raise FileNotFoundError("Run uv run python -m twiggy.catalog first")
        verify(ARCHIVE.read_bytes())
        with ZipFile(ARCHIVE) as archive:

            def rows(name):
                return json.loads(archive.read(f"twiggy_genie_v1/{name}.json"))

            self.restaurants = {r["id"]: Restaurant(**r) for r in rows("restaurants")}
            self.dishes = {d["id"]: Dish(**d) for d in rows("dishes")}
        self.menus = {rid: [] for rid in self.restaurants}
        for dish in self.dishes.values():
            self.menus[dish.restaurant_id].append(dish)
        if (
            len(self.menus) != 120
            or len(self.dishes) != 3000
            or any(len(m) != 25 for m in self.menus.values())
        ):
            raise ValueError("Incomplete catalogue")


if __name__ == "__main__":
    if not ARCHIVE.exists():
        with urlopen(URL, timeout=30) as response:
            data = response.read(2_000_000)
        verify(data)
        ARCHIVE.write_bytes(data)
    catalog = Catalog()
    with ZipFile(ARCHIVE) as archive:
        intents = json.loads(archive.read("twiggy_genie_v1/intents.json"))
    print(
        f"{len(catalog.restaurants)} restaurants, {len(catalog.dishes)} dishes, {len(intents)} intents"
    )
