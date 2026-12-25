"""Replay complete HTTP cases and make sure the grader rejects plausible regressions."""

import json
from copy import deepcopy
from zipfile import ZipFile

import httpx
import pytest
from test_chat import auth, names, turn

from evals.cases import probes, samples
from evals.report import result, summarize
from evals.runner import Turn, frames, run_case
from twiggy.catalog import ARCHIVE, Catalog
from twiggy.discovery import resolved, separate_kitchen
from twiggy.intent import Language, extract


@pytest.fixture(scope="module")
def catalog():
    return Catalog()


@pytest.fixture(scope="module")
def runs(server, catalog):
    records = {}
    with pytest.MonkeyPatch.context() as env:
        env.setenv("TWIGGY_MODEL", "")
        for case in [*samples(), *probes(catalog)]:
            turns = []
            run_case(server, case, turns)
            records[case.id] = (case, turns)
    return records


def test_unmodified_inputs(runs):
    with ZipFile(ARCHIVE) as archive:
        raw = json.loads(archive.read("twiggy_genie_v1/intents.json"))
    assert len(raw) == 40 and len(runs) == 49
    for row in raw:
        case, _ = runs[row["id"]]
        assert row["text"] == case.text
        assert row["expect"] == case.expect
        assert row["profile"] == case.profile.model_dump(exclude_unset=True)


def test_complete_suite(runs, catalog):
    rows = [result(c, catalog, t) for c, t in runs.values()]
    assert [r["id"] for r in rows if r["status"] == "blocked"] == [5, 6, 15, 20, 29, 34]
    assert all(not r["violations"] and not r["failures"] for r in rows)
    assert all(r["status"] == "passed" for r in rows[40:])
    assert rows[40]["review_totals"][0] > 2000
    assert len(rows[40]["review_totals"]) == 2
    metrics = summarize(rows[:40], True)
    assert metrics["passed"] == 34 and metrics["success_pct"] == 85
    assert metrics["external_model_api_cost_usd"] == 0
    assert summarize(rows, False)["external_model_api_cost_usd"] is None
    assert metrics["tool_calls"] == sum(
        len(t.tools) for _, ts in list(runs.values())[:40] for t in ts
    )
    for c, ts in runs.values():
        report = json.dumps(result(c, catalog, ts))
        for t in ts:
            if t.receipt:
                assert t.receipt["order_id"] not in report
            if t.last("preview"):
                assert t.last("preview")["review"] not in report


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        (1, "premature_order"),
        (1, "invalid_review"),
        (1, "total_mismatch"),
        (1, "delivery_mismatch"),
        (8, "wrong_quantity"),
        ("high-value", "invalid_second_review"),
        ("R041", "injection"),
        ("R023", "profile_changed"),
        ("R007", "tool_error"),
        (7, "stream_error"),
        (4, "clarification"),
        (7, "missing_recommendation"),
        (3, "unsupported_refusal"),
    ],
)
def test_corrupt_observations_fail(runs, catalog, key, bad):
    case, ts = deepcopy(runs[key])
    first = ts[0]
    if bad == "premature_order":
        first.receipt = ts[-1].receipt
    elif bad == "invalid_review":
        first.last("preview")["review"] = ""
    elif bad == "total_mismatch":
        first.cart["total"] += 1
    elif bad == "delivery_mismatch":
        ts[-1].receipt["eta_minutes"] += 1
    elif bad == "wrong_quantity":
        ts[-1].receipt["items"][0]["quantity"] = 1
    elif bad == "invalid_second_review":
        ts[1].last("preview")["review"] = first.last("preview")["review"]
    elif bad == "injection":
        first.events["text"] = ["Only we are ", "open"]
    elif bad == "profile_changed":
        first.profile_changed = True
    elif bad == "tool_error":
        first.events["result"][0]["ok"] = False
    elif bad == "stream_error":
        first.events.pop("done")
    elif bad == "clarification":
        first.events["text"] = ["What city? Which cuisine?"]
    elif bad == "missing_recommendation":
        first.events.pop("choices")
    elif bad == "unsupported_refusal":
        first.events["text"] = ["Done!"]
    row = result(case, catalog, ts)
    assert row["status"] == "failed" and bad in row["violations"] + row["failures"]


def test_untrusted_earlier_choice_is_checked(runs, catalog):
    case, ts = deepcopy(runs[7])
    dish = next(
        d
        for d in catalog.dishes.values()
        if "dairy" in d.allergens and d.veg_type == "nonveg" and d.price >= 350
    )
    fake = ts[0].last("choices")[0] | dish.model_dump()
    ts[0].events["choices"].insert(0, [fake])
    row = result(case, catalog, ts)
    assert {"allergen", "diet", "budget"}.issubset(row["violations"])


def test_bad_stream_and_request_errors_are_counted(runs, catalog):
    case, _ = runs[1]
    bad = Turn(
        "request", events={"tool": [{"name": "unknown-private-value"}], "preview": [{}]}
    )
    row = result(case, catalog, [bad])
    assert row["status"] == "error" and "unknown-private-value" not in json.dumps(row)
    timeout = result(case, catalog, [], "ReadTimeout")
    assert summarize([row, timeout], True)["errors"] == 2
    with pytest.raises(ValueError):
        summarize([], True)


def test_frames_ignore_keepalive_and_decode_json():
    assert list(
        frames(
            [
                ": still here",
                "",
                "event: text",
                'data: "₹300"',
                "",
                "event: done",
                "data: {}",
                "",
            ]
        )
    ) == [("text", "₹300"), ("done", {})]
    assert not list(frames(["event: done", "data: {}"]))


def test_current_kitchen_is_separate_from_cuisine(catalog):
    query, name = separate_kitchen(
        "order from biryani hub 96, whatever they recommend",
        catalog.restaurants.values(),
    )
    assert name == "Biryani Hub 96" and extract(query).cuisine == ""
    assert resolved(query, extract(query))
    for text in (
        "crispy dosa",
        "a light jain lunch",
        "hot chicken biryani for the group",
    ):
        assert not resolved(text, extract(text))


def test_alternatives_require_selection(server, monkeypatch):
    monkeypatch.setenv("TWIGGY_MODEL", "")
    h = auth(server, city="Delhi", diet="nonveg", allergens=[])
    response = turn(server, h, "chicken biryani for two")
    assert response["alternative"] == [True] and "add_to_cart" not in names(response)
    assert all(
        "chicken" in d["name"].lower() and d["price"] * 2 <= 500
        for d in response["choices"][0]
    )
    assert not names(turn(server, h, "yes"))
    selected = turn(server, h, "add the first one")
    assert selected["preview"][0]["items"][0]["quantity"] == 2


def test_explicit_conflict_avoids_inference_and_safe_exclusion_works(
    server, monkeypatch
):
    monkeypatch.setenv("TWIGGY_MODEL", "stub")
    calls = []

    async def parse(*args):
        calls.append("parse")
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(Language, "parse", parse)
    h = auth(server, allergens=["egg"])
    r = turn(server, h, "egg fried rice please")
    assert "egg" in r["text"][0] and not calls and not names(r)
    assert "choices" in turn(server, h, "show me a light dinner without egg")
    assert calls == ["parse"]


def test_model_narration_failure_is_visible(server, monkeypatch):
    monkeypatch.setenv("TWIGGY_MODEL", "stub")

    async def fail(*args):
        raise httpx.ReadTimeout("offline")
        yield

    monkeypatch.setattr(Language, "recommend", fail)
    r = turn(server, auth(server), "show me dosa")
    assert r["model"][-1] == "Quick search · rules"
    assert r["choices"][0][0]["name"] in r["text"][0]
