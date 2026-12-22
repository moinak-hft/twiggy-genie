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

## Sign up and try the web app

Open [Twiggy Genie](http://127.0.0.1:8000/) in a browser. For a test login, register a fresh email with a unique 12–128 character password. No shared password, email verification or real payment is needed. Use sample details. Try Bengaluru, vegetarian, peanut excluded and a ₹500 budget. Enter a delivery label, then expand **Delivery pin**. Select the city centre, supply coordinates or opt in to browser location. Labels are for display. Only the pin sets the distance. Use the profile button to change it later.

For a reproducible example, use the pin 12.98349, 77.57642. Search for spicy dishes up to ₹299 in 12 minutes. The ₹272 D2114 dosa is at the pin. The same dish takes 20 simulated minutes from the default Bengaluru centre. Review, confirm, track and cancel from the cart. The current web app uses REST. The conversational MCP client is a later milestone.

| Endpoint | Behavior |
|---|---|
| POST /api/auth/signup | JSON email, password and profile. The profile has the eval fields below plus an address object with label, lat and lng. |
| POST /api/auth/login | JSON email and password. A new login replaces the previous session. |
| POST /api/auth/logout | Revokes the current session. |
| GET or PUT /api/profile | Read or replace the full delivery profile. A changed profile invalidates an earlier preview. |
| DELETE /api/cart | Clear the caller's cart, including before an incompatible profile change. |

Browser requests use an HttpOnly cookie and X-Twiggy-Client header. API callers omit that header to receive a bearer token for REST and MCP. Do not use a shared browser login for parallel tests.

## PostgreSQL and deployment

Set DATABASE_URL to your private PostgreSQL connection URL. The server supports postgresql:// and postgresql+psycopg:// via Psycopg 3. SQLite remains the local fallback. Startup runs Alembic migrations for the selected database. Switching URLs does not copy records between databases. Never upload the actual .env file.

The default tests use temporary SQLite files. To test PostgreSQL, set TWIGGY_TEST_DATABASE_URL to a separate PostgreSQL database with a name ending in _test and schema creation privileges. Run the same pytest command. The fixture creates a unique schema and removes that schema on teardown. Do not point tests at a production database.

The Dockerfile installs locked runtime dependencies and verifies the dataset during build. It requires PostgreSQL. On Railway, provision a PostgreSQL service, reference its DATABASE_URL in the app service, set REQUIRE_POSTGRES=1 and generate a public HTTPS domain. The app accepts RAILWAY_PUBLIC_DOMAIN or an explicit PUBLIC_HOST without a scheme. Use the [Railway CLI](https://docs.railway.com/cli/up) from this directory to deploy the working tree. The health check is /health. Verify the database field is postgresql, test in a signed-out browser, then run `uv run --locked python smoke.py https://YOUR-HOST`. A local server is not a submission URL.

## Get a test token

Each POST creates a fresh evaluation account with an empty cart and a bearer token valid for 24 hours. An address is optional here. Without it the simulator uses the city centre.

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
| Identity | Signup, login, logout, profile editing, evaluation tokens | Email verification and account recovery |
| Commerce | PostgreSQL, address-pin ETA, search, menus, cart adds/clear, checkout, tracking, cancellation | Individual line edits |
| MCP | search_restaurants, get_menu, add_to_cart, view_cart and the four checkout tools above, verified locally | Hosted HTTPS verification |
| Policy | City, open flag, diet, allergens, cumulative profile budget, description exclusion, checkout revalidation and an extra challenge above INR 2,000 | Persisted request-specific constraints and human approval in Genie |
| Genie | Protocol client in smoke.py and browser checkout using REST | Conversational agent, streaming trace, clarification and confirmation in chat |
| Evaluation | Local regression suite and MCP smoke check | End-to-end intent runner, metrics and deployed checks |

## Evaluation status

No end-to-end agent scores yet. The local suite exercises catalogue integrity, isolation, expiry, policy, concurrent placement, rollback and the HTTP protocol. MCP Inspector CLI 2.18.0 discovered all eight schemas and exercised preview, placement, tracking and cancellation locally. These checks do not measure natural-language understanding. Planned reporting includes success rate, constraint violations, average tool calls, latency and cost across the supplied intents.

## AI usage log

- 21 Dec 2026 — OpenAI Codex inspected the supplied data, proposed the architecture, generated the initial Python implementation, tests and documentation, and ran local checks. The runtime currently makes zero LLM calls.
- 21 Dec 2026 — Day 2 work began early. Codex implemented the order workflow and tests, checked the local MCP server with Inspector, and updated these notes. The checkout simulator uses no LLM.

- 22 Dec 2026 — Day 3 work began early. Codex added password authentication, pin-based ETA, PostgreSQL migrations, a browser interface and deployment files. Local tests covered SQLite, PostgreSQL and Edge. Public deployment is pending.

See [ARCHITECTURE.md](ARCHITECTURE.md) for data flow, assumptions and order guarantees.
