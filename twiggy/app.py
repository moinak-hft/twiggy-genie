"""HTTP entry point with a shared domain service for REST and MCP."""

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm.exc import StaleDataError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

from .auth import RateLimit, account_routes, check_pin, credential
from .catalog import Catalog, Profile
from .chat import chat_routes
from .commerce import (
    CENTERS,
    Cart,
    CartLimits,
    Commerce,
    Filters,
    Preferences,
    Quantity,
    Results,
)
from .migrate import upgrade
from .orders import (
    Identifier,
    OrderError,
    Orders,
    PlaceInput,
    Placement,
    Preview,
    Receipt,
)
from .store import Store
from .voice import voice_routes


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
    url = database_url or os.getenv("DATABASE_URL")
    if not url and (
        os.getenv("RAILWAY_ENVIRONMENT_ID") or os.getenv("REQUIRE_POSTGRES") == "1"
    ):
        raise RuntimeError("Set DATABASE_URL before deploying.")
    store = Store(url or "sqlite:///./twiggy.db")
    if (
        os.getenv("REQUIRE_POSTGRES") == "1"
        and store.engine.dialect.name != "postgresql"
    ):
        raise RuntimeError("A PostgreSQL database is required.")
    service = Commerce(Catalog(), store)
    orders = Orders(service)
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    origins = ["http://" + host for host in hosts]
    if public_host := os.getenv("PUBLIC_HOST") or os.getenv("RAILWAY_PUBLIC_DOMAIN"):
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
        preferences: Preferences | None = None,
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
            service.search,
            ctx.request_context.request.state.uid,
            filters,
            preferences=preferences,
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
    async def add_to_cart(
        ctx: Context,
        dish_id: str,
        quantity: Quantity = 1,
        replace_id: str | None = None,
        remove: bool = False,
        expected_version: int | None = None,
        limits: CartLimits | None = None,
    ) -> Cart:
        """Increment a dish. With expected_version from view_cart, replace_id swaps a line for the given quantity (same ID sets quantity), or remove deletes dish_id. Does not place an order."""
        return await run_in_threadpool(
            service.add,
            ctx.request_context.request.state.uid,
            dish_id,
            quantity,
            replace_id=replace_id,
            remove=remove,
            expected_version=expected_version,
            limits=limits,
        )

    @mcp.tool()
    async def view_cart(ctx: Context) -> Cart:
        """Read the current user's cart, budget, total and version."""
        return await run_in_threadpool(
            service.view, ctx.request_context.request.state.uid
        )

    @mcp.tool()
    async def preview_order(ctx: Context) -> Preview:
        """Show the full cart, total and ETA. Wait for user approval before place_order. A new preview replaces the old ID."""
        return await run_in_threadpool(
            orders.preview, ctx.request_context.request.state.uid
        )

    @mcp.tool()
    async def place_order(
        ctx: Context,
        confirmation_id: Identifier,
        second_confirmation_id: Identifier | None = None,
    ) -> Placement:
        """Use the preview ID after approval. On REQUIRES_SECOND_CONFIRMATION ask again, then send both the original and second_confirmation_id."""
        request = PlaceInput(
            confirmation_id=confirmation_id,
            second_confirmation_id=second_confirmation_id,
        )
        return await run_in_threadpool(
            orders.place, ctx.request_context.request.state.uid, request
        )

    @mcp.tool()
    async def track_order(ctx: Context, order_id: Identifier) -> Receipt:
        """Get the authenticated owner's order receipt and current simulated status."""
        return await run_in_threadpool(
            orders.track, ctx.request_context.request.state.uid, order_id
        )

    @mcp.tool()
    async def cancel_order(ctx: Context, order_id: Identifier) -> Receipt:
        """Cancel your order before dispatch. Repeating a successful cancellation is safe."""
        return await run_in_threadpool(
            orders.cancel, ctx.request_context.request.state.uid, order_id
        )

    transport = mcp.streamable_http_app()
    transport.add_middleware(BearerGate, store=store)

    @asynccontextmanager
    async def lifespan(app):
        try:
            upgrade(store.engine)
            async with mcp.session_manager.run():
                yield
        finally:
            store.engine.dispose()

    app = FastAPI(title="Twiggy Commerce", lifespan=lifespan)

    def current_user(request: Request) -> int:
        uid = store.authenticate(credential(request))
        if uid is None:
            raise HTTPException(
                401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"}
            )
        return uid

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, exc):
        # Framework defaults can echo the entire body, including credentials.
        return JSONResponse(
            {"detail": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]}, 422
        )

    @app.exception_handler(StaleDataError)
    async def stale(_request, _exc):
        return JSONResponse({"detail": "Account changed. Refresh and retry."}, 409)

    app.include_router(account_routes(service, current_user))
    app.include_router(voice_routes(current_user))
    app.include_router(chat_routes(service, orders, current_user, transport))
    static = Path(__file__).resolve().parents[1] / "web"
    app.mount("/assets", StaticFiles(directory=static), name="assets")

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(
            static / "index.html",
            headers={
                "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
                "Referrer-Policy": "no-referrer",
            },
        )

    @app.get("/api/cities")
    def cities():
        return CENTERS

    @app.get("/health")
    def health():
        with store.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {
            "database": store.engine.dialect.name,
            "restaurants": len(service.catalog.restaurants),
            "dishes": len(service.catalog.dishes),
        }

    @app.post("/api/eval/token", dependencies=[Depends(RateLimit(120))])
    def issue(profile: Profile):
        check_pin(profile)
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

    @app.exception_handler(OrderError)
    async def order_error(_request, exc: OrderError):
        status = 404 if str(exc) == "order_not_found" else 409
        return JSONResponse({"detail": str(exc)}, status_code=status)

    @app.post("/api/orders/preview")
    def preview(uid: int = Depends(current_user)) -> Preview:
        return orders.preview(uid)

    @app.post("/api/orders")
    def place(request: PlaceInput, uid: int = Depends(current_user)) -> Placement:
        return orders.place(uid, request)

    @app.get("/api/orders/{order_id}")
    def track(order_id: Identifier, uid: int = Depends(current_user)) -> Receipt:
        return orders.track(uid, order_id)

    @app.post("/api/orders/{order_id}/cancel")
    def cancel(order_id: Identifier, uid: int = Depends(current_user)) -> Receipt:
        return orders.cancel(uid, order_id)

    # Last mount preserves the SDK's exact /mcp path (no trailing-slash redirect).
    app.mount("/", transport)
    return app
