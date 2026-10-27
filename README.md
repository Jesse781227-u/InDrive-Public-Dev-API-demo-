# inDrive Open API Nigeria

> **A personal concept project.** This is a personal project by an independent
> developer. It shows how inDrive could offer a public API to developers in
> Nigeria. It is **not an inDrive product**, it is not affiliated with or
> endorsed by inDrive, and no inDrive system is connected to it: every ride,
> driver, courier, and price is produced by a local simulation. The inDrive
> name and logo are trademarks of their owner and are used here only to
> illustrate the concept.

What would a public inDrive API for Nigerian developers look like? This is a
working answer: a developer portal, a REST API, signed webhooks, and an
operations console. Hotels, online stores, and logistics startups across
Nigeria could use it to build inDrive rides and parcel
deliveries into their own products.

It keeps the part that makes inDrive different. The platform publishes a
**recommended minimum fare**, the requester **offers** what to pay, and
drivers **accept, counter, or decline**. The requester chooses.

## The concept statement is a requirement

The product is deliberately presented in inDrive's visual language, because
that is the pitch. So it says what it is everywhere a person or a client can
reach it:

| Surface | What it carries |
| --- | --- |
| Every page (portal, console, API reference, driver tool) | A banner that can't be hidden: *Personal concept project. Not an inDrive product…* |
| Every HTTP response | An `X-Concept-Notice` header |
| The OpenAPI document | The full statement in `info.description` and `info.x-concept-notice` |
| A sandbox key | Issued only after the developer confirms they understand it is a concept |
| `/about` | The full statement, and what is real and what is simulated |

The wording lives once, in `src/rideops/concept.py`, and `tests/test_portal.py`
fails if any surface drops it.

## The developer portal

| Page | What it does |
| --- | --- |
| `/` | The pitch: the negotiated fare, what a Nigerian business could build, and the API's conventions. |
| `/developers/quickstart` | A first ride in five calls, in curl, JavaScript, and Python. The examples point at the deployment serving them, and a test follows them call by call. |
| `/developers/keys` | A self-serve sandbox key: no account, valid for 30 days, limited to 5 per hour from one address. |
| `/developers/webhooks` | Registering an endpoint, verifying the signature, and the full event catalogue. |
| `/docs` | The API reference: an overview, and one page per section (`/docs/products`, `/docs/rides`, `/docs/guests`, `/docs/deliveries`, `/docs/events`, `/docs/webhooks`, `/docs/simulation`). |
| `/about` | What the project is and is not. |

### The design

The portal follows inDrive's own web design: short sentence-case headlines set
heavy, image-led cards with large radii, pill buttons, lime as the accent, dark
sections for emphasis, a repeated call to action, and a dense dark footer.

- **Animation** uses [Motion](https://motion.dev) 11.11.13, the engine behind
  Framer Motion, in its plain-JavaScript form, since the portal is not a React
  app. It is loaded from jsDelivr with a subresource-integrity hash. The hero
  plays a live negotiation on a phone, sections rise into view, the numbers
  count up, and the photograph drifts. Everything is visible without the
  script, and nothing moves for a reader who asks for reduced motion.
- **Photographs** are free under the Unsplash License, each chosen to show
  what it stands for, served by Unsplash and credited on the image and on
  `/about`.
- **The hero** shows the API inside another business's app: a made-up
  hotel, The Palmview, books an airport pickup for a guest. The front desk
  offers a fare, drivers accept or counter, a driver is chosen, waits at
  Arrivals, drives the guest to the hotel, and the ride completes. Beside the
  phone, the call or webhook behind each step is shown.
- **Horizontal panels.** Two sections (the airport pickup step by step, and
  the use cases) move sideways as the page scrolls down, held in the middle
  of the screen below the header, never pinned to the top. On a phone, other
  card grids become rows to swipe through instead of long stacks.
- **Illustrations and icons** were drawn for this project. inDrive's logo is
  used, as a deliberate choice for the concept; inDrive's own photographs and
  illustrations are not.

## Made for Nigeria

- **Naira, in kobo.** Every price is an integer in minor units: ₦1,500 is
  `150000`. The sandbox ride's recommended minimum is ₦1,500, a parcel's ₦2,000.
- **Africa/Lagos** time for booked and flexible rides.
- **Nigerian mobile numbers**, written the local way or the international way:
  `0803 123 4567`, `2348031234567`, and `+2348031234567` are all accepted and
  stored as `+2348031234567`. Numbers from outside Nigeria are refused.
- **Local routes, drivers, and vehicles.** The console has sample routes in
  Nigeria. The simulated drivers drive Corollas and Camrys,
  and the couriers ride Bajaj Boxers.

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

| | A fixed-price platform | inDrive Open API Nigeria |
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

The surface is a normal REST API under `/api/ride-ops/v1`, with the
conventions inDrive publishes: opaque resource identifiers, a body
`idempotency_key` UUID on every mutation, an `etag` on resources with
`If-Match` for conditional updates, `412` on a stale version, cursor
pagination under the resource name, and a `meta` error envelope.

```
GET    /api/ride-ops/v1/products
POST   /api/ride-ops/v1/ride-estimates
POST   /api/ride-ops/v1/rides
GET    /api/ride-ops/v1/rides
GET    /api/ride-ops/v1/rides/{ride_id}
PATCH  /api/ride-ops/v1/rides/{ride_id}          accept an offer, re-offer, cancel
GET    /api/ride-ops/v1/rides/{ride_id}/offers
GET    /api/ride-ops/v1/rides/{ride_id}/location
POST   /api/ride-ops/v1/rides/{ride_id}/location
GET    /api/ride-ops/v1/rides/{ride_id}/driver
POST   /api/ride-ops/v1/rides/{ride_id}/status
GET    /api/ride-ops/v1/events
GET    /api/ride-ops/v1/events/{event_id}
GET    /api/ride-ops/v1/simulation            the simulation's pace
PATCH  /api/ride-ops/v1/simulation            change it
GET    /api/ride-ops/v1/webhooks ...             event delivery to a subscriber
```

Full detail is in [`docs/api-contract.md`](docs/api-contract.md). The product
itself is described in [`docs/product-contract.md`](docs/product-contract.md).

### The API description

The API describes itself. `src/rideops/openapi.json` is an OpenAPI 3.1
document covering all 29 public operations, and the running service serves it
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

## See it in one command

```powershell
python -m pip install -e .
python scripts\preview.py
```

Then open **http://localhost:5055/**. The preview needs no PostgreSQL or
Redis: it keeps its data in `preview.db`, and the simulated drivers respond
on their own. Add `--reset` to start from an empty database.

## Putting it online for free

One free Render web service runs the portal, the API, and the simulation,
with a free Neon database and a free Upstash Redis. `render.yaml` describes
the service; [`docs/deploy.md`](docs/deploy.md) is the step-by-step guide.

## Running it

Requires Python 3.11 or later, PostgreSQL 15+, and Redis.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"

$env:DATABASE_URL = "postgresql+psycopg://localhost:5432/ride_ops"
$env:REDIS_URL = "redis://localhost:6379/0"
$env:APP_ENVIRONMENT = "test"
$env:CREDENTIAL_PEPPER = "a-stable-pepper-for-this-deployment"
$env:GUEST_TOKEN_ENCRYPTION_KEY = "base64urlsafe-32-byte-key-here-------"
$env:WEBHOOK_SECRET_ENCRYPTION_KEY = "base64urlsafe-32-byte-key-here-------"
$env:METRICS_TOKEN = "a-metrics-token"

python -m flask --app rideops:create_app db-upgrade
python -m flask --app rideops:create_app create-demo
python -m flask --app rideops:create_app run --debug
```

Then open `http://localhost:5055/` for the developer portal, or
`http://localhost:5055/console` for the console, and start the worker in a second
shell — it is what puts the offer on the table:

```powershell
python -m flask --app rideops:create_app worker
```

| Command | Purpose |
| --- | --- |
| `db-upgrade` | Apply versioned database migrations. |
| `create-demo` | Create a demo application, the Nigerian sandbox products if they are missing, and a one-time API key. The portal's `/developers/keys` does the same without a shell. |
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
src/rideops/
  api.py            HTTP surface: routes, validation, idempotency, pagination
  app.py            application factory, health, metrics, operator commands
  concept.py        the personal-concept statement, once, for every surface
  console.py        the console's short-lived credential
  dispatch.py       the simulated dispatch lifecycle
  auth.py           scoped application credentials and driver-device credentials
  config.py         configuration and fail-closed production validation
  crypto.py         authenticated encryption for guest capabilities and webhook secrets
  db.py             ORM model
  errors.py         the `meta` error envelope
  event_catalogue.py  the webhook event types, as the API enforces them
  events.py         canonical event envelope and wire bytes
  http.py           bounded HTTP transport with no redirect following
  providers/        the adapter seam: contracts, and the simulation
  repository.py     idempotency, quote consumption, event emission, outbox
  retention.py      retention and deletion policies with an audit trail
  ride_states.py    ride state machine
  ride_transitions.py  the single place a ride status changes
  sandbox.py        sandbox applications, keys, and the Nigerian products
  openapi.json      the OpenAPI description of the public API
  portal.py         the developer portal and self-serve sandbox keys
  static/           the console, the reference, the driver tool, the design system
  templates/portal/ the developer portal's pages
  webhooks.py       webhook target validation, signing, retry policy
  webhook_service.py  endpoint management, fan-out, delivery execution
  worker.py         the durable worker
```

## Design system

`src/rideops/static/console.css` holds every token: the palette, the type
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

- **No connection to inDrive.** This is a personal concept. Nothing here
  talks to inDrive, and a sandbox key is not an inDrive credential.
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
