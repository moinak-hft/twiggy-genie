"""Order workflow shared by REST and MCP. All times are Unix seconds."""

import secrets
import time
from collections.abc import Callable
from contextlib import contextmanager
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .catalog import City, Profile
from .commerce import Cart, CartLimits, Commerce, blocked, destination, travel_minutes
from .store import Account, Order, Pending, digest

PREVIEW_TTL = 300
EXTRA_APPROVAL_ABOVE = 2000
STEP_SECONDS = 15
STAGES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
Identifier = Annotated[str, Field(min_length=1, max_length=128, strict=True)]


class Summary(Cart):
    city: City
    eta_minutes: int
    delivery_label: str | None = None


class Preview(Summary):
    confirmation_id: str
    expires_at: int
    requires_second_confirmation: bool


class PlaceInput(BaseModel, extra="forbid"):
    confirmation_id: Identifier
    second_confirmation_id: Identifier | None = None


class Receipt(Summary):
    order_id: str
    placed_at: int
    cancelled_at: int | None
    status: Literal[
        "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"
    ]


class Placement(Summary):
    status: Literal["PLACED", "REQUIRES_SECOND_CONFIRMATION"]
    order_id: str | None = None
    second_confirmation_id: str | None = None
    expires_at: int | None = None
    message: str


class OrderError(ValueError):
    """A short client-safe reason for rejecting an order operation."""


def receipt(order: Order, now: int) -> Receipt:
    # A simulated minute of delivery time is independent of this fast demo clock.
    step = max(0, now - order.placed_at) // STEP_SECONDS
    stage = STAGES[min(step, len(STAGES) - 1)]
    if order.cancelled_at is not None:
        stage = "CANCELLED"
    return Receipt(
        **order.summary,
        order_id=order.id,
        placed_at=order.placed_at,
        cancelled_at=order.cancelled_at,
        status=stage,
    )


class Orders:
    def __init__(self, commerce: Commerce, clock: Callable[[], float] = time.time):
        self.commerce = commerce
        self.store = commerce.store
        self.clock = clock

    @contextmanager
    def locked(self, uid: int):
        """Serialize changes before reading the preview, cart or order."""
        with self.store.session.begin() as session:
            if session.get_bind().dialect.name == "sqlite":
                # SQLite has no row-level FOR UPDATE. Reserve the writer first.
                session.execute(text("BEGIN IMMEDIATE"))
            user = session.get_one(Account, uid, with_for_update=True)
            now = int(self.clock())
            if user.expires_at <= now:
                raise OrderError("account_expired")
            yield session, user, now

    def summarize(self, user: Account) -> Summary:
        if not user.cart:
            raise OrderError("empty_cart")
        profile = Profile(**user.profile)
        limits = CartLimits.saved(user)
        catalog = self.commerce.catalog
        prep = 0
        restaurant = None
        for dish_id, qty in user.cart.items():
            dish = catalog.dishes.get(dish_id)
            if dish is None or type(qty) is not int or not 1 <= qty <= 100:
                raise OrderError("invalid_cart")
            if restaurant and restaurant.id != dish.restaurant_id:
                raise OrderError("different_restaurant")
            restaurant = catalog.restaurants[dish.restaurant_id]
            reason = blocked(profile, restaurant, dish) or limits.conflict(
                dish, profile, restaurant
            )
            if reason:
                raise OrderError(reason)
            prep = max(prep, dish.prep_minutes)
        cart = self.commerce.snapshot(user)
        if cart.total > limits.cap(profile):
            raise OrderError("over_budget")
        # One kitchen prepares dishes in parallel. One trip serves the whole cart.
        eta = prep + travel_minutes(restaurant, destination(profile))
        return Summary(
            **cart.model_dump(),
            city=profile.city,
            eta_minutes=eta,
            delivery_label=profile.address.label if profile.address else None,
        )

    def preview(self, uid: int) -> Preview:
        with self.locked(uid) as (session, user, now):
            summary = self.summarize(user)
            secret = secrets.token_urlsafe(32)
            expiry = min(now + PREVIEW_TTL, user.expires_at)
            session.merge(
                Pending(
                    user_id=uid,
                    confirmation_digest=digest(secret),
                    summary=summary.model_dump(),
                    expires_at=expiry,
                    second_digest=None,
                )
            )
            return Preview(
                **summary.model_dump(),
                confirmation_id=secret,
                expires_at=expiry,
                requires_second_confirmation=summary.total > EXTRA_APPROVAL_ABOVE,
            )

    def place(self, uid: int, request: PlaceInput) -> Placement:
        with self.locked(uid) as (session, user, now):
            pending = session.get(Pending, uid)
            if pending is None or not secrets.compare_digest(
                pending.confirmation_digest, digest(request.confirmation_id)
            ):
                raise OrderError("invalid_confirmation")
            if now >= pending.expires_at:
                raise OrderError("confirmation_expired")
            if user.version != pending.summary["version"]:
                raise OrderError("preview_changed")
            current = self.summarize(user).model_dump()
            if current != pending.summary:
                raise OrderError("preview_changed")

            if current["total"] > EXTRA_APPROVAL_ABOVE:
                if pending.second_digest is None:
                    # Never accept both approvals in one call. Keep the original expiry.
                    challenge = secrets.token_urlsafe(32)
                    pending.second_digest = digest(challenge)
                    return Placement(
                        **current,
                        status="REQUIRES_SECOND_CONFIRMATION",
                        second_confirmation_id=challenge,
                        expires_at=pending.expires_at,
                        message=f"Please confirm the full INR {current['total']} total again before placing.",
                    )
                if not request.second_confirmation_id or not secrets.compare_digest(
                    pending.second_digest, digest(request.second_confirmation_id)
                ):
                    raise OrderError("second_confirmation_required")

            order = Order(
                id=uuid4().hex,
                user_id=uid,
                cart_version=user.version,
                summary=current,
                placed_at=now,
            )
            session.add(order)
            session.delete(pending)
            user.clear_cart()
            # A normal exit commits all three changes. A failure rolls back all three.
            return Placement(
                **current, status="PLACED", order_id=order.id, message="Order placed."
            )

    @staticmethod
    def owned(session: Session, uid: int, order_id: str) -> Order:
        order = session.scalar(
            select(Order).where(Order.id == order_id, Order.user_id == uid)
        )
        if order is None:
            raise OrderError("order_not_found")
        return order

    def track(self, uid: int, order_id: str) -> Receipt:
        with self.store.session() as session:
            order = self.owned(session, uid, order_id)
            return receipt(order, int(self.clock()))

    def cancel(self, uid: int, order_id: str) -> Receipt:
        with self.locked(uid) as (session, _user, now):
            order = self.owned(session, uid, order_id)
            status = receipt(order, now).status
            if status in ("OUT_FOR_DELIVERY", "DELIVERED"):
                raise OrderError("too_late_to_cancel")
            if order.cancelled_at is None:
                order.cancelled_at = now
            return receipt(order, now)
