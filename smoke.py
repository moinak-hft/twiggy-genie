"""Exercise the server using the official MCP client over real HTTP."""

import asyncio
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}


async def check(base: str):
    async with httpx.AsyncClient(base_url=base, timeout=15, trust_env=False) as client:
        response = await client.post("/api/eval/token", json=PROFILE)
        response.raise_for_status()
        client.headers["Authorization"] = "Bearer " + response.json()["token"]
        async with streamable_http_client(base + "/mcp", http_client=client) as (
            read,
            write,
            _,
        ):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {t.name: t for t in (await session.list_tools()).tools}
                for name in (
                    "search_restaurants",
                    "get_menu",
                    "add_to_cart",
                    "view_cart",
                    "preview_order",
                    "place_order",
                    "track_order",
                    "cancel_order",
                ):
                    assert tools[name].inputSchema and tools[name].outputSchema
                print("Connected:", ", ".join(sorted(tools)))

                async def call(name, **args):
                    result = await session.call_tool(name, args)
                    assert not result.isError, result.content
                    return result.structuredContent

                # Translate intent 1 by hand. This is a protocol check, not an LLM eval.
                found = await call(
                    "search_restaurants", max_price=299, max_eta_minutes=30, min_spice=4
                )
                choice = found["matches"][0]
                dish = choice["dishes"][0]
                assert dish["veg_type"] == "veg" and "peanut" not in dish["allergens"]
                assert (
                    dish["price"] < 300
                    and dish["eta_minutes"] <= 30
                    and dish["spice_level"] >= 4
                )
                print(
                    dish["id"],
                    dish["name"],
                    "INR",
                    dish["price"],
                    "ETA",
                    dish["eta_minutes"],
                    "min",
                )
                menu = await call("get_menu", restaurant_id=choice["restaurant"]["id"])
                assert dish in menu["matches"][0]["dishes"]
                blocked = await session.call_tool("add_to_cart", {"dish_id": "D0010"})
                assert (
                    blocked.isError and "allergen_conflict" in blocked.content[0].text
                )
                assert (await call("view_cart"))["items"] == []
                cart = await call("add_to_cart", dish_id=dish["id"], quantity=1)
                assert cart["total"] == dish["price"]
                assert await call("view_cart") == cart
                assert (await client.get("/api/cart")).json() == cart
                print(
                    "PASS: peanut blocked, eligible item added, REST and MCP carts agree."
                )
                preview = await call("preview_order")
                assert preview["total"] == cart["total"]
                assert not preview["requires_second_confirmation"]
                # Scripted approval for this isolated test account only.
                approval = {"confirmation_id": preview["confirmation_id"]}
                placed = await call("place_order", **approval)
                assert placed["status"] == "PLACED"
                order_id = placed["order_id"]
                assert (await call("view_cart"))["items"] == []
                replay = await session.call_tool("place_order", approval)
                assert (
                    replay.isError and "invalid_confirmation" in replay.content[0].text
                )
                tracked = await call("track_order", order_id=order_id)
                assert tracked["total"] == cart["total"]
                cancelled = await call("cancel_order", order_id=order_id)
                assert cancelled["status"] == "CANCELLED"
                assert await call("track_order", order_id=order_id) == cancelled
                print(
                    "PASS: placed once, cart cleared, replay rejected, tracked and cancelled."
                )
                return cancelled


if __name__ == "__main__":
    asyncio.run(
        check(sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000")
    )
