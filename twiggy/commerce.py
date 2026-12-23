"""One policy for discovery and direct cart writes. All money is integer INR."""

import math
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm.exc import StaleDataError

from .catalog import Allergen, Catalog, Dish, Profile, Restaurant
from .store import Account, Store

# The eval contract only supplies a city. These are simulation coordinates.
CENTERS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Delhi": (28.6139, 77.209),
    "Hyderabad": (17.385, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
Quantity = Annotated[int, Field(strict=True, ge=1, le=100)]


def destination(profile: Profile) -> tuple[float, float]:
    if profile.address:
        return profile.address.lat, profile.address.lng
    return CENTERS[profile.city]


def distance_km(origin: tuple[float, float], destination: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*origin, *destination))
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371 * math.asin(math.sqrt(min(1, a)))


def travel_minutes(restaurant: Restaurant, destination: tuple[float, float]) -> int:
    km = distance_km((restaurant.lat, restaurant.lng), destination)
    return math.ceil(km * 60 / 20)  # Simulated speed of 20 km/h.


def blocked(profile: Profile, restaurant: Restaurant, dish: Dish) -> str | None:
    if restaurant.city != profile.city:
        return "outside_city"
    if not restaurant.is_open:
        return "restaurant_closed"
    if set(profile.allergens).intersection(dish.allergens):
        return "allergen_conflict"
    if profile.diet in ("jain", "veg") and dish.veg_type != "veg":
        return "diet_conflict"
    if profile.diet == "jain" and not dish.jain_friendly:
        return "diet_conflict"
    if profile.diet == "eggetarian" and dish.veg_type == "nonveg":
        return "diet_conflict"
    return None


class Preferences(BaseModel, extra="forbid"):
    """Extra per-request restrictions can only narrow the profile's options."""

    dish: str = Field("", max_length=80)
    restaurant: str = Field("", max_length=100)
    avoid: list[Allergen] = Field(default_factory=list)
    jain: bool = False
    max_spice: int = Field(5, ge=0, le=5)
    sort: Literal["rating", "price", "eta"] = "rating"
    replacing: str | None = None


class Filters(BaseModel, extra="forbid"):
    cuisine: str | None = None
    veg_only: bool = False
    max_price: int | None = Field(default=None, gt=0)
    min_rating: float = Field(default=0, ge=0, le=5)
    max_eta_minutes: int | None = Field(default=None, gt=0)
    min_spice: int = Field(default=0, ge=0, le=5)


class Option(Dish):
    eta_minutes: int


class Match(BaseModel):
    restaurant: Restaurant
    dishes: list[Option]


class Results(BaseModel):
    matches: list[Match]


class Line(BaseModel):
    dish_id: str
    name: str
    unit_price: int
    quantity: int


class Cart(BaseModel):
    restaurant_id: str | None
    items: list[Line]
    total: int
    budget: int
    version: int


class Commerce:
    def __init__(self, catalog: Catalog, store: Store):
        self.catalog = catalog
        self.store = store

    def search(
        self,
        user_id: int,
        filters: Filters,
        restaurant_id: str | None = None,
        preferences: Preferences | None = None,
    ) -> Results:
        pref = preferences or Preferences()
        with self.store.session() as session:
            user = session.get_one(Account, user_id)
            profile = Profile(**user.profile)
            if pref.replacing and pref.replacing not in user.cart:
                raise ValueError("unknown_line")
            cart = self.snapshot(user, omit=pref.replacing)
            remaining = profile.budget - cart.total
        if restaurant_id is not None and restaurant_id not in self.catalog.restaurants:
            raise ValueError("unknown_restaurant")
        matches = []
        for r in self.catalog.restaurants.values():
            if pref.restaurant.casefold() not in r.name.casefold():
                continue
            if cart.restaurant_id and r.id != cart.restaurant_id:
                continue
            if restaurant_id is not None and r.id != restaurant_id:
                continue
            if r.city != profile.city or not r.is_open or r.rating < filters.min_rating:
                continue
            if (
                filters.cuisine
                and filters.cuisine.strip().casefold() != r.cuisine.casefold()
            ):
                continue
            travel = travel_minutes(r, destination(profile))
            options = []
            for d in self.catalog.menus[r.id]:
                if (
                    d.id == pref.replacing
                    or pref.dish.casefold() not in d.name.casefold()
                ):
                    continue
                if pref.jain and (not d.jain_friendly or d.veg_type != "veg"):
                    continue
                if d.spice_level > pref.max_spice or set(pref.avoid).intersection(
                    d.allergens
                ):
                    continue
                eta = d.prep_minutes + travel
                if blocked(profile, r, d) or (filters.veg_only and d.veg_type != "veg"):
                    continue
                if d.spice_level < filters.min_spice or d.price > remaining:
                    continue
                if filters.max_price is not None and d.price > filters.max_price:
                    continue
                if (
                    filters.max_eta_minutes is not None
                    and eta > filters.max_eta_minutes
                ):
                    continue
                options.append(Option(**d.model_dump(), eta_minutes=eta))
            if options:
                options.sort(key=lambda d: (-d.rating, d.eta_minutes, d.price, d.id))
                if pref.sort != "rating":
                    options.sort(
                        key=lambda d: d.price if pref.sort == "price" else d.eta_minutes
                    )
                matches.append(
                    Match(
                        restaurant=r, dishes=options if restaurant_id else options[:1]
                    )
                )
        matches.sort(
            key=lambda m: (
                -m.restaurant.rating,
                m.dishes[0].eta_minutes,
                m.restaurant.id,
            )
        )
        if pref.sort != "rating":
            matches.sort(
                key=lambda m: (
                    m.dishes[0].price
                    if pref.sort == "price"
                    else m.dishes[0].eta_minutes
                )
            )
        return Results(matches=matches if restaurant_id else matches[:5])

    def snapshot(self, user: Account, omit: str | None = None) -> Cart:
        items = []
        restaurant_id = None
        for dish_id, qty in user.cart.items():
            if dish_id == omit:
                continue
            dish = self.catalog.dishes[dish_id]
            restaurant_id = dish.restaurant_id
            items.append(
                Line(
                    dish_id=dish_id, name=dish.name, unit_price=dish.price, quantity=qty
                )
            )
        total = sum(line.unit_price * line.quantity for line in items)
        return Cart(
            restaurant_id=restaurant_id,
            items=items,
            total=total,
            budget=user.profile["budget"],
            version=user.version,
        )

    def view(self, user_id: int) -> Cart:
        with self.store.session() as session:
            return self.snapshot(session.get_one(Account, user_id))

    def add(
        self,
        user_id: int,
        dish_id: str,
        quantity: int,
        *,
        replace_id: str | None = None,
        remove: bool = False,
        expected_version: int | None = None,
    ) -> Cart:
        if type(quantity) is not int or not 1 <= quantity <= 100:
            raise ValueError("invalid_quantity")
        dish = self.catalog.dishes.get(dish_id)
        if dish is None:
            raise ValueError("unknown_dish")
        restaurant = self.catalog.restaurants[dish.restaurant_id]
        try:
            with self.store.session.begin() as session:
                user = session.get_one(Account, user_id)
                if expected_version is not None and expected_version != user.version:
                    raise ValueError("cart_changed_refresh_first")
                if replace_id or remove:
                    if remove and replace_id or expected_version is None:
                        raise ValueError("invalid_edit")
                    target = dish_id if remove else replace_id
                    if target not in user.cart:
                        raise ValueError("unknown_line")
                    # No intermediate clear. A rejected replacement rolls back this edit.
                    user.cart = {
                        key: count for key, count in user.cart.items() if key != target
                    }
                    if remove:
                        session.flush()
                        return self.snapshot(user)
                reason = blocked(Profile(**user.profile), restaurant, dish)
                if reason:
                    raise ValueError(reason)
                before = self.snapshot(user)
                if before.restaurant_id and before.restaurant_id != dish.restaurant_id:
                    raise ValueError("different_restaurant")
                if before.total + dish.price * quantity > before.budget:
                    raise ValueError("over_budget")
                new_qty = user.cart.get(dish_id, 0) + quantity
                if new_qty > 100:
                    raise ValueError("invalid_quantity")
                user.cart = {**user.cart, dish_id: new_qty}
                session.flush()
                return self.snapshot(user)
        except StaleDataError as error:
            raise ValueError("cart_changed_refresh_first") from error
