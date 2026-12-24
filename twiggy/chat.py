"""Browser-facing SSE and the real SDK client. Keep credentials off the wire to the UI."""

import asyncio
import json
import logging
import os
import time
from contextlib import suppress
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from .agent import Agent, Conversation, Refusal
from .auth import RateLimit, credential
from .catalog import Profile
from .commerce import CartLimits, Commerce
from .intent import Language, model_name
from .memory import forget_history, usuals
from .orders import Identifier, Orders
from .store import Account, Login, Order, digest

HEADERS = {"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"}
LOG = logging.getLogger(__name__)


class Turn(BaseModel, extra="forbid", str_strip_whitespace=True):
    message: str = Field(min_length=1, max_length=600)
    review: str | None = Field(default=None, max_length=80)
    language: Literal["auto", "en", "hi"] = "auto"


def event(kind, data):
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def run_turn(
    transport, auth, catalog, state, body, queue, profile, limits, history
):
    def emit(kind, data):
        queue.put_nowait(event(kind, data))

    try:
        # Loop back through the SAME Streamable HTTP app and gate, without using
        # Host from the incoming request or sending a bearer token over the network.
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=transport),
                headers={"Authorization": auth},
                trust_env=False,
            ) as http,
            httpx.AsyncClient(
                base_url=os.getenv("TWIGGY_OLLAMA_URL") or "http://127.0.0.1:11434",
                trust_env=False,
                timeout=httpx.Timeout(45, connect=1.5),
            ) as local,
            streamable_http_client("http://127.0.0.1:8000/mcp", http_client=http) as (
                read,
                write,
                _,
            ),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            agent = Agent(
                session,
                Language(local, model_name()),
                state,
                catalog,
                emit,
                profile,
                limits,
                history,
            )
            try:
                await agent.turn(body.message, body.review, body.language)
            except Refusal as exc:
                emit("notice", str(exc))
    except Exception as exc:
        state.approval = None
        LOG.warning("Chat turn failed (%s)", type(exc).__name__)
        emit(
            "error",
            "I lost the tool connection. Check your cart and order status before retrying.",
        )
    finally:
        queue.put_nowait(None)


def chat_routes(service: Commerce, orders: Orders, current_user, transport):
    router = APIRouter(prefix="/api")
    states: dict[str, Conversation] = {}
    identity = Depends(current_user)

    def preferences(uid):
        with service.store.session() as db:
            user = db.get_one(Account, uid)
            return Profile(**user.profile), CartLimits.saved(user)

    @router.get("/memory")
    def suggestion(uid: int = identity):
        picks = usuals(service, uid, orders.clock())
        return {"usual": picks[0] if picks else None}

    @router.delete("/memory")
    def forget(uid: int = identity):
        forget_history(service, uid)
        return {"usual": None}

    def latest(uid):
        with service.store.session() as db:
            return db.scalar(
                select(Order.id)
                .where(Order.user_id == uid)
                .order_by(Order.placed_at.desc(), Order.cart_version.desc())
                .limit(1)
            )

    @router.get("/session")
    def details(request: Request):
        uid = service.store.authenticate(credential(request))
        if uid is None:
            return {"authenticated": False}
        with service.store.session() as db:
            login = db.scalar(select(Login.user_id).where(Login.user_id == uid))
        return {"authenticated": True, "guest": login is None, "order_id": latest(uid)}

    @router.get("/orders/{order_id}/events", dependencies=[Depends(RateLimit(60))])
    async def updates(order_id: Identifier, request: Request, uid: int = identity):
        first = await run_in_threadpool(orders.track, uid, order_id)
        auth = credential(request)

        async def changes():
            current, previous = first, None
            while True:
                if previous != current.status:
                    yield event("order", current.model_dump())
                    previous = current.status
                if current.status in {"CANCELLED", "DELIVERED"}:
                    yield event("done", {})
                    return
                await asyncio.sleep(2)
                if await run_in_threadpool(service.store.authenticate, auth) != uid:
                    return
                current = await run_in_threadpool(orders.track, uid, order_id)

        return StreamingResponse(
            changes(), media_type="text/event-stream", headers=HEADERS
        )

    @router.post("/chat", dependencies=[Depends(RateLimit(90))])
    async def chat(request: Request, body: Turn, uid: int = identity):
        auth = credential(request)
        key = digest(auth)
        now = time.monotonic()
        for old, state in list(states.items()):
            if not state.busy and now - state.touched > 1800:
                del states[old]
        if key not in states:
            if len(states) >= 512:
                idle = [k for k, s in states.items() if not s.busy]
                if not idle:
                    raise HTTPException(503, "Please try again in a moment.")
                del states[min(idle, key=lambda k: states[k].touched)]
            states[key] = Conversation()
        state = states[key]
        if state.busy:
            raise HTTPException(409, "Wait for the current reply to finish.")
        state.busy = True
        state.touched = now

        async def stream():
            queue = asyncio.Queue()
            task = None
            try:
                yield event("start", {})
                state.order_id = await run_in_threadpool(latest, uid)
                profile, limits = await run_in_threadpool(preferences, uid)

                async def history():
                    return await run_in_threadpool(usuals, service, uid, orders.clock())

                # SDK task groups must open and close inside the same task.
                task = asyncio.create_task(
                    run_turn(
                        transport,
                        auth,
                        service.catalog,
                        state,
                        body,
                        queue,
                        profile,
                        limits,
                        history,
                    )
                )
                while True:
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=8)
                    except TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    if item is None:
                        break
                    yield item
                yield event("done", {})
            finally:
                if task and not task.done():
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
                state.busy = False

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers=HEADERS
        )

    @router.delete("/chat")
    async def reset(request: Request, uid: int = identity):
        key = digest(credential(request))
        if key in states and states[key].busy:
            raise HTTPException(409, "Wait for the current reply to finish.")
        states.pop(key, None)
        return {"reset": True}

    return router
