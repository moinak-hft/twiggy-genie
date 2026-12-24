import os
import secrets
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from starlette.requests import Request

from smoke import PROFILE
from twiggy.auth import RateLimit, hasher
from twiggy.catalog import Profile
from twiggy.migrate import upgrade
from twiggy.store import Account, Base, Login, Store, digest

PIN = {"label": "Test kitchen", "lat": 12.98349, "lng": 77.57642}
PERSON = PROFILE | {"address": PIN}


def signup(client, web=False):
    data = {
        "email": f"{uuid4().hex}@example.com",
        "password": secrets.token_urlsafe(24),
    }
    h = {"X-Twiggy-Client": "web"} if web else {}
    response = client.post(
        "/api/auth/signup", headers=h, json=data | {"profile": PERSON}
    )
    assert response.status_code == 201
    return data, response


def bearer(response):
    return {"Authorization": "Bearer " + response.json()["token"]}


def test_account_session_and_credentials(server, server_url):
    data, r = signup(server)
    old = bearer(r)
    db = Store(server_url)
    with db.session() as s:
        record = s.scalar(select(Login).where(Login.email == data["email"]))
        assert record.password_hash.startswith("$argon2id$")
        assert hasher.verify(record.password_hash, data["password"])
        assert s.get_one(Account, record.user_id).token_digest == digest(
            r.json()["token"]
        )
        size = s.scalar(select(func.count()).select_from(Account))
    data["email"] = data["email"].upper()
    assert (
        server.post("/api/auth/signup", json=data | {"profile": PERSON}).status_code
        == 409
    )
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(Account)) == size
    db.engine.dispose()
    bad = server.post("/api/auth/login", json=data | {"password": "wrong-passphrase"})
    unknown = server.post(
        "/api/auth/login", json=data | {"email": "missing@example.com"}
    )
    assert (
        bad.status_code == unknown.status_code == 401 and bad.json() == unknown.json()
    )
    server.post("/api/cart", headers=old, json={"dish_id": "D2114"}).raise_for_status()
    new = bearer(server.post("/api/auth/login", json=data))
    assert server.get("/api/profile", headers=old).status_code == 401
    assert server.get("/api/profile", headers=new).json() == PERSON
    assert server.get("/api/cart", headers=new).json()["total"] == 272
    server.post("/api/auth/logout", headers=new).raise_for_status()
    assert server.get("/api/profile", headers=new).status_code == 401


def test_browser_session(server):
    h = {"X-Twiggy-Client": "web"}
    _, r = signup(server, web=True)
    assert r.json() == {"authenticated": True}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert server.get("/api/profile").status_code == 401
    assert server.get("/api/profile", headers=h).json() == PERSON
    assert server.post("/api/auth/logout", headers=h).status_code == 200
    assert server.get("/api/profile", headers=h).status_code == 401


def test_registered_owners_cannot_share_cart_or_receipt(server):
    a = bearer(signup(server)[1])
    b = bearer(signup(server)[1])
    server.post("/api/cart", headers=a, json={"dish_id": "D2114"}).raise_for_status()
    assert server.delete("/api/cart", headers=b).json()["total"] == 0
    quote = server.post("/api/orders/preview", headers=a).json()
    proof = {"confirmation_id": quote["confirmation_id"]}
    assert server.post("/api/orders", headers=b, json=proof).status_code == 409
    order = server.post("/api/orders", headers=a, json=proof).json()
    url = "/api/orders/" + order["order_id"]
    assert server.get(url, headers=b).status_code == 404
    assert server.post(url + "/cancel", headers=b).status_code == 404
    assert server.get(url, headers=a).json()["total"] == 272


def test_validation_does_not_echo_password(server):
    raw = "short-test"
    result = server.post(
        "/api/auth/signup",
        json={"email": "a@example.com", "password": raw, "profile": PROFILE},
    )
    assert result.status_code == 422 and raw not in result.text
    assert {x["loc"][-1] for x in result.json()["detail"]} == {"address", "password"}


def test_pin_updates_search_preview_mcp_and_receipt(server):
    _, r = signup(server)
    h = bearer(r)

    def eta():
        menu = server.get("/api/restaurants/R085/menu", headers=h).json()["matches"][0]
        return next(d["eta_minutes"] for d in menu["dishes"] if d["id"] == "D2114")

    assert eta() == 12
    matches = server.get(
        "/api/restaurants?min_spice=4&max_price=299&max_eta_minutes=12", headers=h
    ).json()["matches"]
    assert any(m["restaurant"]["id"] == "R085" for m in matches)
    server.post("/api/cart", headers=h, json={"dish_id": "D2114"}).raise_for_status()
    first = server.post("/api/orders/preview", headers=h).json()
    assert first["eta_minutes"] == 12 and first["delivery_label"] == PIN["label"]
    assert (
        server.put(
            "/api/profile", headers=h, json=PERSON | {"diet": "jain"}
        ).status_code
        == 409
    )
    assert (
        server.put("/api/profile", headers=h, json=PERSON | {"budget": 100}).status_code
        == 409
    )
    assert server.get("/api/profile", headers=h).json() == PERSON
    moved = PROFILE | {"address": {"label": "New pin", "lat": 12.9716, "lng": 77.5946}}
    server.put("/api/profile", headers=h, json=moved).raise_for_status()
    assert (
        server.post(
            "/api/orders", headers=h, json={"confirmation_id": first["confirmation_id"]}
        ).json()["detail"]
        == "preview_changed"
    )
    result = server.post(
        "/mcp",
        headers=h | {"Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "preview_order", "arguments": {}},
        },
    )
    quote = result.json()["result"]["structuredContent"]
    assert quote["eta_minutes"] == 20 and quote["delivery_label"] == "New pin"
    placed = server.post(
        "/api/orders", headers=h, json={"confirmation_id": quote["confirmation_id"]}
    ).json()
    server.put("/api/profile", headers=h, json=PERSON).raise_for_status()
    receipt = server.get("/api/orders/" + placed["order_id"], headers=h).json()
    assert receipt["eta_minutes"] == 20 and receipt["delivery_label"] == "New pin"
    assert eta() == 12


@pytest.mark.parametrize(
    "bad",
    [
        {"lat": 91},
        {"lat": True},
        {"lng": 181},
        {"label": " "},
        {"lat": 19.076, "lng": 72.8777},
    ],
)
def test_bad_pin(server, bad):
    assert (
        server.post(
            "/api/eval/token", json=PROFILE | {"address": PIN | bad}
        ).status_code
        == 422
    )


def test_city_fallback_and_clear(server):
    h = bearer(server.post("/api/eval/token", json=PROFILE))
    server.post("/api/cart", headers=h, json={"dish_id": "D2114"}).raise_for_status()
    assert server.post("/api/orders/preview", headers=h).json()["eta_minutes"] == 20
    assert server.delete("/api/cart", headers=h).json()["items"] == []
    assert (
        server.put(
            "/api/profile", headers=h, json=PERSON | {"diet": "jain"}
        ).status_code
        == 200
    )


def test_day2_upgrade_keeps_accounts(database_url):
    db = Store(database_url)
    Base.metadata.create_all(
        db.engine,
        tables=[
            t
            for t in Base.metadata.sorted_tables
            if t.name in {"eval_accounts", "order_previews", "orders"}
        ],
    )
    token = db.issue(Profile(**PROFILE))
    upgrade(db.engine)
    upgrade(db.engine)
    assert db.authenticate("Bearer " + token)
    with db.session() as session:
        assert session.scalar(select(func.count()).select_from(Login)) == 0
    db.engine.dispose()


def test_throttle():
    limit = RateLimit(1)
    request = Request({"type": "http", "client": ("127.0.0.1", 1234)})
    limit(request)
    with pytest.raises(HTTPException) as exc:
        limit(request)
    assert exc.value.status_code == 429


def test_serving_database(server):
    assert server.get("/health").json()["database"] == (
        "postgresql" if os.getenv("TWIGGY_TEST_DATABASE_URL") else "sqlite"
    )
