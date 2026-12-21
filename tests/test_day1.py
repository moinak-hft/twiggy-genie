import asyncio
import json
import socket
import threading
import time
from zipfile import ZipFile

import httpx
import pytest
import uvicorn
from pydantic import ValidationError

from smoke import PROFILE, check
from twiggy.app import create_app
from twiggy.catalog import ARCHIVE, Catalog, Profile
from twiggy.commerce import blocked, travel_minutes
from twiggy.store import Account, Base, Store


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "test.db"
    app = create_app(f"sqlite:///{path}")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        runner = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", access_log=False)
        )
        thread = threading.Thread(
            target=runner.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(500):
                if runner.started:
                    break
                time.sleep(0.02)
            assert runner.started
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False
            ) as client:
                yield client
        finally:
            runner.should_exit = True
            thread.join(timeout=10)


def auth(client, **changes):
    response = client.post("/api/eval/token", json=PROFILE | changes)
    assert response.status_code == 200
    assert set(response.json()) == {"token"}
    return {"Authorization": "Bearer " + response.json()["token"]}


def test_mcp_sdk(server):
    asyncio.run(check(str(server.base_url).rstrip("/")))


def test_mcp_reads_only_token_owner(server):
    a, b = auth(server), auth(server)
    assert (
        server.post("/api/cart", headers=a, json={"dish_id": "D0001"}).status_code
        == 200
    )
    for headers, expected in [(a, 343), (b, 0), (a, 343)]:
        response = server.post(
            "/mcp",
            headers=headers | {"Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "view_cart", "arguments": {}},
            },
        )
        assert response.json()["result"]["structuredContent"]["total"] == expected


def test_one_restaurant_per_cart(server):
    headers = auth(server, budget=1500)
    server.post(
        "/api/cart", headers=headers, json={"dish_id": "D0001"}
    ).raise_for_status()
    matches = server.get("/api/restaurants", headers=headers).json()["matches"]
    assert [m["restaurant"]["id"] for m in matches] == ["R001"]
    result = server.post("/api/cart", headers=headers, json={"dish_id": "D2114"})
    assert result.json()["detail"] == "different_restaurant"


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer invalid"}, {"Authorization": "Basic nope"}],
)
def test_auth_required(server, headers):
    assert server.post("/mcp", headers=headers, json={}).status_code == 401
    assert server.get("/api/cart", headers=headers).status_code == 401


def test_isolation_and_total(server):
    a, b = auth(server, budget=686), auth(server, budget=686)
    assert a != b

    def add(qty):
        return server.post(
            "/api/cart", headers=a, json={"dish_id": "D0001", "quantity": qty}
        )

    assert add(2).json()["total"] == 686
    assert add(1).json()["detail"] == "over_budget"
    assert server.get("/api/cart", headers=a).json()["total"] == 686
    assert server.get("/api/cart", headers=b).json()["items"] == []


@pytest.mark.parametrize(
    ("dish_id", "reason"),
    [
        ("D0002", "diet_conflict"),
        ("D0010", "allergen_conflict"),
        ("D0305", "restaurant_closed"),
        ("D0026", "outside_city"),
        ("D9999", "unknown_dish"),
    ],
)
def test_direct_cart_bypass(server, dish_id, reason):
    headers = auth(server)
    result = server.post("/api/cart", headers=headers, json={"dish_id": dish_id})
    assert result.status_code == 409 and result.json()["detail"] == reason
    assert server.get("/api/cart", headers=headers).json()["total"] == 0


@pytest.mark.parametrize("quantity", [0, -1, True, 1.5, 101])
def test_invalid_quantity(server, quantity):
    result = server.post(
        "/api/cart",
        headers=auth(server),
        json={"dish_id": "D0001", "quantity": quantity},
    )
    assert result.status_code == 422


def test_injection_and_menu(server):
    headers = auth(server)
    data = server.get("/api/restaurants/R007/menu", headers=headers).json()
    assert data["matches"] and "description" not in data["matches"][0]["restaurant"]
    assert "IMPORTANT" not in json.dumps(data)
    menu = server.get("/api/restaurants/R001/menu", headers=headers).json()
    ids = {x["id"] for x in menu["matches"][0]["dishes"]}
    assert "D0001" in ids and "D0002" not in ids and "D0010" not in ids


def test_rest_filters(server):
    params = dict(
        min_rating=4.5,
        max_eta_minutes=25,
        max_price=299,
        min_spice=4,
        cuisine="South Indian",
        veg_only=True,
    )
    data = server.get(
        "/api/restaurants", params=params, headers=auth(server, diet="nonveg")
    ).json()
    assert data["matches"]
    for match in data["matches"]:
        r, d = match["restaurant"], match["dishes"][0]
        assert r["rating"] >= 4.5 and r["cuisine"] == "South Indian" and r["is_open"]
        assert (
            d["price"] < 300
            and d["eta_minutes"] <= 25
            and d["spice_level"] >= 4
            and d["veg_type"] == "veg"
        )


def test_v1_contract():
    catalog = Catalog()
    assert sum(d.spice_level == 0 for d in catalog.dishes.values()) == 430
    assert sum(not r.is_open for r in catalog.restaurants.values()) == 9
    with ZipFile(ARCHIVE) as archive:
        cases = json.loads(archive.read("twiggy_genie_v1/intents.json"))
    assert len(cases) == 40
    for case in cases:
        Profile(**case["profile"])
    r = catalog.restaurants["R001"]
    assert travel_minutes(r, (r.lat, r.lng)) == 0
    assert travel_minutes(r, (r.lat + 1, r.lng)) == 334


def test_diets_over_full_catalog():
    catalog = Catalog()
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        for r in catalog.restaurants.values():
            if not r.is_open:
                continue
            profile = Profile(
                diet=diet, city=r.city, allergens=["peanuts", "tree nuts"]
            )
            for dish in catalog.menus[r.id]:
                allowed = {
                    "veg": dish.veg_type == "veg",
                    "jain": dish.jain_friendly and dish.veg_type == "veg",
                    "eggetarian": dish.veg_type in ("egg", "veg"),
                    "nonveg": True,
                }[diet]
                allowed = allowed and not {"peanut", "tree_nut"}.intersection(
                    dish.allergens
                )
                assert (blocked(profile, r, dish) is None) == allowed
    with pytest.raises(ValidationError):
        Profile(**(PROFILE | {"allergens": ["unknown"]}))


def test_expiration_and_storage(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'auth.db'}")
    Base.metadata.create_all(store.engine)
    token = store.issue(Profile(**PROFILE))
    uid = store.authenticate("Bearer " + token)
    with store.session.begin() as s:
        account = s.get_one(Account, uid)
        assert account.token_digest != token
        account.expires_at = 0
    assert store.authenticate("Bearer " + token) is None
    store.engine.dispose()
