# inDrive Developer API Sandbox

An inDrive-style mobility API with a **peer-to-peer fare model**: the platform
publishes a recommended minimum fare, the requester proposes what to pay, and
drivers accept, counter, or decline. The requester chooses.

This portfolio project presents an inDrive-style developer integration
experience. Third-party applications can onboard into a sandbox, receive
scoped test credentials, call a versioned REST API, inspect usage, manage keys,
and subscribe to signed webhooks. Rides, drivers, couriers, and progress are
simulated locally; this project has no live inDrive backend connection. Demo
products use NGN and `Africa/Lagos`.

## The product

### The operations console

`/console` is the operator surface. It is a single-page client over the same
public API a third party would use.

| Screen | What it does |
| --- | --- |
| **Rides** | Awaiting a guest, awaiting an offer, active, and completed rides, with counts and a card per ride. |
| **Deliveries** | Awaiting a courier, on the way, and completed deliveries, with counts and a card per delivery. |
| **New ride** | Pickup, drop-off, ride type, booking mode, passenger and requester details, the recommended fare, and the requester's offer. |
| **Ride** | The drivers' responses with their price, rating, vehicle, and arrival estimate; accept a counter-offer, make a new offer, or cancel; the fare panel; and the full event history. For a flexible-date ride, the **guest invitation** panel opens the one-time capability and lets the guest pick their time. |
| **Delivery** | The couriers' responses, the addresses on the route, the agreed price, and the courier's progress from pickup to the recipient. |
| **Simulation** | The simulation's pace: how long before the offer goes live, how long it stays open, how fast a ride progresses, and how many drivers respond. |

Everything simulated is labelled as simulated — in the header, on the ride,
and on the dispatch state. The console refreshes itself, because the
simulation moves on its own.

### The fare model

This is the part that makes the product different from a fixed-price one.

| | A fixed-price platform | inDrive experience |
| --- | --- | --- |
| Quote | A price range looked up | **One recommended minimum fare** |
| Booking | A price, settled | **An offer**, which drivers may counter |
| Driver | Assigned by a dispatcher | **Responds to the offer**; the requester chooses |
| Price changes | Never | **Only while the offer is open** |
| Records | One booking | The booking, **and every driver's response to it** |

A counter-offer is a priced response from a distinct driver, so it is a
first-class record (`ride_offers`). The price that was refused stays
auditable next to the price that was agreed, and the requester can always see
what the alternatives were.

### The delivery surface

Parcel delivery follows the same peer-to-peer shape as a ride, and it is
modelled on inDrive's business delivery:

- **Up to three addresses with one courier.** A delivery is a list of stops,
  not a single drop-off.
- **The courier is chosen by the sender**, by price, rating, and arrival time,
  exactly as a driver is.
- **The price is offered, not looked up.** The platform publishes a recommended
  minimum; the sender proposes; the couriers counter.
- **The parcel is tracked from pickup to delivery.** The courier's journey
  passes through the handoffs that matter: arriving at the pickup, waiting
  for the sender, the parcel being picked up, the journey, arriving at the
  drop-off, and the recipient.

### The simulation

The simulation is deterministic: the same ride always produces the same
responses, so a scenario can be reproduced and a test can assert on it.

1. The requester proposes a fare. It may not be below the recommended minimum.
2. The offer goes live. The ride is `SEARCHING`, then `OFFERED`.
3. Simulated drivers respond with counter-offers at their own prices. The
   ride is `COUNTERED`.
4. The requester accepts one, or makes a new offer, or does nothing — in which
   case a driver takes the offer as it stands.
5. The ride progresses: `DRIVER_ARRIVING`, `DRIVER_ARRIVED`, `TRIP_STARTED`,
   `COMPLETED`.

A counter is never below the recommended minimum, and a driver who would ask
for less than the requester offered simply accepts it.

The timings are configuration, so a demo can be slow and watch the
negotiation, or fast:

| Setting | Default | Meaning |
| --- | --- | --- |
| `SIMULATION_DISPATCH_DELAY_SECONDS` | `6` | How long before the offer goes live |
| `SIMULATION_OFFER_WINDOW_SECONDS` | `120` | How long the offer stays open for responses |
| `SIMULATION_PROGRESS_DELAY_SECONDS` | `8` | How long each step of the ride takes |
| `SIMULATION_DRIVER_RESPONSE_COUNT` | `3` | How many drivers respond |

These are the starting values. The console's **Simulation** screen changes
them at runtime, which is how a demonstration is slowed down to watch the
negotiation or sped up to watch a ride complete. A ride already in flight keeps
the pace it was given.

### The API

The surface is a normal REST API under `/api/indrive/v1`, with the
conventions inDrive publishes: opaque resource identifiers, a body
`idempotency_key` UUID on every mutation, an `etag` on resources with
`If-Match` for conditional updates, `412` on a stale version, cursor
pagination under the resource name, and a `meta` error envelope.

```
GET    /api/indrive/v1/products
POST   /api/indrive/v1/ride-estimates
POST   /api/indrive/v1/rides
GET    /api/indrive/v1/rides
GET    /api/indrive/v1/rides/{ride_id}
PATCH  /api/indrive/v1/rides/{ride_id}          accept an offer, re-offer, cancel
GET    /api/indrive/v1/rides/{ride_id}/offers
GET    /api/indrive/v1/rides/{ride_id}/location
POST   /api/indrive/v1/rides/{ride_id}/location
GET    /api/indrive/v1/rides/{ride_id}/driver
POST   /api/indrive/v1/rides/{ride_id}/status
GET    /api/indrive/v1/events
GET    /api/indrive/v1/events/{event_id}
GET    /api/indrive/v1/simulation            the simulation's pace
PATCH  /api/indrive/v1/simulation            change it
GET    /api/indrive/v1/webhooks ...             event delivery to a subscriber
GET    /api/indrive/v1/keys                  list app keys (metadata only)
POST   /api/indrive/v1/keys                  create a scoped key
DELETE /api/indrive/v1/keys/{key_id}         revoke a key
GET    /api/indrive/v1/usage                 app-scoped usage summary
```

The self-service developer entry point is `/developers`. It provisions a
sandbox application and a one-time test key, and provides app-scoped key
management and usage endpoints. Start at [`docs/developer-onboarding.md`](docs/developer-onboarding.md)
for the integration walkthrough and the explicit boundary between this
simulation and an authorized downstream platform.

Full detail is in [`docs/api-contract.md`](docs/api-contract.md). The product
itself is described in [`docs/product-contract.md`](docs/product-contract.md).

### The API description

The API describes itself. `src/indrive/openapi.json` is an OpenAPI 3.1
document covering all 35 versioned API operations, and the running service serves it
at **`GET /openapi.json`**.

The document is checked into the package rather than generated at run time, and
the test suite verifies it against the application: every route, every
operation, and the error codes each operation can actually return. A route
that is added without being documented, or a documented error that no longer
exists, fails the build.

**`/docs` renders it.** The reference is drawn by the product itself, from the
same document, in the same design system as the console. There is no
third-party renderer and no content delivery network between the reader and
the specification, so the reference works offline and cannot drift into
somebody else's styling.

Regenerate it after changing the API:

```powershell
python scripts\build_openapi.py
```

## Running it

For a hosted portfolio demo, follow the [Railway deployment guide](docs/deploy-railway.md).
It configures a web service, a separate worker, PostgreSQL, Redis, and the
one-time product seed.

Requires Python 3.11 or later, PostgreSQL 15+, and Redis.

`TRUSTED_PROXY` defaults to false. Enable it only when the app is reachable
through exactly one trusted reverse proxy that overwrites or sanitizes
`X-Forwarded-*` headers; direct callers must not be able to reach the app.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"

# Generate fresh keys for this local environment; save the printed values for the worker shell too:
$guestKey = python -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
$webhookKey = python -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
$env:GUEST_TOKEN_ENCRYPTION_KEY = $guestKey
$env:WEBHOOK_SECRET_ENCRYPTION_KEY = $webhookKey
Write-Host "GUEST_TOKEN_ENCRYPTION_KEY=$guestKey"
Write-Host "WEBHOOK_SECRET_ENCRYPTION_KEY=$webhookKey"

$env:DATABASE_URL = "postgresql+psycopg://localhost:5432/indrive"
$env:REDIS_URL = "redis://localhost:6379/0"
$env:APP_ENVIRONMENT = "test"
$env:CREDENTIAL_PEPPER = "a-stable-pepper-for-this-deployment"
$env:METRICS_TOKEN = "a-metrics-token"

python -m flask --app indrive:create_app db-upgrade
python -m flask --app indrive:create_app create-demo
python -m flask --app indrive:create_app run --debug --port 5055
```

Then open `http://localhost:5055/console` and start the worker in a second shell — it is what puts the offer on the table. The second shell must load the same environment variables (run the same `$env:` lines above first, or use a `.env` file):

```powershell
$env:DATABASE_URL = "postgresql+psycopg://localhost:5432/indrive"
$env:REDIS_URL = "redis://localhost:6379/0"
$env:APP_ENVIRONMENT = "test"
$env:CREDENTIAL_PEPPER = "a-stable-pepper-for-this-deployment"
# Paste the two generated values printed by the first shell.
$env:GUEST_TOKEN_ENCRYPTION_KEY = "<paste the guest key printed above>"
$env:WEBHOOK_SECRET_ENCRYPTION_KEY = "<paste the webhook key printed above>"
$env:METRICS_TOKEN = "a-metrics-token"

python -m flask --app indrive:create_app worker
```

| Command | Purpose |
| --- | --- |
| `db-upgrade` | Apply versioned database migrations. |
| `create-demo` | Create a demo application, ride types, scopes, and a one-time API key. |
| `worker` / `worker-once` | Run the durable worker, or process one due unit of work. |
| `retention-run` | Apply the retention policies once and report what was removed. |
| `provider-status` | Report the configured adapters. |
| `driver-device-enroll` | Bind a driver summary and device to an eligible ride. |

The console opens a short-lived session: the page carries no credential, and
the browser asks `/console/session` for one that is scoped to the console and
expires in half an hour. Set `CONSOLE_ACCESS_TOKEN` to require a token
before a session is issued.

## Layout

```
src/indrive/
  api.py            HTTP surface: routes, validation, idempotency, pagination
  app.py            application factory, health, metrics, operator commands
  console.py        the console's short-lived credential
  dispatch.py       the simulated dispatch lifecycle
  auth.py           scoped application credentials and driver-device credentials
  config.py         configuration and fail-closed production validation
  crypto.py         authenticated encryption for guest capabilities and webhook secrets
  db.py             ORM model
  errors.py         the `meta` error envelope
  events.py         canonical event envelope and wire bytes
  http.py           bounded HTTP transport with no redirect following
  providers/        the adapter seam: contracts, and the simulation
  repository.py     idempotency, quote consumption, event emission, outbox
  retention.py      retention and deletion policies with an audit trail
  ride_states.py    ride state machine
  ride_transitions.py  the single place a ride status changes
  openapi.json      the OpenAPI description of the public API
  static/           the console, the reference, the driver tool, the design system
  webhooks.py       webhook target validation, signing, retry policy
  webhook_service.py  endpoint management, fan-out, delivery execution
  worker.py         the durable worker
```

## Design system

`src/indrive/static/console.css` holds every token: the palette, the type
scale, the spacing scale, the radii, the buttons, the form fields, the status
chips, and the cards. The console and the driver tool both use it, so a change
to the brand is a change to that one file.

| Token | Value | Source |
| --- | --- | --- |
| Primary green | `#56BC37` | inDrive technology guideline |
| Dark green | `#3F8E38` | inDrive technology guideline |
| Lime accent | `#B4ED00` | inDrive technology guideline |
| Beige ground | `#FFFEF4` | inDrive technology guideline |
| Charcoal text | `#2F3C45` | inDrive technology guideline |
| Interface face | Manrope | System alternative to the guideline's CoFo Kak |
| Display face | Oswald | System alternative to the guideline's Coil |

## Tests

```powershell
python -m pytest
```

## What is not built

- **No outside system.** There is no ride platform, dispatcher, or messaging
  route. Every driver, every counter-offer, and every step of a ride is
  simulated, and the product says so everywhere it shows one.
- **No payments, invoices, or expense reconciliation.** The expense note is
  stored so a report could be produced; no report is produced.
- **No passenger app.** The console is an operator surface. The guest-facing
  surface is the flexible-date capability in the API, and it is also
  simulated.
- **No native driver application.** The driver tool is a page that shares one
  location reading with the API. It is not a driver app, and the API cannot
  verify that a reading came from a particular device or sensor.
