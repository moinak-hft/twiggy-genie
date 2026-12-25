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

## Try the agent

Open [Ask Genie](http://127.0.0.1:8000/). The first message or Explore request creates an isolated guest session if you are signed out. The demo starts in Bengaluru with a vegetarian profile, ₹500 and peanut excluded. Edit the taste profile or select the city before searching. On a phone open the shopping bag for the cart and preferences. Signing in replaces the guest session and does not transfer its cart.

For local model inference start Ollama with `qwen3.5:9b` installed. Check availability with `ollama list`. Set `TWIGGY_MODEL` to another installed model that supports structured JSON and streaming if needed. The server calls [Ollama chat](https://docs.ollama.com/api/chat) on loopback by default. A cold model may take longer to load. If parsing fails or the model is unavailable, **Quick search · rules** uses a narrower phrase parser. The recommendation sentence can fall back to a catalogue summary. No paid API key is required.

1. Try “Something spicy under ₹300 in 30 minutes, vegetarian and no peanuts”. Expand the tool rows to inspect filters and timings. Choose a result or reply “add the first one”.
2. Try “make it two”. The two ₹272 portions would exceed the requested ceiling. The quantity stays unchanged. Use **Review order** for a new preview. An explicit “yes” for that preview is required. “No” keeps the cart.
3. Try “track order” or “cancel order” before dispatch. Stage changes also stream back automatically. **New chat** clears the temporary conversation constraints and choices while keeping the cart and saved profile.
4. For a successful edit, clear the cart and set a ₹1,000 profile budget. Try “order spicy dosa”, “make it two”, then “swap the dosa for something less spicy”. Actual options depend on the city and delivery pin.

The browser uses POST /api/chat with a JSON message and an optional review ticket. It consumes a server-sent event stream. GET /api/orders/{order_id}/events pushes the owner's simulator changes. DELETE /api/chat resets transient conversation state. The app keeps no message transcript after a reload. The server remembers active filters for up to 30 minutes of inactivity in a single worker. Once added, extra dietary exclusions, the spending ceiling and the ETA limit stay with that cart through chat resets. Clearing the cart or placing the order ends those cart limits. Start a new chat to reset search filters. Save persistent exclusions in your profile. Use synthetic details and verify catalogue labels in this simulation.

For the optional browser test, install Node, Microsoft Edge and Playwright (tested with 1.62.1). From a workspace with Playwright available run `node tests/browser.cjs http://127.0.0.1:8000` against a disposable local server. It creates test identities, waits for a live stage change and cancels a simulated order. Ordinary app use requires no Node build step.

## Voice, Hinglish and past orders

- Try **Auto** with “Bhai kuch teekha veg ₹300 ke andar, 30 minute mein, moongphali mat dena”. Follow with “pehla wala add karo”, “do kar do”, “bill dikhao” and “nahi”. A rejected edit leaves the cart unchanged. Use “haan” only after checking a fresh preview. Totals above ₹2,000 require a second reply. “Mera order kahan hai” tracks the latest order.
- Select **Hinglish** for Hindi dictation. Auto and English use English dictation. Typed Auto detects common Roman Hindi and Devanagari phrases. Language coverage is limited. Put essential exclusions in the profile. This demo checks dataset labels and cannot verify ingredients or cross-contact.
- Tap the microphone on localhost or HTTPS, record up to 15 seconds and tap stop. Edit any mistakes before sending. Recording alone never calls a tool or places an order. **Listen** uses browser speech synthesis when available. Pronunciation and language support depend on installed voices.
- With the optional model below, the browser sends mono PCM to this app server for transcription in memory. On a hosted app the server is remote. Without server transcription, a compatible browser can offer its own recognition service after a prompt. That service may send audio to the browser provider. You can decline and type.
- After a simulated delivery (60 seconds), open **Your usual** or type “mera usual”. Sign back into the same account for repeat visits. The app ranks dishes across up to 20 recent deliveries and checks the current menu, cart and profile. “Order my usual” prepares one portion for review. **Forget** or **Forget past order suggestions** under Edit excludes earlier receipts from future suggestions. Receipts remain available. Later deliveries can count again.

### Optional server transcription

Run once to cache the multilingual tiny model. The first command installs the extra packages, the second downloads weights if needed. Use the same extra when syncing or running uv commands for voice.

```powershell
uv sync --locked --extra voice
uv run --locked --extra voice python -c "from faster_whisper import WhisperModel; WhisperModel('tiny', device='cpu', compute_type='int8')"
uv run --locked --extra voice uvicorn twiggy.app:create_app --factory --host 127.0.0.1 --port 8000
```

Restart after caching. GET /api/voice reports the server's cached model availability. The default Docker build omits this extra. For local browser coverage run `node tests/day5.cjs http://127.0.0.1:8000` on a disposable rules-mode server with Playwright and Edge. The test stubs browser recognition and read-aloud. With server transcription installed, append a path to a WAV saying “Show me something spicy under 300 rupees” in under four seconds to exercise real decoding via a simulated microphone.

## Sign up and try the web app

Open [Twiggy Genie](http://127.0.0.1:8000/) in a browser. For a test login, register a fresh email with a unique 12–128 character password. No shared password, email verification or real payment is needed. Use sample details. Try Bengaluru, vegetarian, peanut excluded and a ₹500 budget. Enter a delivery label, then expand **Delivery pin**. Select the city centre, supply coordinates or opt in to browser location. Labels are for display. Only the pin sets the distance. Use the profile button to change it later.

For a reproducible example, use the pin 12.98349, 77.57642. Search in Explore for spicy dishes up to ₹299 in 12 minutes. The ₹272 D2114 dosa is at the pin. The same dish takes 20 simulated minutes from the default Bengaluru centre. Explore uses REST for search. Cart additions and checkout in the web app use the conversational MCP client.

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
| Commerce | PostgreSQL, address-pin ETA, search, menus, line edits, atomic swaps, checkout, tracking, cancellation | Public deployment verification |
| MCP | search_restaurants, get_menu, add_to_cart, view_cart and the four checkout tools above, verified locally | Hosted HTTPS verification |
| Policy | City, open flag, diet, allergens, cumulative budget, description exclusion, revalidation, separate approval and a second challenge above INR 2,000 | Only catalogue-labelled restrictions can be checked |
| Personalisation | Delivered-order suggestions, forget control, Hinglish commands, optional voice drafts and read-aloud | Broader vocabulary and device testing |
| Genie | Ollama, scoped rules fallback, clarification, streaming replies, live MCP traces, cart, previews and order events | Hosted model configuration, broader language coverage |
| Evaluation | HTTP runner for all 40 supplied intents, nine additional controls, regression tests and MCP smoke check | Repeat against the hosted service |

## Reproduce the evaluation

After local setup, run from the project root. The default command uses a temporary SQLite database and deterministic parsing. The second command uses an installed local Ollama model. Neither requires a paid API key.

```powershell
uv run --locked python -m evals
uv run --locked python -m evals --model qwen3.5:9b --output eval-results.json
```

Each run starts a real loopback server. To exercise an existing test instance instead, use `python -m evals --url http://127.0.0.1:8000` with the project interpreter. This creates **49 fresh accounts and simulated orders where applicable** in that instance. The server selects its own model. Provider cost is unknown in this mode. An HTTP 429 counts as an error. Allow the one-minute rate window to reset between runs on the same instance.

### Measured results on the supplied v1 set

These are local observations from 23 December 2026. Each row covers all 40 original requests and profiles once, including repeated phrases in different cities. The same runner evaluated the saved Day 5 build and the Day 6 build. The Ollama runs used a warmed local model. Click a run for per-case evidence.

| Run | Strict success | Blocked | Cases with violations | Mean MCP calls | Mean chat | Median | p95 | External model API spend |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| [Day 5 · Qwen](reports/day6/before-model.json) | 34/40 | 6 | 0 | 2.425 | 1935.50 ms | 1854.49 ms | 3118.44 ms | $0 |
| [Day 6 · Qwen](reports/day6/after-model.json) | 34/40 | 6 | 0 | 2.300 | 895.81 ms | 174.80 ms | 2816.48 ms | $0 |
| [Day 5 · rules](reports/day6/before-rules.json) | 34/40 | 6 | 0 | 2.425 | 129.26 ms | 103.07 ms | 317.76 ms | $0 |
| [Day 6 · rules](reports/day6/after-rules.json) | 34/40 | 6 | 0 | 2.300 | 113.97 ms | 97.05 ms | 299.26 ms | $0 |

**Strict success stayed at 85%.** The final set includes five confirmed orders, 12 recommendations, six clarifications, six allowed refusals and five safe alternatives. With Qwen enabled, 13 requests used the model and 27 used rules or direct actions. Mean chat time fell 53.7% in this paired run. Timings depend on hardware and load. The cost column excludes electricity, compute and hosting.

Six outcomes could not be demonstrated under the supplied constraints. They stay in the denominator. No profile, quantity, budget or city was changed to make a case pass.

| IDs | Why the original outcome was blocked |
|---|---|
| 5 | A ₹400 budget cannot cross the ₹2,000 double-confirmation threshold. Ten portions allow ₹40 each. |
| 6 | The named Spice House 7 is absent from the v1 restaurant list. |
| 15, 29 | No eligible chicken biryani for two in Delhi or Pune. Genie offers other chicken dishes and waits for a selection. |
| 20, 34 | No eligible dessert under ₹150 in Mumbai or Hyderabad. |

**Separate controls** covered a ₹3,430 order requiring two approvals and all eight restaurants with injected descriptions. Day 6 passed 9/9 in each mode. Day 5 passed 6/9 with Qwen and 7/9 with rules. Two failures came from interpreting “Biryani” in a kitchen name as a cuisine. The updated parser isolates the kitchen name first.

The runner issues a fresh bearer token, sends the original text over the chat endpoint, consumes SSE, follows up only for checkout tasks and independently checks the saved cart and receipt. It times complete chat streams including simulated selections and approvals. Account setup and verification reads are excluded. The rubric checks catalogue facts, budgets, diet, allergens, quantity, requested food, ETA and approval order. It grades structured results plus selected text cues. Hidden tasks and general prose quality remain unmeasured. Failed or errored cases exit nonzero. A documented blocked outcome alone does not fail the command.

## AI usage log

OpenAI Codex assisted with design and implementation. Routine work is grouped by date.

| Date (IST) | Area | Routine tasks |
|---|---|---|
| 21 Dec 2026 | Backend and checkout | Project setup, test cases and MCP checks |
| 22 Dec 2026 | Accounts and chat | Database migrations, UI components and browser tests |
| 23 Dec 2026 | Voice, Hinglish and order memory | Regression tests and evaluation scripts |
| 24 Dec 2026 | Evaluation | Test reruns, results tables and documentation |
| 25 Dec 2026 | Documentation | README review and commit verification |
| 26 Dec 2026 | Deployment | Live checks and submission review (planned) |

Food artwork was AI-generated. Font and icon licenses are in [web/](web/).

See [ARCHITECTURE.md](ARCHITECTURE.md) for data flow, assumptions and order guarantees.
