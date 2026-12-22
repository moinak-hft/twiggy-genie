"""Exercise checkout through real HTTP and a deterministic clock."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import event, func, select

from smoke import PROFILE
from twiggy.catalog import Catalog, Profile
from twiggy.commerce import Commerce
from twiggy.orders import OrderError, Orders, PlaceInput
from twiggy.store import Account, Base, Order, Pending, Store, digest


def auth(client, **changes):
    response = client.post("/api/eval/token", json=PROFILE | changes)
    response.raise_for_status()
    return {"Authorization": "Bearer " + response.json()["token"]}


def mcp(client, headers, name, **arguments):
    result = client.post(
        "/mcp",
        headers=headers | {"Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    result.raise_for_status()
    return result.json()["result"]


def test_rest_and_mcp_ownership(server):
    a, b = auth(server), auth(server)
    assert (
        server.post("/api/orders/preview", headers=a).json()["detail"] == "empty_cart"
    )
    for payload in (
        {},
        {"confirmation_id": ""},
        {"confirmation_id": "x", "user_id": 1},
    ):
        assert server.post("/api/orders", headers=a, json=payload).status_code == 422
    for args in ({}, {"confirmation_id": "made-up"}):
        assert mcp(server, a, "place_order", **args)["isError"]
    server.post("/api/cart", headers=a, json={"dish_id": "D2114"}).raise_for_status()
    preview = server.post("/api/orders/preview", headers=a).json()
    proof = {"confirmation_id": preview["confirmation_id"]}
    assert preview["total"] == 272 and preview["eta_minutes"] == 20
    assert mcp(server, b, "place_order", **proof)["isError"]
    placed = mcp(server, a, "place_order", **proof)["structuredContent"]
    assert placed["status"] == "PLACED"
    oid = placed["order_id"]
    assert (
        server.post("/api/orders", headers=a, json=proof).json()["detail"]
        == "invalid_confirmation"
    )
    assert server.get("/api/cart", headers=a).json()["total"] == 0
    path = "/api/orders/" + oid
    assert server.get(path, headers=b).status_code == 404
    assert server.post(path + "/cancel", headers=b).status_code == 404
    for name in ("track_order", "cancel_order"):
        assert mcp(server, b, name, order_id=oid)["isError"]
    assert server.get(path, headers=a).json()["status"] == "PLACED"
    cancelled = server.post(path + "/cancel", headers=a).json()
    assert cancelled["status"] == "CANCELLED"
    assert mcp(server, a, "track_order", order_id=oid)["structuredContent"] == cancelled


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/orders/preview"),
        ("POST", "/api/orders"),
        ("GET", "/api/orders/nope"),
        ("POST", "/api/orders/nope/cancel"),
    ],
)
def test_authentication(server, method, path):
    assert (
        server.request(method, path, json={"confirmation_id": "fake"}).status_code
        == 401
    )


def test_exactly_2000(server):
    h = auth(server, city="Pune", budget=2000)
    for dish_id, qty in [("D0111", 10), ("D0125", 5)]:
        server.post(
            "/api/cart", headers=h, json={"dish_id": dish_id, "quantity": qty}
        ).raise_for_status()
    preview = server.post("/api/orders/preview", headers=h).json()
    assert preview["total"] == 2000 and not preview["requires_second_confirmation"]
    result = server.post(
        "/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]}
    )
    assert result.json()["status"] == "PLACED"


def test_2001_needs_two_distinct_calls(server):
    a, b = auth(server, budget=2001), auth(server, budget=2001)
    for did, qty in [("D0025", 5), ("D0022", 1)]:
        assert not mcp(server, a, "add_to_cart", dish_id=did, quantity=qty)["isError"]
    preview = mcp(server, a, "preview_order")["structuredContent"]
    assert preview["total"] == 2001 and preview["requires_second_confirmation"]
    old = preview["confirmation_id"]
    challenge = mcp(
        server,
        a,
        "place_order",
        confirmation_id=old,
        second_confirmation_id="premature",
    )["structuredContent"]
    assert (
        challenge["status"] == "REQUIRES_SECOND_CONFIRMATION"
        and challenge["order_id"] is None
    )
    second = challenge["second_confirmation_id"]
    assert second != old and challenge["expires_at"] == preview["expires_at"]
    for headers, credential, extra in [
        (a, old, None),
        (b, old, second),
        (a, second, None),
        (a, old, "wrong"),
    ]:
        assert mcp(
            server,
            headers,
            "place_order",
            confirmation_id=credential,
            second_confirmation_id=extra,
        )["isError"]
    assert server.get("/api/cart", headers=a).json()["total"] == 2001
    placed = mcp(
        server, a, "place_order", confirmation_id=old, second_confirmation_id=second
    )["structuredContent"]
    assert placed["status"] == "PLACED" and placed["order_id"]
    assert mcp(
        server, a, "place_order", confirmation_id=old, second_confirmation_id=second
    )["isError"]


@pytest.fixture
def checkout(database_url):
    store = Store(database_url)
    Base.metadata.create_all(store.engine)
    token = store.issue(Profile(**(PROFILE | {"budget": 3000})))
    uid = store.authenticate("Bearer " + token)
    now = [int(time.time())]
    orders = Orders(Commerce(Catalog(), store), clock=lambda: now[0])
    orders.commerce.add(uid, "D2114", 1)
    try:
        yield orders, uid, now
    finally:
        store.engine.dispose()


def proof(preview, second=None):
    return PlaceInput(
        confirmation_id=preview.confirmation_id, second_confirmation_id=second
    )


def test_one_pending_preview_and_expiry(checkout):
    orders, uid, now = checkout
    old = orders.preview(uid)
    new = orders.preview(uid)
    with orders.store.session() as s:
        row = s.get_one(Pending, uid)
        assert row.confirmation_digest == digest(new.confirmation_id)
        assert new.confirmation_id not in str(row.summary)
    with pytest.raises(OrderError, match="invalid_confirmation"):
        orders.place(uid, proof(old))
    assert new.expires_at == now[0] + 300
    now[0] = new.expires_at
    with pytest.raises(OrderError, match="confirmation_expired"):
        orders.place(uid, proof(new))
    assert orders.commerce.view(uid).total == 272


def test_second_approval_does_not_extend_expiry(checkout):
    orders, uid, now = checkout
    orders.commerce.add(uid, "D2114", 7)
    preview = orders.preview(uid)
    now[0] += 299
    second = orders.place(uid, proof(preview))
    now[0] += 1
    with pytest.raises(OrderError, match="confirmation_expired"):
        orders.place(uid, proof(preview, second.second_confirmation_id))


def test_second_approval_bound_to_same_preview(checkout):
    orders, uid, _ = checkout
    orders.commerce.add(uid, "D2114", 7)
    first = orders.preview(uid)
    first_step = orders.place(uid, proof(first))
    fresh = orders.preview(uid)
    challenge = orders.place(uid, proof(fresh, first_step.second_confirmation_id))
    assert challenge.status == "REQUIRES_SECOND_CONFIRMATION"
    with pytest.raises(OrderError, match="second_confirmation_required"):
        orders.place(uid, proof(fresh, first_step.second_confirmation_id))
    orders.commerce.add(uid, "D2114", 1)
    with pytest.raises(OrderError, match="preview_changed"):
        orders.place(uid, proof(fresh, challenge.second_confirmation_id))


def test_rollback_after_sql_writes(checkout):
    orders, uid, _ = checkout
    approval = proof(orders.preview(uid))

    def interrupt_commit(session, context):
        raise RuntimeError("simulated failure after flush")

    event.listen(
        orders.store.session, "after_flush_postexec", interrupt_commit, once=True
    )
    with pytest.raises(RuntimeError, match="simulated failure"):
        orders.place(uid, approval)
    with orders.store.session() as session:
        assert session.scalar(select(func.count()).select_from(Order)) == 0
        assert session.get_one(Account, uid).cart == {"D2114": 1}
        assert session.get_one(Pending, uid).confirmation_digest == digest(
            approval.confirmation_id
        )
    assert orders.place(uid, approval).status == "PLACED"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("cart", "preview_changed"),
        ("profile", "preview_changed"),
        ("price", "preview_changed"),
        ("closed", "restaurant_closed"),
        ("diet", "diet_conflict"),
        ("allergy", "allergen_conflict"),
        ("over_budget", "over_budget"),
    ],
)
def test_recheck_at_placement(checkout, change, error):
    orders, uid, _ = checkout
    preview = orders.preview(uid)
    catalog = orders.commerce.catalog
    dish = catalog.dishes["D2114"]
    if change == "cart":
        orders.commerce.add(uid, dish.id, 1)
    elif change == "profile":
        with orders.store.session.begin() as s:
            user = s.get_one(Account, uid)
            user.profile = user.profile | {"allergens": ["dairy"]}
    elif change == "price":
        dish.price += 1
    elif change == "closed":
        catalog.restaurants["R085"].is_open = False
    elif change == "diet":
        dish.veg_type = "nonveg"
    elif change == "allergy":
        dish.allergens = ["peanut"]
    elif change == "over_budget":
        dish.price = 3001
    with pytest.raises(OrderError, match=error):
        orders.place(uid, proof(preview))
    assert orders.commerce.view(uid).items
    with orders.store.session() as s:
        assert s.scalar(select(func.count()).select_from(Order)) == 0


def test_lifecycle_across_restart(checkout):
    orders, uid, now = checkout
    placed = orders.place(uid, proof(orders.preview(uid)))
    start = now[0]
    orders.store.engine.dispose()
    reopened = Store(orders.store.engine.url.render_as_string(hide_password=False))
    try:
        service = Orders(Commerce(Catalog(), reopened), clock=lambda: now[0])
        for offset, status in [
            (0, "PLACED"),
            (14, "PLACED"),
            (15, "ACCEPTED"),
            (30, "PREPARING"),
            (45, "OUT_FOR_DELIVERY"),
            (60, "DELIVERED"),
            (3600, "DELIVERED"),
        ]:
            now[0] = start + offset
            assert service.track(uid, placed.order_id).status == status
            if offset >= 45:
                with pytest.raises(OrderError, match="too_late_to_cancel"):
                    service.cancel(uid, placed.order_id)
    finally:
        reopened.engine.dispose()


def test_cancel_is_terminal_and_preserves_receipt(checkout):
    orders, uid, now = checkout
    placed = orders.place(uid, proof(orders.preview(uid)))
    now[0] += 44
    cancelled = orders.cancel(uid, placed.order_id)
    assert cancelled.status == "CANCELLED"
    now[0] += 100
    orders.commerce.catalog.dishes["D2114"].price = 999
    assert orders.cancel(uid, placed.order_id) == cancelled
    assert orders.track(uid, placed.order_id).total == 272


def test_two_concurrent_submissions(checkout):
    orders, uid, _ = checkout
    request = proof(orders.preview(uid))
    barrier = threading.Barrier(2, timeout=10)

    def submit():
        barrier.wait()
        try:
            return orders.place(uid, request).status
        except OrderError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: submit(), range(2)))
    assert sorted(results) == ["PLACED", "invalid_confirmation"]
    with orders.store.session() as s:
        assert s.scalar(select(func.count()).select_from(Order)) == 1
        assert s.get(Pending, uid) is None
        assert s.get_one(Account, uid).cart == {}
