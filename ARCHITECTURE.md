# Architecture

## Current build

```mermaid
flowchart LR
  Client[Official Python MCP client] -->|Streamable HTTP /mcp| Gate[BearerGate]
  Gate --> Tools[FastMCP tools]
  API[REST client] -->|Bearer| HTTP[FastAPI routes]
  Web[Same-origin browser] -->|Session cookie| HTTP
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
- Alembic upgrades the selected database at startup under a PostgreSQL advisory transaction lock. The baseline recognizes the Day 2 column layout and creates missing tables. A second revision adds logins. Switching from SQLite to PostgreSQL starts a separate dataset of accounts.

## Order contract

1. The order service reloads the authenticated account and checks every dish, the restaurant, quantity, diet, allergen tags and cumulative budget. The ETA assumes parallel preparation and one trip. The summary contains the account version, city, lines, prices, budget, ETA and total.
2. A preview lasts up to 300 seconds, capped at account expiry. Store only the digest of its random ID. On placement check the owner, ID, time, account version and recomputed summary. Even changing a quantity back to its previous value would advance the version.
3. Above INR 2,000 the first valid call issues an additional challenge. This saves a second digest and returns no order. The next call needs both IDs before the original deadline. A fresh preview replaces the pair.
4. SQLite uses BEGIN IMMEDIATE before reading checkout state, serializing writers. PostgreSQL locks the account row with SELECT FOR UPDATE. Both paths have been tested locally. The order insert, preview deletion and cart reset share a transaction. The unique owner/version pair is a second defense against duplicate receipts. Replays fail after consumption.
5. Read by order ID and owner. Use elapsed seconds since placement for PLACED (0), ACCEPTED (15), PREPARING (30), OUT_FOR_DELIVERY (45) and DELIVERED (60). A cancellation before second 45 persists as CANCELLED. The timeline survives restarts without a background worker. Push notifications would need a separate delivery mechanism.

## Remaining conversation work

Genie will call the same HTTP MCP interface as other clients. Persist explicit request constraints with the conversation and include them in checkout validation. Clarify ambiguous references. Display the preview and require an affirmative user turn before acting, plus a separate answer for the high-value challenge. Keep credentials and confirmation IDs out of client-facing traces.

The server can enforce possession of a valid preview. An independent external client controls its own UI, so the ID alone cannot prove that a human saw the preview. Genie must enforce its own turn boundary.
