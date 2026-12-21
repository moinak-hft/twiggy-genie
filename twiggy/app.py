"""HTTP entry point with a shared domain service for REST and MCP."""

import os
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

from .catalog import Catalog, Profile
from .commerce import Cart, Commerce, Filters, Quantity, Results
from .store import Base, Store


class BearerGate:
    """Authenticate discovery, initialization and tool requests before SDK dispatch."""

    def __init__(self, app, store: Store):
        self.app, self.store = app, store

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            auth = Headers(scope=scope).get("authorization", "")
            uid = await run_in_threadpool(self.store.authenticate, auth)
            if uid is None:
                error = JSONResponse(
                    {"detail": "Unauthorized"},
                    401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
                return await error(scope, receive, send)
            scope.setdefault("state", {})["uid"] = uid
        await self.app(scope, receive, send)


class Add(BaseModel, extra="forbid"):
    dish_id: str
    quantity: Quantity = 1


def create_app(database_url: str | None = None):
    store = Store(database_url or os.getenv("DATABASE_URL", "sqlite:///./twiggy.db"))
    service = Commerce(Catalog(), store)
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    origins = ["http://" + host for host in hosts]
    if public_host := os.getenv("PUBLIC_HOST"):
        hosts.append(public_host)
        origins.append("https://" + public_host)
    mcp = FastMCP(
        "Twiggy Genie",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=hosts, allowed_origins=origins
        ),
    )

    @mcp.tool()
    async def search_restaurants(
        ctx: Context,
        cuisine: str | None = None,
        veg_only: bool = False,
        max_price: int | None = None,
        min_rating: float = 0,
        max_eta_minutes: int | None = None,
        min_spice: int = 0,
    ) -> Results:
        """Top five open restaurants with one eligible dish each. Prices in INR, limits inclusive, rating for restaurant."""
        filters = Filters(
            cuisine=cuisine,
            veg_only=veg_only,
            max_price=max_price,
            min_rating=min_rating,
            max_eta_minutes=max_eta_minutes,
            min_spice=min_spice,
        )
        return await run_in_threadpool(
            service.search, ctx.request_context.request.state.uid, filters
        )

    @mcp.tool()
    async def get_menu(ctx: Context, restaurant_id: str) -> Results:
        """Eligible menu within the remaining budget for one restaurant, e.g. R001."""
        return await run_in_threadpool(
            service.search,
            ctx.request_context.request.state.uid,
            Filters(),
            restaurant_id,
        )

    @mcp.tool()
    async def add_to_cart(ctx: Context, dish_id: str, quantity: Quantity = 1) -> Cart:
        """Increment a dish by quantity after server checks. Does not place an order."""
        return await run_in_threadpool(
            service.add, ctx.request_context.request.state.uid, dish_id, quantity
        )

    @mcp.tool()
    async def view_cart(ctx: Context) -> Cart:
        """Read the current user's cart, budget, total and version."""
        return await run_in_threadpool(
            service.view, ctx.request_context.request.state.uid
        )

    transport = mcp.streamable_http_app()
    transport.add_middleware(BearerGate, store=store)

    @asynccontextmanager
    async def lifespan(app):
        Base.metadata.create_all(store.engine)
        try:
            async with mcp.session_manager.run():
                yield
        finally:
            store.engine.dispose()

    app = FastAPI(title="Twiggy Commerce", lifespan=lifespan)

    def current_user(authorization: str = Header(default="")) -> int:
        uid = store.authenticate(authorization)
        if uid is None:
            raise HTTPException(
                401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"}
            )
        return uid

    @app.get("/health")
    def health():
        return {
            "restaurants": len(service.catalog.restaurants),
            "dishes": len(service.catalog.dishes),
        }

    @app.post("/api/eval/token")
    def issue(profile: Profile):
        return {"token": store.issue(profile)}

    @app.get("/api/restaurants")
    def restaurants(
        filters: Annotated[Filters, Depends()], uid: int = Depends(current_user)
    ) -> Results:
        return service.search(uid, filters)

    @app.get("/api/restaurants/{restaurant_id}/menu")
    def menu(restaurant_id: str, uid: int = Depends(current_user)) -> Results:
        try:
            return service.search(uid, Filters(), restaurant_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/cart")
    def cart(uid: int = Depends(current_user)) -> Cart:
        return service.view(uid)

    @app.post("/api/cart")
    def add(item: Add, uid: int = Depends(current_user)) -> Cart:
        try:
            return service.add(uid, item.dish_id, item.quantity)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    # Last mount preserves the SDK's exact /mcp path (no trailing-slash redirect).
    app.mount("/", transport)
    return app
