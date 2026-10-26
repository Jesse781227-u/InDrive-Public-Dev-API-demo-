# inDrive Open API Nigeria: Product Contract

**Status: the product's own design. It is not a third-party contract, and it
is not a description of anyone else's API.**

There is no integrated party. No ride platform, dispatcher, passenger messaging
route, or payment provider is connected to this product. What follows is what
the product does, what it guarantees, and what it deliberately does not do.

> **A personal concept project.** This is a personal project by an independent
> developer. It shows how inDrive could offer a public API to developers in
> Nigeria. It is not an inDrive product, it is not affiliated with or endorsed
> by inDrive, and no inDrive system is connected to it.

The visual language and the API conventions are modelled on inDrive's published
product and engineering guidance, because the product is designed to feel
native to that ecosystem. Because of that, every page, every HTTP response
(`X-Concept-Notice`), and the OpenAPI document carry the statement above. The
wording lives in `src/rideops/concept.py`, and the test suite fails if any
surface drops it.

---

## 1. What the product is

A ride operations product built around a peer-to-peer fare. The platform
publishes a **recommended minimum bidding fare** for a route. The requester
proposes what to pay. Drivers **accept, counter, or decline** that proposal.
The requester chooses among the responses.

The product is two things at once:

- a **public HTTP API** that a business client uses to create and track rides;
- an **operator console** that shows the same rides, the drivers' responses,
  and the history, and lets an operator act on them.

Everything a client or an operator sees is produced by a **local simulation**.
The product's first duty is to be honest about that: every simulated thing is
labelled as simulated, in the API, in the console, and in the event stream.

## 2. The domain

### 2.1 The fare

| Field | Meaning |
| --- | --- |
| `fare.recommended` | The recommended minimum bidding fare for the route, in minor units. Never null. |
| `fare.offered` | What the requester proposed. Defaults to `recommended`; may not be below it. |
| `fare.agreed` | What was agreed, once a driver accepted the offer or the requester accepted a counter-offer. Null until then. |
| `fare.source` / `fare.source_version` | Where the recommendation came from, and which version of it. |

The fare is **immutable once a driver is assigned**. A ride past
`DRIVER_ASSIGNED` cannot be re-offered, and the API answers
`409 ride_offer_not_changeable`.

### 2.2 The driver's responses

Every driver response is a record, not a field on the ride.

| Field | Meaning |
| --- | --- |
| `external_offer_id` | The simulated driver's response identifier. |
| `driver_label` | Who responded. |
| `driver_rating` | Their rating. |
| `vehicle_summary` | What they drive. |
| `offered_fare_minor` | What they asked for. |
| `arrival_estimate_seconds` | How far away they are. |
| `distance_meters` | How far away they are, in distance. |
| `status` | `pending`, `accepted`, `declined`, or `expired`. |

The response that was accepted is the one whose price is in `fare.agreed`. The
others are kept: the price that was refused is part of the record of the
transaction, and it is what lets the console show the requester what the
alternatives were.

### 2.3 The states

A ride passes through an ordered set of states. `SEARCHING`, `OFFERED`,
`COUNTERED`, `DRIVER_ASSIGNED`, `DRIVER_ARRIVING`, `DRIVER_ARRIVED`,
`TRIP_STARTED`, and `COMPLETED` are the dispatch chain; `REQUESTED`,
`SCHEDULED`, `FLEXIBLE_BOOKING_OPEN`, and `FLEXIBLE_TIME_SELECTED` are
booking states; `CANCELLED`, `EXPIRED`, `NO_DRIVERS_AVAILABLE`, and `FAILED`
are terminal.

The full table, with the actors and the guards, is in
[`ride-state-machine.md`](ride-state-machine.md).

### 2.4 The requester and the passenger

They are separate records. The requester is the business contact arranging the
ride; the passenger is the person riding. The passenger never needs a
credential. The passenger's phone number must be a Nigerian mobile number.
It may be written locally (`0803 123 4567`) or internationally
(`+2348031234567`), and it is normalised to E.164 before it is stored. It is
stored encrypted, is never returned by the API, and is never forwarded
anywhere. The same rule applies to a delivery's sender and recipient.

### 2.4.1 The market

The sandbox is Nigerian. Prices are in naira (`NGN`), as integers in kobo, so
₦1,500 is `150000`. Booked and flexible rides default to `Africa/Lagos`. The
recommended minimum is ₦1,500 for a ride and ₦2,000 for a parcel delivery.

### 2.5 The delivery surface

Parcel delivery is a first-class surface, and it follows the same peer-to-peer
shape as a ride.

| Field | Meaning |
| --- | --- |
| `stops` | The addresses the parcel is carried to. One to three, like inDrive's business delivery. |
| `fare.recommended` | The platform's recommended minimum for the route. |
| `fare.offered` | What the sender proposed. |
| `fare.agreed` | What was agreed once a courier was chosen. |

The couriers' responses are records in their own right (`delivery_offers`), and
the sender chooses among them by price, rating, and arrival time. A delivery
then moves through the handoffs that matter: `COURIER_ASSIGNED`,
`COURIER_ARRIVING_PICKUP`, `COURIER_ARRIVED_PICKUP`, `AWAITING_SENDER_HANDOFF`,
`PARCEL_PICKED_UP`, `IN_TRANSIT`, `COURIER_ARRIVED_DROPOFF`,
`AWAITING_RECIPIENT`, `DELIVERED`.

The price cannot change once a courier has been chosen.

## 3. The API description

The API describes itself. `src/rideops/openapi.json` is an OpenAPI 3.1
document, served at `GET /openapi.json`, covering all 29 public operations.

The document is checked in and verified against the application by the test
suite: the routes, the operations, and the error codes each operation can
return are all compared. A route that is added without being documented, or
an error code that no longer exists, fails the build. The error catalogue
itself is derived from the source, so it is a fact about the code rather than
a claim in a document.

`/docs` renders it. The reference is drawn by the product itself, from the
same document, in the same design system as the console, with no third-party
renderer and no content delivery network in between. It works offline, and it
cannot drift into somebody else's styling.

## 4. The API conventions

The surface follows the conventions inDrive publishes, because the product is
meant to sit inside that ecosystem.

| Concern | Rule |
| --- | --- |
| URL shape | `/api/{namespace}/v1/{plural-resource}/{id}`. The namespace is `ride-ops`. |
| Authentication | Bearer credential. Missing, expired, or invalid is `401`. |
| Idempotency | The client generates a UUID and passes it as `idempotency_key` in the request body. The `Idempotency-Key` header is accepted as an alternative. A same-key, different-body retry is `409 idempotency_key_reused`. |
| Conditional updates | Resources carry an `etag`. `PATCH` may return it in `If-Match`; a mismatch is `412 precondition_failed`. |
| Paths | No verbs. A mutation is `PATCH` on the resource, and the body says what changes. |
| Collections | `{"<resource>": [...], "cursors": {"prev", "next"}}`. Cursor pagination is preferred over offsets. |
| Query parameters | `sort`, `offset`, `limit`, `cursor`. |
| Errors | `{"meta": {"code", "reason", "message", "title", "debug_id", "details"}}`. `meta.reason` is the stable code to branch on. |
| Status codes | `200`, `201`, `202`, `204`; `400`, `401`, `403`, `404`, `409`, `412`, `413`, `429`; `5xx`. |
| Secrets | Never in a query string. Never in a log. |

The endpoint list and the request and response shapes are in
[`api-contract.md`](api-contract.md).

## 5. The simulation

The simulation is the product's dispatch engine. It is deterministic: a ride's
identifier and its inputs determine its responses exactly, so a scenario can
be reproduced and a test can assert on it.

### 5.1 The dispatch sequence

1. The requester creates a ride with an offer.
2. The offer goes live after `SIMULATION_DISPATCH_DELAY_SECONDS`. The ride
   moves `REQUESTED` → `SEARCHING` → `OFFERED`.
3. `SIMULATION_DRIVER_RESPONSE_COUNT` simulated drivers respond with
   counter-offers. The ride moves to `COUNTERED`.
4. The requester may accept one response — the ride moves to
   `DRIVER_ASSIGNED` and `fare.agreed` is set — or make a new offer, which
   returns the ride to `OFFERED` and closes the previous responses.
5. If the requester does nothing, the offer window closes after
   `SIMULATION_OFFER_WINDOW_SECONDS` and a driver takes the offer as it
   stands.
6. The ride then progresses one step every `SIMULATION_PROGRESS_DELAY_SECONDS`
   to `COMPLETED`.

### 5.2 The rules the simulation obeys

- A counter is never below the recommended minimum fare.
- A driver who would ask for less than the requester offered accepts it
  instead, so the responses are a genuine mix.
- A counter is never equal to the requester's offer by accident; a response
  at the same price is an acceptance.
- The fare cannot change once the ride is `DRIVER_ASSIGNED`.
- The requester can change the offer only while it is open.
- A dispatch can be simulated as never confirming, so the recovery path is
  visible without breaking anything. A ride asks for that with
  `metadata.simulate.dispatch = "unconfirmed"`.
- The simulation's pace is persisted and editable at runtime, so a
  negotiation can be watched rather than described.

### 5.3 What the simulation is for

- **A demo that behaves.** The console shows a real negotiation, not a
  mock-up.
- **A testable dispatch.** The negotiation rules are asserted directly.
- **A product that can be reviewed without a platform.** Anyone can run it
  and see the whole flow.

It is not a stub for a future integration that is promised. If a real
platform is ever connected, the seam is `providers/`, and the simulation
would be replaced rather than wrapped.

## 6. The console

`/console` is an operator surface, not a public one.

- The page is a shell: it carries no data and no credential.
- The browser asks `GET /console/session` for a credential. The credential is
  scoped to what the console needs — read products, price a ride, read and
  write rides, read events — and expires in thirty minutes.
- `CONSOLE_ACCESS_TOKEN` requires a token before a session is issued. It is
  presented in a header, never in a URL, so it does not end up in access
  logs.
- `CONSOLE_ENABLED=false` takes the console out of service.

The console has three screens:

| Screen | Contents |
| --- | --- |
| **Rides** | Counts of awaiting-offer, active, and completed rides, and a card per ride. |
| **New ride** | Pickup, drop-off, ride type, passenger and requester details, the notes, the recommended fare, and the requester's offer. |
| **Ride** | The drivers' responses with the price difference against the offer, the accept action, the re-offer action, the cancel action, the fare panel, the trip panel, and the event history. |

The console refreshes itself every four seconds, unless an operator is typing
or the tab is hidden. The guest's one-time capability is kept for the session
when it is retrieved, because the server will not disclose it twice.

### 6.1 The guest half

A flexible-date ride is not finished when it is created: the guest has to
choose a time. The ride screen carries the **guest invitation** panel, which
opens the one-time capability and lets the guest pick a time on the booked
date. That is what the guest's link does; here an operator can play the
guest's part, which is how the flow gets demonstrated.

The console also creates each of the three booking modes, so the whole model is
reachable without writing to the API by hand.

## 7. The driver tool

`/driver-client` shares one location reading for an assigned ride. It is a
page, not an application.

- The reading is **device-reported**. The API validates its freshness and its
  reported accuracy; it cannot verify the sensor or the device.
- A reported location is never treated as proof of identity or proof of
  pickup.
- The credential is one-time, bound to one ride, and expires within
  twenty-four hours. It is cleared before the request begins.

## 8. Events and webhooks

A state change, its transition, and its event commit together. The event
envelope is serialised once, at commit time, into the exact bytes that are
delivered, so a webhook signature can never be invalidated by a later
re-serialisation.

A subscriber registers an HTTPS endpoint and receives signed events. The
signature is `HMAC-SHA256(secret, "<timestamp>.<raw body>")`. Redirects are
not followed, a private target is refused, and delivery is retried with
bounded jitter until it succeeds or is dead-lettered, after which an operator
can replay it. Per-endpoint, per-resource order is preserved.

Every state of the ride and delivery state machines has an event type,
`<resource>.<state in lower case>`, as do the offer changes
(`ride.offer_changed`, `delivery.offer_changed`). The list is
`src/rideops/event_catalogue.py`; the API validates subscriptions against it
and the portal publishes it at `/developers/event-types`.

## 8.1 The developer portal

The portal is the front door: `/` explains the API, `/developers/quickstart`
books a first ride in five calls, `/developers/keys` issues a sandbox key, and
`/developers/webhooks` documents signatures and the event catalogue.

A sandbox key is issued to anyone, without an account, once they confirm they
understand the product is a personal concept. It is scoped to the public API
(not the simulation's controls), expires after `SANDBOX_KEY_LIFETIME_DAYS`, is
stored only as a keyed digest, and is limited to `SANDBOX_KEYS_PER_HOUR` per
calling address. `SANDBOX_KEYS_ENABLED=false` switches it off.

## 9. What the product does not do

| Not done | Why |
| --- | --- |
| Connect to a ride platform, dispatcher, or messaging route | There is none. Everything is simulated and labelled as such. |
| Take payments or produce invoices | Out of scope. The expense note is stored so a report could be produced later. |
| Run a parcel delivery lifecycle | The surface is a quote, a request, a read, and a cancel, and it is off by default. |
| Ship a passenger application | The guest-facing surface is the flexible-date capability, and it is also simulated. |
| Ship a driver application | The driver tool shares one reading from a browser. |
| Verify a device, a sensor, or a driver | The API trusts the authorised request and says so. |
| Decide who may book, and under what policy | There is no tenant policy model. One application, one environment. |
| Authenticate operators against an identity provider | The console uses a shared access token and a short-lived scoped credential. |

## 10. If this were to connect to a real platform

Not a commitment — a note on where the work would go, so the seam is not
mistaken for a finished integration.

- The `providers/` seam is where a real adapter would live. The contracts in
  `providers/base.py` are already shaped for it.
- The adapter's writes need an idempotency key the platform honours, and its
  reads need the platform's identifier for the order.
- A submission whose outcome is unknown must be reconciled by reading the
  order back, never retried blindly.
- Dispatch status would drive the ride states, exactly as the simulation
  drives them now.
- The identity, privacy, retention, and operational questions that a real
  integration raises — who may book, what may be stored and for how long,
  what must be audited, what happens when a dependency is down — are
  unanswered here, and the product's design does not pretend otherwise.
