"""Email/password access and delivery preferences. One active session per account."""

import secrets
import threading
import time
from collections import deque

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .catalog import Address, Profile
from .commerce import CENTERS, Commerce, blocked, destination, distance_km
from .store import Account, Login, digest

SESSION_SECONDS = 86400
COOKIE = "twiggy_session"
hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
dummy_hash = hasher.hash(secrets.token_urlsafe(32))


class Credentials(BaseModel, extra="forbid"):
    email: EmailStr
    password: SecretStr = Field(min_length=12, max_length=128)


class DeliveryProfile(Profile):
    address: Address


class Signup(Credentials):
    profile: DeliveryProfile


def check_pin(profile: Profile):
    if distance_km(CENTERS[profile.city], destination(profile)) > 60:
        raise HTTPException(
            422, "Choose a delivery pin within 60 km of the selected city."
        )


class RateLimit:
    """Small single-worker burst limit. Replace at the gateway when scaling out."""

    def __init__(self, limit: int):
        self.limit = limit
        self.hits = {}
        self.lock = threading.Lock()

    def __call__(self, request: Request):
        key = request.client.host if request.client else "unknown"
        now = time.monotonic()
        with self.lock:
            if len(self.hits) >= 4096:
                self.hits = {k: v for k, v in self.hits.items() if v[-1] > now - 60}
                if key not in self.hits and len(self.hits) >= 4096:
                    raise HTTPException(429, "Try again in a minute.")
            hits = self.hits.setdefault(key, deque())
            while hits and hits[0] <= now - 60:
                hits.popleft()
            if len(hits) >= self.limit:
                raise HTTPException(
                    429, "Try again in a minute.", headers={"Retry-After": "60"}
                )
            hits.append(now)


def credential(request: Request) -> str:
    authorization = request.headers.get("authorization")
    if authorization is not None:
        return authorization
    # Only our same-origin JS sets this header. Do not enable wildcard CORS.
    if request.headers.get("x-twiggy-client") == "web":
        return "Bearer " + request.cookies.get(COOKIE, "")
    return ""


def result(request: Request, response: Response, token: str):
    if request.headers.get("x-twiggy-client") == "web":
        local = request.url.hostname in {"localhost", "127.0.0.1", "::1"}
        response.set_cookie(
            COOKIE,
            token,
            max_age=SESSION_SECONDS,
            httponly=True,
            secure=not local or request.url.scheme == "https",
            samesite="strict",
            path="/api",
        )
        return {"authenticated": True}
    return {"token": token}


def account_routes(service: Commerce, current_user) -> APIRouter:
    router = APIRouter(prefix="/api")
    store = service.store
    throttle = RateLimit(12)
    identity = Depends(current_user)

    @router.post("/auth/guest", dependencies=[Depends(RateLimit(30))])
    def guest(body: DeliveryProfile, request: Request, response: Response):
        check_pin(body)
        if request.headers.get("x-twiggy-client") != "web":
            raise HTTPException(400, "Use the web client.")
        if store.authenticate(credential(request)) is not None:
            raise HTTPException(409, "Sign out before trying a guest session.")
        return result(request, response, store.issue(body))

    @router.post("/auth/signup", status_code=201, dependencies=[Depends(throttle)])
    def signup(body: Signup, request: Request, response: Response):
        check_pin(body.profile)
        encoded = hasher.hash(body.password.get_secret_value())
        token = secrets.token_urlsafe(32)
        try:
            with store.session.begin() as session:
                account = Account(
                    token_digest=digest(token),
                    expires_at=int(time.time()) + SESSION_SECONDS,
                    profile=body.profile.model_dump(),
                )
                session.add(account)
                session.flush()
                session.add(
                    Login(
                        user_id=account.id,
                        email=body.email.casefold(),
                        password_hash=encoded,
                    )
                )
        except IntegrityError as exc:
            raise HTTPException(409, "Unable to register this email.") from exc
        return result(request, response, token)

    @router.post("/auth/login", dependencies=[Depends(throttle)])
    def login(body: Credentials, request: Request, response: Response):
        with store.session.begin() as session:
            record = session.scalar(
                select(Login).where(Login.email == body.email.casefold())
            )
            try:
                hasher.verify(
                    record.password_hash if record else dummy_hash,
                    body.password.get_secret_value(),
                )
            except VerifyMismatchError as exc:
                raise HTTPException(401, "Incorrect email or password.") from exc
            if record is None:
                raise HTTPException(401, "Incorrect email or password.")
            account = session.get_one(Account, record.user_id, with_for_update=True)
            token = secrets.token_urlsafe(32)
            account.token_digest = digest(token)
            account.expires_at = int(time.time()) + SESSION_SECONDS
        return result(request, response, token)

    @router.post("/auth/logout")
    def logout(request: Request, response: Response, uid: int = identity):
        with store.session.begin() as session:
            account = session.get_one(Account, uid, with_for_update=True)
            if account.token_digest == digest(credential(request).partition(" ")[2]):
                account.expires_at = 0
        response.delete_cookie(COOKIE, path="/api")
        return {"authenticated": False}

    @router.get("/profile")
    def profile(uid: int = identity) -> Profile:
        with store.session() as session:
            return Profile(**session.get_one(Account, uid).profile)

    @router.put("/profile")
    def replace_profile(body: DeliveryProfile, uid: int = identity) -> DeliveryProfile:
        check_pin(body)
        with store.session.begin() as session:
            user = session.get_one(Account, uid, with_for_update=True)
            for did in user.cart:
                dish = service.catalog.dishes[did]
                if blocked(body, service.catalog.restaurants[dish.restaurant_id], dish):
                    raise HTTPException(
                        409, "Clear the incompatible cart before saving."
                    )
            if service.snapshot(user).total > body.budget:
                raise HTTPException(
                    409, "Clear the cart before reducing the budget below its total."
                )
            user.profile = body.model_dump()
        return body

    @router.delete("/cart")
    def clear(uid: int = identity):
        with store.session.begin() as session:
            session.get_one(Account, uid, with_for_update=True).clear_cart()
        return service.view(uid)

    return router
