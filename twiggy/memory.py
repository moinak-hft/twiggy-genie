"""Compute the user's usual from delivered receipts. No free-form memory or embeddings."""

from collections import Counter

from sqlalchemy import select

from .catalog import Profile
from .commerce import CartLimits, blocked
from .orders import STAGES, STEP_SECONDS
from .store import Account, Order, PreferencesRecord

HISTORY_SIZE = 20


def usuals(service, uid, now):
    """Rank by distinct recent deliveries, with the newest receipt breaking ties."""
    with service.store.session() as db:
        user = db.get_one(Account, uid)
        profile = Profile(**user.profile)
        limits = CartLimits.saved(user)
        cart = service.snapshot(user)
        cutoff = user.settings.history_after if user.settings else 0
        receipts = db.scalars(
            select(Order.summary)
            .where(
                Order.user_id == uid,
                Order.cancelled_at.is_(None),
                Order.cart_version > cutoff,
                Order.placed_at <= int(now) - STEP_SECONDS * (len(STAGES) - 1),
            )
            .order_by(Order.cart_version.desc())
            .limit(HISTORY_SIZE)
        )
        counts = Counter()
        for receipt in receipts:
            counts.update(
                dict.fromkeys([line["dish_id"] for line in receipt["items"]], 1)
            )
    picks = []
    for did, frequency in counts.most_common():
        dish = service.catalog.dishes.get(did)
        if not dish or cart.total + dish.price > limits.cap(profile):
            continue
        restaurant = service.catalog.restaurants[dish.restaurant_id]
        if cart.restaurant_id and restaurant.id != cart.restaurant_id:
            continue
        if blocked(profile, restaurant, dish) or limits.conflict(
            dish, profile, restaurant
        ):
            continue
        picks.append(
            {
                "id": did,
                "name": dish.name,
                "price": dish.price,
                "restaurant_id": restaurant.id,
                "restaurant": restaurant.name,
                "frequency": frequency,
            }
        )
    return picks


def forget_history(service, uid):
    """Future orders can count. Leave financial records and active limits intact."""
    with service.store.session.begin() as db:
        user = db.get_one(Account, uid, with_for_update=True)
        if not user.settings:
            user.settings = PreferencesRecord()
        # Placing an order stores the pre-clear version and increments the account version.
        user.settings.history_after = user.version - 1
