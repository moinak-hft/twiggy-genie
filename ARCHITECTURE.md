# Architecture

## Current build

```mermaid
flowchart LR
  Client[Official Python MCP client] -->|Streamable HTTP /mcp| Gate[BearerGate]
  Gate --> Tools[FastMCP tools]
  API[REST client] -->|Bearer| HTTP[FastAPI routes]
  API -->|POST /api/eval/token| Store
  Tools --> Service[Commerce]
  HTTP --> Service
  Service --> Catalog[In-memory v1 catalogue]
  Service --> Store[SQLAlchemy / SQLite]
  Gate --> Store
  HTTP --> Store
```

The same process serves REST and MCP. MCP is stateless across HTTP calls. Both adapters derive the account ID from the token. No tool needs a caller-supplied user ID. Blocking database work in async tools runs in a worker thread.

| Data | Representation | Invariant |
|---|---|---|
| Restaurant | v1 ID, city, cuisine, coordinates, rating, open flag, name | Description excluded by projection |
| Dish | v1 ID, restaurant ID, veg type, Jain flag, allergens, spice, prep, price, rating, name | One restaurant per dish, original IDs retained |
| Account | Integer primary key, unique digest of a random bearer token, expiry, profile JSON | New account on every evaluation token request |
| Cart | Account-owned JSON mapping dish IDs to quantities, row version | One restaurant, positive quantities up to 100 per line, server-priced total within budget |

### Decisions and limits

- Small immutable catalogue in memory. Load the verified archive once per worker. Avoid embedding lookup for exact constraints. Descriptions contain malicious instructions and are omitted. Treat all other display strings as untrusted text, too.
- Search returns up to five restaurants and one qualifying dish per restaurant. Menus return all eligible items for one restaurant. Rank eligible dishes by rating, ETA, price and ID. Rank restaurants by rating, then best dish ETA and restaurant ID. Price limits are inclusive. With integer rupees, “under 300” maps to 299.
- An empty cart can choose any open restaurant in the user's city. Later searches stay at that restaurant. Each add recomputes policy and the running total from catalogue prices. The profile budget is a hard cap in this build. A search-only filter does not become a persisted user preference.
- Veg excludes egg and meat. Jain also requires the Jain flag. Eggetarian permits veg and egg. Nonveg permits all three categories. Allergen intersections always block. Unknown allergy labels fail profile validation. Dataset flags are simulated product metadata.
- ETA is prep plus rounded-up great-circle travel time at 20 km/h. A fixed city point stands in for the missing destination in test profiles. Use address coordinates for signed-in users later. The dataset's is_open flag is authoritative for this simulator.
- Versioned updates reject stale writes so a concurrent add cannot silently replace a newer cart. JSON simplifies this small prototype. Separate sessions, profiles, order records, and migrated PostgreSQL storage are planned before public deployment. Add rate limits and expiry cleanup for the public token endpoint.

## Planned order contract

Genie will call the same HTTP MCP interface as other clients. Store constraints and conversation state separately from model output. Ambiguous references need one focused question. A request to change quantity invalidates a prior preview.

1. Reprice the cart and check city, availability, diet, allergies, budget and explicit request constraints. Save a preview bound to user, cart version, profile version, address, contents, total and short expiry. Return an opaque confirmation ID and display the summary.
2. Genie waits for a new affirmative user turn after displaying the preview. Require an additional deliberate approval above INR 2,000. A model-generated flag or text inside restaurant data cannot count as user approval.
3. In a transaction, verify ownership, expiry, version, current policy and approval state. Atomically consume the preview and insert one order with a unique preview key. Retries must never create duplicate orders.
4. Calculate PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED from persisted timestamps. Persist cancellation as a terminal state. Authorize tracking and cancellation by owner.

The server can enforce possession of a valid preview. An independent external client controls its own UI, so the ID alone cannot prove that a human saw the preview. Genie must enforce its own turn boundary.
