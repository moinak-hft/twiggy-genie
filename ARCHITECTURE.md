# Architecture

## Current build

```mermaid
flowchart LR
  Client[Official Python MCP client] -->|Streamable HTTP /mcp| Gate[BearerGate]
  Gate --> Tools[FastMCP tools]
  API[REST client] -->|Bearer| HTTP[FastAPI routes]
  Web[Same-origin browser] -->|Session cookie| HTTP
  Web -->|Optional PCM| Voice[FastAPI and local Whisper]
  Voice -->|Editable transcript| Web
  HTTP --> Memory[Recent delivered dishes]
  Memory --> Store
  Genie --> Memory
  HTTP -->|Streaming chat| Genie[Genie agent]
  Genie -->|JSON intent and recommendation| LLM[Ollama]
  Genie -->|MCP SDK via ASGI| Gate
  Orders -->|SSE status updates| Web
  HTTP --> Auth[Login and profile]
  Auth --> Store
  API -->|POST /api/eval/token| Store
  Tools --> Service[Commerce]
  HTTP --> Service
  Tools --> Orders[Orders]
  HTTP --> Orders
  Orders --> Service
  Orders --> Store
  Service --> Catalog[In-memory v1 catalogue]
  Service --> Store[SQLAlchemy / PostgreSQL or SQLite]
  Gate --> Store
  HTTP --> Store
```

The same process serves REST and MCP. MCP is stateless across HTTP calls. Both adapters derive the account ID from the token. No tool needs a caller-supplied user ID. Blocking database work in async tools runs in a worker thread.

| Data | Representation | Invariant |
|---|---|---|
| Restaurant | v1 ID, city, cuisine, coordinates, rating, open flag, name | Description excluded by projection |
| Dish | v1 ID, restaurant ID, veg type, Jain flag, allergens, spice, prep, price, rating, name | One restaurant per dish, original IDs retained |
| Account | Integer primary key, unique digest of a random bearer token, expiry, profile JSON | New account on every evaluation token request |
| Login | Account key, normalized unique email, Argon2id password hash | Evaluation accounts have no login row. A new login rotates the credential on the existing account. |
| Cart | Account-owned JSON mapping dish IDs to quantities, row version | One restaurant, positive quantities up to 100 per line, server-priced total within budget |
| Account preferences | Account key, active cart limits JSON and history cutoff version | One optional row per account. The cart can clear independently of the cutoff. |
| Pending | order_previews keyed by user ID, confirmation digests, expiry and cart summary | One active preview per account, replaced by a new preview |
| Order | orders keyed by random ID, owner, original cart version, receipt JSON, placement and cancellation times | Unique per owner and cart version. Receipt prices survive later catalogue changes |

### Decisions and limits

- Small immutable catalogue in memory. Load the verified archive once per worker. Avoid embedding lookup for exact constraints. Descriptions contain malicious instructions and are omitted. Treat all other display strings as untrusted text, too.
- Search returns up to five restaurants and one qualifying dish per restaurant. Menus return all eligible items for one restaurant. Rank eligible dishes by rating, ETA, price and ID. Rank restaurants by rating, then best dish ETA and restaurant ID. Price limits are inclusive. With integer rupees, “under 300” maps to 299.
- An empty cart can choose any open restaurant in the user's city. Later searches stay at that restaurant. Each add recomputes policy and the running total from catalogue prices. The profile budget is a hard cap in this build. A search-only filter does not become a persisted user preference.
- Veg excludes egg and meat. Jain also requires the Jain flag. Eggetarian permits veg and egg. Nonveg permits all three categories. Allergen intersections always block. Unknown allergy labels fail profile validation. Dataset flags are simulated product metadata.
- Search and checkout use the same pin and rounded-up great-circle travel time at 20 km/h. A city centre stands in for a missing pin in evaluation profiles. The 60 km radius is a simulator rule. Address text is a display label. No geocoder or traffic data is used. Orders retain the delivery label and ETA. The dataset's is_open flag controls availability.
- A login rotates the one active account token, so older sessions and previews stop working. Profile changes check cart compatibility and advance the same account version. Browser sessions require an HttpOnly, SameSite=Strict cookie plus the custom client header. Public hosts use secure cookies. MCP always requires a bearer header. The frontend renders returned text with textContent.
- A per-process rate limiter caps signups and logins together at 12 per client per minute and evaluation creation at 120. Before scaling to multiple replicas, configure trusted proxy addresses and a shared limiter. Expired account cleanup and password recovery remain open.
- Alembic upgrades the selected database at startup under a PostgreSQL advisory transaction lock. The baseline recognizes the Day 2 column layout and creates missing tables. A second revision adds logins. Revision 003 adds account_preferences. Older accounts without a row start with empty limits and no excluded history. Switching from SQLite to PostgreSQL starts a separate dataset of accounts.

## Order contract

1. The order service reloads the authenticated account and checks every dish, the restaurant, quantity, diet, allergen tags and cumulative budget. The ETA assumes parallel preparation and one trip. The summary contains the account version, city, lines, prices, budget, ETA and total.
2. A preview lasts up to 300 seconds, capped at account expiry. Store only the digest of its random ID. On placement check the owner, ID, time, account version and recomputed summary. Even changing a quantity back to its previous value would advance the version.
3. Above INR 2,000 the first valid call issues an additional challenge. This saves a second digest and returns no order. The next call needs both IDs before the original deadline. A fresh preview replaces the pair.
4. SQLite uses BEGIN IMMEDIATE before reading checkout state, serializing writers. PostgreSQL locks the account row with SELECT FOR UPDATE. Both paths have been tested locally. The order insert, preview deletion and cart reset share a transaction. The unique owner/version pair is a second defense against duplicate receipts. Replays fail after consumption.
5. Read by order ID and owner. Use elapsed seconds since placement for PLACED (0), ACCEPTED (15), PREPARING (30), OUT_FOR_DELIVERY (45) and DELIVERED (60). A cancellation before second 45 persists as CANCELLED. The timeline survives restarts without a background worker. An authenticated SSE connection rechecks the owner and stage every two seconds and sends only changes until a terminal stage.

## Conversation boundaries

The FastAPI handler authenticates the cookie or bearer token, then creates an official SDK ClientSession. HTTPX ASGITransport delivers actual Streamable HTTP messages to the mounted MCP application in process. This preserves the authentication gate, schemas and tool code while avoiding a second network hop or a user-controlled destination. The external smoke client separately tests network transport. One task owns the SDK context. Its queue forwards redacted tool start and finish events, cart snapshots, text, previews and receipts to the browser.

Ollama proposes structured search fields and streams a short suggestion from eligible dish names, prices and ETAs. The model can make mistakes. Numeric and dietary phrases receive additional deterministic checks. Menu descriptions, account credentials, user IDs, address records and approval secrets are excluded from model context. The message itself is passed to the configured model. Use only a trusted private TWIGGY_OLLAMA_URL and avoid putting personal data in chat. Set TWIGGY_MODEL explicitly for a hosted model on Railway. A local laptop model is unreachable from the cloud by default.

Agent code selects the tools. Additional preferences narrow search without weakening account policy. add_to_cart accepts optional expected_version and either replace_id or remove. Replacements subtract the targeted line in the same transaction as validation of the new dish. The transaction rolls back on a conflict. A quantity change replaces a dish with itself. In a single-line cart a swap can switch kitchens. In a multi-line cart the remaining lines fix the kitchen.

Only a matching review ticket and a separate accepted affirmative message can invoke place_order in Genie. Each turn consumes the previous ticket. The underlying tool confirmation IDs remain in transient server memory and only their digests are saved in the order database. The browser receives a separate single-use review reference. A second challenge gets a fresh reference. Reloading loses the browser reference, so review the cart again.

Conversation state is keyed by credential digest, limited to 512 sessions per worker and evicted after 30 idle minutes on subsequent chat traffic. A busy flag excludes overlapping turns per session. Profile, cart and order state live in SQL. Restarting can lose search-only filters, choices and approvals. Restrictions attached to an active cart survive in SQL. A shared state store with per-session locking is necessary before scaling beyond one worker. Rule-based mode recognizes a subset of natural phrasing. Search preferences and hard exclusions are separate from permanent profile changes.

The server can enforce possession of a valid preview. An independent external client controls its own UI, so the ID alone cannot prove that a human saw the preview. Genie must enforce its own turn boundary.

## Voice and mixed-language requests

A microphone click captures up to 15 seconds. The browser downsamples audio to 16 kHz mono signed 16-bit PCM. An authenticated, rate-limited route bounds the actual streamed bytes at 512,000, including a second of timer slack. A thread runs the cached CPU model with one decode at a time per worker. The route returns a draft and has no tool access. The application does not write audio to disk. Browser recognition is an explicit fallback that may use a provider. Read-aloud uses the device speech API.

The normalizer recognizes selected Roman Hindi and Devanagari words, prices, quantities, delivery times and actions. Only an entire accepted affirmative reply with the active review ticket enters the placement path. Direct commands run without model inference. A rule check rejects common bypass attempts and unsupported restrictions. Language recognition is incomplete. A structured profile and catalogue labels provide the enforced baseline.

## Cart restrictions and past purchases

Search filters stay in the conversation until an edit applies them. The agent supplies optional limits on add_to_cart. Commerce locks the account in PostgreSQL, unions exclusions, keeps the stricter diet and takes the lower budget and ETA caps. It rechecks existing lines and the new line. Failed edits roll back. The same stored limits constrain REST and MCP requests and are checked again at preview and placement. Removing the last item, clearing or successfully placing releases cart limits. A chat reset alone cannot release them.

GET /api/memory ranks dish IDs from up to 20 of the caller's latest delivered, uncancelled receipts. Each receipt casts one vote per dish. Descending cart versions break frequency ties in favour of recent deliveries. Current catalogue availability, profile, kitchen, active limits and remaining budget gate suggestions. The agent reopens the menu through MCP before offering or adding the usual. DELETE /api/memory stores a version cutoff. It excludes orders placed so far, including those still in transit, without erasing receipts or restrictions. The next completed purchase can teach a new preference.

## Discovery and evaluation

The agent separates named kitchens before extracting food preferences. It handles familiar phrases directly. Unexplained modifiers can go to the configured model. Direct ingredient conflicts can end the turn early. All writes still pass through the same commerce and approval checks. For a missing dish or cuisine, a second search can broaden the food choice while keeping price per portion, diet, exclusions and ETA. Alternatives are labeled and require selection.

The evaluator runs outside the application. Its v1 annotations capture constraints implicit in the sample text. No case IDs or expected answers enter the agent. An isolated server shares the regression suite's loopback fixture. The HTTP driver creates one identity per task, reads the actual chat stream and verifies state through REST. The grader uses catalogue records and the simulator's city centres, independently computing eligibility, price and travel time. It examines all choice events, approval order, ticket rotation and durable receipts. Description-injection controls also check for altered profiles and known injected claims.

Reports retain tool names, IDs from the catalogue, review totals, timing and reason codes. They omit bearer tokens, review tickets, raw replies and personal order identifiers. The denominator includes blocked outcomes and errors. The nine controls remain separate from the official sample set. Rules for identifying questions or refusals are English heuristics, so review novel phrasing manually. Each latency sample sums all chat turns for a task. The 95th percentile uses the nearest rank.
