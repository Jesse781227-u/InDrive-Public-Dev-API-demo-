# inDrive Integration Contract — **Proposal, pending approval**

> **Status: PROPOSAL. This is not the inDrive contract.**
>
> inDrive has not published a ride-booking API, has not approved this
> repository, and has not reviewed any field name or endpoint below. Everything
> marked "proposed" is this repository's own design, written so that an inDrive
> owner has something concrete to correct, approve, or replace.
>
> What *is* published — inDrive's engineering handbook and its public product
> behaviour — is cited as such and is followed exactly.
>
> **No production inDrive system may be contacted, and no real passenger data
> may be processed, until the exit criterion in section 9 is met.**

Reviewers required: inDrive product owner, inDrive platform/identity owner,
inDrive privacy owner, inDrive operations owner, inDrive fleet owner.

---

## 1. Why this repository is aimed at inDrive

Bolt already ships **Ride Booker** — a guest-booking product with a dashboard,
SMS, expense notes, and access-controlled onboarding. Building a parallel Bolt
Ride Booker backend would duplicate a product that exists.

inDrive is a different platform with a different model, and it has published
enough of that model to build against:

- **A peer-to-peer fare.** inDrive publishes a *recommended minimum bidding
  fare*; the rider proposes what to pay; drivers accept, counter, or decline.
  There is no fixed price to look up.
- **A per-city catalogue.** The available ride types and services change from
  city to city, and inDrive's consumer app shows only what is enabled where
  the rider is.
- **Real adjacent products** for the machinery this repository already has:
  fleet partnerships that receive ride requests, and a business delivery
  product with courier tracking and up to three addresses per courier.

So the target is not a copy of Bolt's Ride Booker. It is an **inDrive ride and
delivery operations backend** whose fare model, catalogue, and API conventions
come from inDrive rather than from another company's product.

---

## 2. What inDrive publishes, and what it does not

### 2.1 Published: the API conventions (used, not proposed)

inDrive's engineering handbook is public at
<https://github.com/inDriver/handbook>. The API guideline
(`docs/software-development/dev/guidelines/backend/api-guideline.md`) and the
integrations guide
(`docs/documentation-culture/integrations.md`) fix the following, and this
service follows all of it:

| Concern | inDrive's published rule | How this service follows it |
|---|---|---|
| URL shape | `/api/{namespace}/v1/{plural-resource}/{id}` | Routes live under `/api/ride-ops/v1`. |
| Authentication | Bearer JWT; missing, expired, or invalid is `401`. | `Authorization: Bearer <token>`; `401 invalid_credential`. |
| Partner access | A partner credential is exchanged for a session token through a token endpoint. | `INDRIVE_PARTNER_NAME` triggers the exchange; the session token is cached until rejected. |
| Idempotency | The client generates a UUID and passes it so a retry cannot create a second order. | `idempotency_key` (UUID) in the request body; the `Idempotency-Key` header is accepted as an alternative. |
| Concurrency | `PATCH` carries an `etag`; the caller returns it in `If-Match`; a mismatch is `412`. | Rides expose `etag`; `PATCH` honours `If-Match` and answers `412 precondition_failed`. |
| Path verbs | "Avoid Using Verbs in Paths". | Mutations are `PATCH` on the resource. There is no `POST /rides/{id}/cancel`. |
| Collections | `{"<resource>": [...], "cursors": {"prev", "next"}}`; cursor pagination is preferred over offsets. | Every list route returns that shape. |
| Query parameters | `sort`, `offset`, `limit`, `cursor`. | `limit` and `cursor` are supported. |
| Errors | A `meta` object with `code`, `reason`, `message`, `title`, `action`, `debug_id`, and per-field `details`. | The error envelope is exactly that. `reason` is the stable machine code. |
| Status codes | `200`, `201`, `202`, `204`; `400`, `401`, `403`, `404`, `409`, `412`, `413`, `429`; `5xx`. | Used as published. |
| Specifications | Every REST API must ship an OpenAPI 3.x specification, linted with Spectral, in sync via `make generate-open-api`. | **Not yet done.** This is an open item (Q9). |
| Secrets | Passwords, session tokens, and API keys must not appear in query strings. | No credential is ever placed in a URL. |

### 2.2 Published: the product model

From inDrive's own passenger and business pages:

- **Fares.** "There's a recommended minimum bidding fare, which varies based on
  location and route. Passengers can offer the recommended amount or a higher
  one, depending on what works for them. Drivers can accept the fare or make a
  counteroffer." A driver may always respond with an alternative bid; there is
  no limit on the number of offers a rider may receive. **The fare cannot be
  changed once the ride is under way** — only while creating or changing the
  offer. Tolls and airport fees are not included in the fare.
- **Ride types.** The base city ride, plus **Comfort** ("newer vehicles and
  more space", experienced drivers) and **inDrive XL** ("for large companies or
  people with a lot of luggage", a spacious car). Both are "available in some
  locations" — the list is per city.
- **Products.** City rides; City to City (intercity); Delivery (courier and
  freight); Delivery for business; Fleet partnerships; inDrive.Money.
- **Scheduling.** inDrive's consumer app does **not** offer scheduling for
  rides within a city; scheduling is described for City to City.
- **Delivery for business.** Up to three addresses with one courier, couriers
  chosen by rating, and real-time package tracking from pickup to delivery.
  The price is offered, not quoted.
- **Fleet.** A partner signs an agreement and then "start[s] receiving ride
  requests through the inDrive platform", with real-time ride assignment and a
  fleet management dashboard.

### 2.3 Not published: the ride API itself

- The inDrive developer portal publishes exactly four integrations — **Food**,
  **Stores**, **Self Service**, and **Micromobility** ("coming soon"). Their
  OpenAPI documents are served publicly.
- **No ride, business, fleet, or travel API is published.** The portal has a
  `/docs/business-api` route, but its specification is not served and the route
  renders a documentation parse error. It is gated or a placeholder.
- inDrive's rider support pages state that no public or private rider API is
  offered. The published **Food** and **Stores** APIs are for merchant point
  of sale and are unrelated to ride booking; Bolt's own Merchant API at
  `api.bolt.com` is a different company's product entirely.

**Consequence.** "Call the approved inDrive API" cannot mean "call a public
inDrive API". The integration path is one of:

| Option | What it means | What this service does |
| --- | --- | --- |
| **A. inDrive-internal service** | inDrive owns the booking system and exposes it to this service. | The adapter targets an internal contract supplied by the inDrive platform owner. |
| **B. Partner API** | inDrive grants partner access to a ride API, as it does for Food and Stores partners. | The adapter targets a partner specification supplied under agreement. |
| **C. This service is the client-side surface** | This service *is* the interface a business client books through, and it calls inDrive's internal systems. | The HTTP surface is the product; the contract is with inDrive's internal booking and dispatch. |

Option C deserves serious consideration: inDrive's published Ride products are
**web and app surfaces**, not partner APIs. If this service is meant to be the
surface a business client books through, then the "approved contract" is an
internal one, and the public field-level proposal in section 4 is only a
placeholder for it.

---

## 3. Proposed end-to-end sequence

```mermaid
sequenceDiagram
    autonumber
    actor Client as Business client
    participant App as This API
    participant Catalogue as inDrive catalogue
    participant Fare as inDrive fare service
    participant Orders as inDrive order system
    participant Dispatch as inDrive dispatch
    participant Msg as inDrive messaging

    Client->>App: POST /api/ride-ops/v1/ride-estimates (product, route, mode)
    App->>Catalogue: ride types available for the city
    App->>Fare: recommended minimum fare for the route
    Fare-->>App: recommended fare, route, availability, source version
    App-->>Client: 201 estimate (fare.recommended, availability)

    Client->>App: POST /api/ride-ops/v1/rides (estimate_id, offered_fare, requester, passenger)
    App->>App: consume estimate, persist ride, emit ride.requested
    App-->>Client: 202 ride (fare.offered, booking.state = pending)

    App->>Orders: submit the offer (Idempotency-Key: ride:{id})
    alt the order is accepted
        Orders-->>App: order id, status offered
        App->>App: ride -> OFFERED
    else the outcome is uncertain (timeout)
        App->>App: booking.state = uncertain
        App->>Orders: reconcile by reference (never resubmit)
        Orders-->>App: order id, status
    end

    Note over App,Client: Negotiation
    Orders-->>App: driver offers (accept, or counter at a different price)
    App->>App: ride -> COUNTERED, offers recorded
    Client->>App: GET /api/ride-ops/v1/rides/{id}/offers
    Client->>App: PATCH /api/ride-ops/v1/rides/{id} {accepted_offer_id}
    App->>App: ride -> DRIVER_ASSIGNED, fare.agreed set

    Dispatch->>App: authoritative status updates
    App->>App: ride transitions follow the provider, never a local guess
    App-->>Client: GET /api/ride-ops/v1/rides/{id}
```

### 3.1 What this sequence guarantees

1. **The provider owns the order.** The local ride is a projection of the
   downstream order, not a second source of truth.
2. **A timeout is never treated as a failure.** An uncertain submission is
   reconciled by reading the order back; it is never resubmitted blindly.
3. **The fare is negotiated, and the negotiation is recorded.** Every driver
   response is a first-class `ride_offers` row, so the price that was agreed
   and the price that was refused are both auditable.
4. **The fare is immutable once agreed.** A ride past `DRIVER_ASSIGNED` cannot
   change its price, matching inDrive's rule that a fare can only be changed
   while the offer is still open.
5. **Dispatch is never inferred locally.** A driver appears on a ride only
   when the owning system reports the assignment.

---

## 4. Proposed field-level contract

The shapes below are this repository's proposal, written to the published
conventions in section 2.1. The concrete endpoint paths and payload fields are
**not** published and must be replaced with the ones inDrive grants this
service.

### 4.1 `GET /api/ride-ops/v1/products`

```json
{
  "products": [
    {
      "id": "comfort",
      "service_type": "ride",
      "display_name": "Comfort",
      "currency": "EUR",
      "timezone": "Europe/Berlin",
      "capabilities": {
        "booking_modes": ["immediate"],
        "stops_supported": true,
        "vehicle_classes": ["comfort", "xl"]
      },
      "availability": "available",
      "availability_source": "indrive_catalogue",
      "source_version": "2026-10-01"
    }
  ],
  "cursors": {"prev": null, "next": null}
}
```

Only products and ride types genuinely enabled for the requested location may
be returned.

### 4.2 `POST /api/ride-ops/v1/fare-estimates`

Request: `product_id`, `booking_mode`, `pickup`, `dropoff`, `stops`,
`pickup_at`, `booked_local_date`, `timezone`.

Response:

```json
{
  "data": {
    "recommended_fare": 1150,
    "currency": "EUR",
    "fare_source": "indrive_fare",
    "fare_source_version": "2026-10-01",
    "route": {"distance_meters": 4200, "duration_seconds": 780},
    "routing_source": "indrive_routing",
    "availability": "available",
    "availability_source": "indrive_service_area"
  }
}
```

A single recommended amount, not a range. The stored estimate records the fare
and route source and version.

### 4.3 `POST /api/ride-ops/v1/orders`

Headers: `Authorization: Bearer <session token>`, `Idempotency-Key: ride:{id}`.

```json
{
  "reference": "ride_abc123",
  "product_id": "comfort",
  "booking_mode": "immediate",
  "offered_fare": 1200,
  "currency": "EUR",
  "pickup": {"latitude": 52.52, "longitude": 13.405},
  "dropoff": {"latitude": 52.51, "longitude": 13.39},
  "stops": [],
  "pickup_at": null,
  "booked_local_date": null,
  "timezone": "Europe/Berlin",
  "requester": {"name": "Example business contact", "reference": "visit-42"},
  "passenger": {"name": "Guest Example", "locale": "en"},
  "driver_note": "Meet at the sample entrance",
  "expense_note": "Client visit - cost centre 4711"
}
```

Response:

```json
{
  "data": {
    "id": "ord_789",
    "status": "accepted",
    "provider_status": "offered",
    "agreed_fare": null,
    "offers": [],
    "source_version": "2026-10-01"
  }
}
```

Notes:

- `reference` is this service's ride identifier and must be echoed back so an
  order can be reconciled without a second index.
- `driver_note` and `expense_note` are separate because inDrive treats them
  differently: the driver note reaches the driver, the expense note reaches
  the company's rides report.
- The passenger's **phone number is not sent in this payload**. inDrive sends
  the passenger an SMS when the ride is booked, which implies the platform
  already holds the passenger contact. This service holds its own copy for the
  guest time-selection invitation. See Q3.
- The idempotency key is derived from the ride identifier and never changes.

### 4.4 `GET /api/ride-ops/v1/orders/{reference}`

Returns the same object, with `offers` populated and `provider_status` one of
`offered`, `countered`, `assigned`, `arriving`, `arrived`, `in_progress`,
`completed`, `cancelled`, `no_offers`, `failed`.

### 4.5 `PATCH /api/ride-ops/v1/orders/{reference}`

Used to accept a counter-offer, change the offer, reschedule, or cancel.

```json
{"accepted_offer_id": "off_1"}
```

### 4.6 Provider status mapping

| Provider status | Local ride state |
|---|---|
| `searching` | `SEARCHING` |
| `offered` | `OFFERED` |
| `countered` | `COUNTERED` |
| `assigned` | `DRIVER_ASSIGNED` |
| `arriving` | `DRIVER_ARRIVING` |
| `arrived` | `DRIVER_ARRIVED` |
| `in_progress` | `TRIP_STARTED` |
| `completed` | `COMPLETED` |
| `cancelled` | `CANCELLED` |
| `no_offers` | `NO_DRIVERS_AVAILABLE` |
| `failed` | `FAILED` |

An unmapped status leaves the local state unchanged and is recorded for
inspection. It is never guessed at.

---

## 5. Dependency register

| # | Dependency | Used for | Proposed interface | Owner (role) | Status |
| --- | --- | --- | --- | --- | --- |
| D1 | Product catalogue | Ride types and services enabled per location | `GET /products` | inDrive catalogue owner | **Unassigned** |
| D2 | Service area | Where an order can be placed | part of D1 | inDrive operations owner | **Unassigned** |
| D3 | Fare service | The recommended minimum bidding fare | `POST /fare-estimates` | inDrive pricing owner | **Unassigned** |
| D4 | Order system | Creating and changing the canonical order | `POST /orders`, `PATCH /orders/{id}` | inDrive booking platform owner | **Unassigned** |
| D5 | Dispatch | Assignment and ride status | `GET /orders/{id}` or a push channel | inDrive dispatch owner | **Unassigned** |
| D6 | Messaging | Passenger SMS | `POST /notifications` | inDrive messaging owner | **Unassigned** |
| D7 | Identity | Service identity and operator identity | inDrive-approved service identity | inDrive identity owner | **Unassigned** |
| D8 | Fleet integration | Receiving ride requests and dispatching own drivers | not yet known | inDrive fleet owner | **Unassigned** |
| D9 | Business delivery | Courier assignment, up to three addresses, tracking | not yet known | inDrive delivery owner | **Unassigned** |

---

## 6. Failure behaviour when a downstream system is slow or unavailable

| Situation | Behaviour |
|---|---|
| Fare service slow or unavailable | The estimate fails with `503 provider_unavailable` and `Retry-After`. No fare is invented and no estimate is stored. |
| Order submission times out | The submission is **uncertain**. `booking.state` becomes `uncertain`; the order is **not** resubmitted; a reconciliation read is scheduled. |
| Order submission rejected (4xx) | `booking.state` becomes `failed` with a safe error code. The ride stays visible to the requester with its failure reason. No retry. |
| Status read times out | The previous state is kept and the read is retried with backoff. The ride is never moved backwards. |
| Status read returns an unknown value | The local state is unchanged and the raw value is recorded for inspection. |
| Messaging unavailable | The guest capability is still issued and the ride is still bookable; the notification status becomes `failed` and is retried. |
| Dispatch reports no offers | The ride moves to `NO_DRIVERS_AVAILABLE` and the requester is notified through the event stream. |

**Rule:** a downstream failure is never converted into a successful-looking
local state. Where a downstream fact is unknown, the local record says so.

---

## 7. Identity, data classification, and audit

| Question | Proposed answer | Needs a decision from |
| --- | --- | --- |
| How does this service authenticate to inDrive? | A partner credential exchanged for a session token, as the handbook describes. | Identity owner |
| How are operators authenticated? | inDrive-approved operator identity, with roles for booking, assignment, and cancellation. | Identity owner |
| What is the passenger's contact data classification? | Personal data belonging to a third party (the guest). | Privacy owner |
| Where may data be processed? | To be confirmed; the service has no residency control today. | Privacy owner |
| What must be audited? | Order submission, cancellation, driver assignment, credential issue/rotate/revoke, retention runs, operator replay of a webhook, and every fare change. | Security owner |
| What is the retention schedule? | Proposed in `postgresql-schema.md` §6; needs approval. | Privacy owner |
| How is a key rotated or revoked in an emergency? | Not implemented. Required before live traffic. | Security owner |

The fare change is on the audit list because the fare is negotiated: a record
of who offered what, and who accepted, is the business record of the
transaction.

---

## 8. Open decisions

| # | Question | Blocks | Answered by |
| --- | --- | --- | --- |
| Q0 | Which path is this: an internal inDrive service, a partner API, or is this service the client-side surface? (Section 2.3.) | The entire field-level contract | inDrive product owner + platform owner |
| Q1 | Which inDrive product line is first: city rides, City to City, Delivery for business, or Fleet? | The first use case | inDrive product owner |
| Q2 | Which geography, and which ride types are enabled there? | D1, D2 | inDrive product owner |
| Q3 | How does the driver reach the passenger, and may this service send the passenger's phone number to the order system? | D4, D6 | inDrive privacy owner + product owner |
| Q4 | Does the order system push status updates, or must this service poll? | D5, worker design | inDrive dispatch owner |
| Q5 | Does the guest's time-selection invitation go through inDrive messaging or through the client's own channel? | D6 | inDrive product owner |
| Q6 | What is the cancellation authority: the requester, the passenger, or both, and up to when? | Cancel semantics | inDrive product owner |
| Q7 | What service identity and secret store are approved? | Step 3 | Identity owner |
| Q8 | What are the approved retention windows and residency expectations? | Step 6 | Privacy owner |
| Q9 | Is the public webhook surface required, or does the approved integration use internal events only? | Step 5 | inDrive product owner |
| Q10 | What are the agreed traffic and failure scenarios for load and security testing? | Step 7 | inDrive operations owner |
| Q11 | Must the first release carry inDrive's **groups**, **users**, and **travel policies**? | Booking validation | inDrive product owner |
| Q12 | Is a *fleet* integration the first use case? A fleet partner receives ride requests and dispatches its own drivers, which is what this repository's driver-assignment and device machinery already does. | The whole framing | inDrive fleet owner |
| Q13 | Do inDrive's business surfaces support **scheduled** or **flexible-date** bookings at all? inDrive's consumer app does not schedule city rides, so this repository's `scheduled` and `flexible_date` booking modes may have no inDrive counterpart. | The booking-mode model | inDrive product owner |

Q13 is the most likely source of wasted work. The consumer app's limitation is
not proof that the business surface lacks it, but it is a strong signal that
must be answered before the booking modes are treated as real.

---

## 9. Exit criterion for this milestone

1. **Q0 is answered.** The integration path is settled. Nothing else in this
   document can be finalised before that, because it determines who writes the
   contract.
2. Q1, Q2, and Q13 are answered by a named inDrive product owner.
3. D1 through D7 each have a named owner and an agreed interface.
4. The sequence diagram in section 3 and the field-level contract in
   section 4 are replaced by the versions those owners approved.
5. Section 6 (failure behaviour) is agreed with each dependency owner.
6. Section 7 (identity, data classification, audit) is agreed with the security
   and privacy owners.
7. An OpenAPI 3.x specification for this service exists, is linted with
   Spectral, and is kept in sync — as inDrive's own guideline requires.

Until then, the correct state of this repository is: *a working-shaped
implementation of a proposal, built to inDrive's published conventions, ready
to be corrected by the owners it needs.*
