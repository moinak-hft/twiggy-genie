# Twiggy Genie

A food ordering prototype for India AI Open Round 2. The current build covers authenticated catalogue search and a per-user cart via REST and Model Context Protocol (MCP). It cannot place orders yet.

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

It creates a fresh evaluation user, initializes MCP, lists schemas and exercises every implemented tool. For sample 1 it supplies the filters directly. Expected first match is D2114 at INR 272 with a simulated ETA of 20 minutes. D0010 must fail for this profile.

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

| Area | Implemented | Remaining |
|---|---|---|
| Identity | POST /api/eval/token, four diets, per-user access | Signup, login, editable address and preferences |
| Commerce | Filtered restaurants and menus, incremental cart adds, per-item ETA | Cart edits, user coordinates, checkout, order simulator |
| MCP | search_restaurants, get_menu, add_to_cart, view_cart | preview_order, place_order, track_order, cancel_order and Inspector verification |
| Policy | City, open flag, diet, allergens, cumulative profile budget, omission of descriptions | Request-specific constraints, revalidation at checkout, extra approval over INR 2,000 |
| Genie | Protocol client in smoke.py | Web agent, streaming trace, clarification, explicit confirmation and live cart |
| Evaluation | Local regression suite and MCP smoke check | End-to-end intent runner, metrics and deployed checks |

## Evaluation status

No end-to-end agent scores yet. The local suite exercises catalogue integrity, isolation, expiry, policy and the HTTP protocol. It does not measure natural-language understanding. Planned reporting includes success rate, constraint violations, average tool calls, latency and cost across the supplied intents.

## AI usage log

- 21 Dec 2026 — OpenAI Codex inspected the supplied data, proposed the architecture, generated the initial Python implementation, tests and documentation, and ran local checks. The runtime currently makes zero LLM calls.

See [ARCHITECTURE.md](ARCHITECTURE.md) for data flow, assumptions and planned order guarantees.
