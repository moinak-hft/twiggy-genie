# Twiggy Genie

A food ordering prototype for India AI Open Round 2. Search menus, build a private cart, approve a simulated order, track it or cancel before dispatch. REST and all eight Model Context Protocol (MCP) tools share the same backend. No payment or real delivery takes place.

## Run locally

Use [uv](https://docs.astral.sh/uv/) with Python 3.12. Run from the repository root in PowerShell.

```powershell
uv sync --locked
uv run --locked python -m twiggy.catalog
uv run --locked pytest -q -s
uv run --locked uvicorn twiggy.app:create_app --factory --host 127.0.0.1 --port 8000
```

The catalogue command downloads the [organizer's v1 ZIP](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip) if missing and checks its SHA-256 digest. The server loads 120 restaurants and 3,000 dishes into memory. No model key is needed. SQLite stores local accounts and carts in `twiggy.db`. See [.env.example](.env.example) for optional settings. Supply them as process environment variables or pass `--env-file .env` to Uvicorn.

Open [API docs](http://127.0.0.1:8000/docs) or [health](http://127.0.0.1:8000/health). From a second terminal in this folder, run the real MCP client.

```powershell
uv run --locked python smoke.py
```

It creates a fresh evaluation user, initializes MCP, lists schemas and exercises all eight tools. For sample 1 it supplies the filters directly. Expected first match is D2114 at INR 272 with a simulated ETA of 20 minutes. D0010 must fail for this profile. The script simulates consent for this test account, checks that replay fails, then tracks and cancels the order.

## Get a test token

No shared login. Each POST creates a new test account with an empty cart and a bearer token valid for 24 hours. Human signup and login are pending.

```powershell
$base = "http://127.0.0.1:8000"
$profile = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$session = Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType "application/json" -Body $profile
$headers = @{ Authorization = "Bearer $($session.token)" }
Invoke-RestMethod -Uri "$base/api/restaurants?min_spice=4&max_price=299&max_eta_minutes=30" -Headers $headers | ConvertTo-Json -Depth 8
Invoke-RestMethod -Method Post -Uri "$base/api/cart" -Headers $headers -ContentType "application/json" -Body '{"dish_id":"D2114","quantity":1}'
Invoke-RestMethod -Uri "$base/api/cart" -Headers $headers
```

For an MCP client, choose Streamable HTTP, URL `http://127.0.0.1:8000/mcp`, and the same `Authorization: Bearer <token>` header on each request. Keep credentials out of screenshots and commits. Set PUBLIC_HOST to the exact external hostname when deploying behind HTTPS.

## Checkout contract

| MCP tool | REST equivalent | Input and result |
|---|---|---|
| preview_order | POST /api/orders/preview | No arguments. Returns items, total, version, city, ETA, confirmation_id, expires_at and requires_second_confirmation. |
| place_order | POST /api/orders | Supply confirmation_id after approval. Only PLACED with an order_id means success. |
| track_order | GET /api/orders/{order_id} | Pass order_id to read the saved receipt and current status. |
| cancel_order | POST /api/orders/{order_id}/cancel | Pass order_id before dispatch. Repeating a cancellation returns the same receipt. |

Show the preview to the user. After a fresh affirmative answer, call place_order with its ID. Above INR 2,000 the first call returns REQUIRES_SECOND_CONFIRMATION and a second_confirmation_id. Display the full amount and ask again. Only after a second affirmative answer, repeat place_order with **both** the original confirmation_id and second_confirmation_id. An external client controls its own dialogue. The server enforces the sequence and values, but cannot verify human intent by itself.

IDs are private, specific to the account and valid for at most five minutes. A new preview replaces the previous one. If the cart or profile changes, request a new preview and obtain approval again. A successful placement clears the cart. The accelerated simulator advances every 15 seconds, independently of the displayed food ETA. Tracking returns PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED. Cancellation is allowed until OUT_FOR_DELIVERY. Times are Unix seconds.

For a hands-on check, first run the test-token commands above. This example uses the single INR 272 item and prompts before submitting it.

```powershell
$preview = Invoke-RestMethod -Method Post -Uri "$base/api/orders/preview" -Headers $headers
$preview | Select-Object items,total,city,eta_minutes,expires_at
if (!$preview.requires_second_confirmation -and (Read-Host 'Place this simulated order? Type yes') -eq 'yes') {
    $body = @{ confirmation_id = $preview.confirmation_id } | ConvertTo-Json
    $order = Invoke-RestMethod -Method Post -Uri "$base/api/orders" -Headers $headers -ContentType 'application/json' -Body $body
    if ($order.status -eq 'PLACED') {
        $url = "$base/api/orders/$($order.order_id)"
        Invoke-RestMethod -Uri $url -Headers $headers
    }
}
```

Repeat the last GET to see progress. To cancel instead, run `Invoke-RestMethod -Method Post -Uri "$url/cancel" -Headers $headers` before dispatch.

## Feature status

| Area | Implemented | Remaining |
|---|---|---|
| Identity | POST /api/eval/token, four diets, per-user access | Signup, login, editable address and preferences |
| Commerce | Search, menus, cart adds, checkout, tracking, cancellation | Cart edits and user coordinates |
| MCP | search_restaurants, get_menu, add_to_cart, view_cart and the four checkout tools above, verified locally | Hosted HTTPS verification |
| Policy | City, open flag, diet, allergens, cumulative profile budget, description exclusion, checkout revalidation and an extra challenge above INR 2,000 | Persisted request-specific constraints and human approval in Genie |
| Genie | Protocol client in smoke.py | Web agent, streaming trace, clarification, explicit confirmation and live cart |
| Evaluation | Local regression suite and MCP smoke check | End-to-end intent runner, metrics and deployed checks |

## Evaluation status

No end-to-end agent scores yet. The local suite exercises catalogue integrity, isolation, expiry, policy, concurrent placement, rollback and the HTTP protocol. MCP Inspector CLI 2.18.0 discovered all eight schemas and exercised preview, placement, tracking and cancellation locally. These checks do not measure natural-language understanding. Planned reporting includes success rate, constraint violations, average tool calls, latency and cost across the supplied intents.

## AI usage log

- 21 Dec 2026 — OpenAI Codex inspected the supplied data, proposed the architecture, generated the initial Python implementation, tests and documentation, and ran local checks. The runtime currently makes zero LLM calls.
- 21 Dec 2026 — Day 2 work began early. Codex implemented the order workflow and tests, checked the local MCP server with Inspector, and updated these notes. The checkout simulator uses no LLM.

See [ARCHITECTURE.md](ARCHITECTURE.md) for data flow, assumptions and planned order guarantees.
