# Bolt Integration Contract — **Proposal, pending approval**

> **Status: PROPOSAL. This is not the Bolt contract.**
>
> No Bolt product owner, partner API specification, or internal Bolt system
> interface has been agreed for this repository. Every field name, endpoint
> path, and sequence below is *this repository's proposal*, written so that a
> Bolt owner has something concrete to correct, approve, or replace.
>
> The repository's own draft API contract (`api-contract.md`) is likewise a
> proposal and is **not** evidence of an approved integration.
>
> **Nothing in this service may be pointed at a production Bolt system, and no
> real passenger data may be processed, until the exit criterion in section 9
> is met.**

Owner of this document: this repository's maintainer.
Reviewers required: Bolt product owner, Bolt platform/identity owner, Bolt
privacy owner, Bolt operations owner.

---

## 1. First use case

**Ride Booker — a business user books a ride for a guest.**

A company employee uses a Bolt business tool to arrange a ride for a guest who
has no Bolt account. The employee may:

- book an immediate ride, a scheduled ride, or a ride on a flexible date
  where the guest chooses the exact time;
- add intermediate stops;
- select a vehicle class;
- give the guest a phone number for the driver to reach;
- write a note for the driver;
- attach an expense note that is reported back to the company.

The employee is the **requester**. The person in the car is the **passenger**.
The API models them separately; the passenger never needs an API credential.

This use case is chosen because it is the narrowest workflow that exercises
every part of the platform that must work before real bookings are possible:
quoting, booking, guest time selection, passenger messaging, dispatch status,
and cancellation.

### 1.1 The workflow, as Bolt publishes it

The steps below are taken from Bolt's public Ride Booker guide and Bolt for
Business product pages. They are **product** facts, not an API contract.

1. Ride Booker access is granted by a member of the Bolt for Business team.
2. The passenger's **name** and **phone number** (with country code) are
   entered.
3. **Pickup and dropoff locations** are entered; **multiple stops** may be
   added.
4. The ride is either **scheduled for a specific time** or made a **flexible
   booking**, which allows the individual to book the ride for any time on the
   given date.
5. An **expense note** may be added. Bolt states that it appears in the
   downloadable **Rides Report** for matching to internal costs.
6. A **note for the driver** may be added.
7. A **vehicle type** is chosen. Bolt states that this list **changes depending
   on the city**.
8. On booking, **the passenger receives an SMS** with the details of the ride.

Three consequences for this service:

- **Vehicle classes are per-city.** They cannot be a static list in this
  repository. They must come from the downstream catalogue, and a product that
  offers a class the downstream system does not serve in that city must not
  be offered.
- **The expense note and the driver note go to different places.** The expense
  note is accounting data that reaches the company's rides report; the driver
  note reaches the driver. They are separate fields, not one "note" field.
  This repository now models them as `expense_note` and `driver_note`.
- **Bolt publishes a 90-day scheduling horizon** ("schedule rides up to 90
  days ahead"). The configured booking horizon is 90 days to match.

### 1.2 Explicitly out of scope for the first release

| Excluded | Reason |
| --- | --- |
| Parcel delivery | No courier lifecycle exists; the surface is deferred, not removed. See `DELIVERY_SURFACE_ENABLED`. |
| Payments / billing | No payment instrument is in scope for the first release. Bolt for Business settles by invoice or card; neither is modelled here. |
| Groups, users, and travel policies | Bolt for Business manages groups, users, and travel policies that constrain who may book and what they may spend. Whether the first release must carry these is an open question (Q11). |
| Coupons and spending limits | Not modelled. See Q11. |
| Rides reports and exports | The expense note is stored so that a report can be produced later. Generating Bolt's rides report is out of scope. |
| Driver applications | Driver-side device reporting stays a development workflow; drivers are not Bolt drivers in the first release. |
| Public developer self-service | Application and credential provisioning remain operator actions. |

---

## 2. Proposed end-to-end sequence

```mermaid
sequenceDiagram
    autonumber
    actor Employee as Business user
    participant App as This API
    participant Pricing as Bolt pricing/availability
    participant Booking as Bolt booking system
    participant Dispatch as Bolt dispatch
    participant Msg as Bolt messaging
    participant Guest as Guest

    Employee->>App: POST /v1/ride-estimates (product, stops, time mode)
    App->>Pricing: estimate fare, route, availability
    Pricing-->>App: fare range, route, availability, source version
    App-->>Employee: 201 estimate (id, fare, expiry, source/version)

    Employee->>App: POST /v1/rides (estimate_id, requester, passenger)
    App->>App: consume estimate, persist ride, emit ride.requested
    App-->>Employee: 202 ride (booking.state = pending)

    App->>Booking: submit booking (Idempotency-Key: ride:{id})
    alt booking accepted
        Booking-->>App: booking id + status
        App->>App: reconcile -> ride state follows provider
        App->>Msg: passenger confirmation
    else booking outcome uncertain (timeout)
        App->>App: booking.state = uncertain
        App->>Booking: reconcile by reference (never resubmit)
        Booking-->>App: booking id + status
    end

    Note over App,Guest: Flexible-date bookings only
    App->>Msg: send time-selection invitation to passenger
    Msg->>Guest: SMS with one-time action capability
    Guest->>App: POST /v1/guest-bookings/select-time (capability)
    App->>App: consume capability, persist chosen time
    App->>Booking: submit booking for the chosen time

    Dispatch->>App: authoritative assignment and status updates
    App->>App: ride transitions follow the provider, never a local guess
    App-->>Employee: GET /v1/rides/{id} shows the current state
```

### 2.1 What this sequence guarantees

1. **The provider owns the booking.** The local ride record is a projection of
   the downstream booking, not a second source of truth.
2. **A timeout is never treated as a failure.** An uncertain submission is
   reconciled by reading the booking back; it is never resubmitted blindly.
3. **A local operator entry never implies a dispatch.** A driver only appears
   on a ride when the owning system reports the assignment.
4. **Every state change is atomic with its event.** The ride row, the
   transition history, the event, and any webhook delivery intent commit
   together.

---

## 3. Proposed downstream dependencies

Each dependency needs a named owner on the Bolt side before the service can
rely on it. "Owner" below is the **role** that must be filled in with a person
before the exit criterion is met.

### 3.1 There is no public Bolt ride-booking API

This was checked against Bolt's published material and must be settled before
the field-level contract below can be finalised.

- Bolt's **developer portal** (<https://developer.bolt.eu>) publishes exactly
  four integrations: **Food API**, **Stores API**, **Self Service**, and
  **Micromobility** (marked "coming soon"). Their OpenAPI specifications are
  served publicly from
  `https://developer.bolt.eu/versions/<version>/docs/<group>/build/main.yaml`.
- **No ride, business, fleet, or travel API is published.** The portal has a
  `/docs/business-api` route, but its specification is not served — the route
  renders "Document must be JSON object, got string" because the spec file is
  absent. It is gated, or a placeholder.
- Bolt's rider support pages state that no public or private rider API is
  offered. The **Merchant API** at `api.bolt.com` is for Bolt Food merchant
  checkout and is unrelated to ride booking.
- **Ride Booker itself is access-controlled.** The public guide states that
  access must be granted by a member of the Bolt for Business team.

**Consequence.** "Call an approved Bolt API" cannot mean "call a public Bolt
API". The integration path is one of:

| Option | What it means | What this service does |
| --- | --- | --- |
| **A. Bolt-internal service** | Bolt owns the booking system and exposes it to this service over an internal interface. | The adapter targets an internal contract supplied by the Bolt platform owner. |
| **B. Partner API** | Bolt grants partner access to a ride-booking API, as it does for Food and Stores partners. | The adapter targets a partner spec supplied under agreement. |
| **C. This service is the Ride Booker surface** | This service *is* the interface the business user books through, and it calls Bolt's internal systems. | The API is the product surface; the contract is with Bolt's internal booking and dispatch systems. |

Option C is worth taking seriously: Bolt's published Ride Booker is a **web
dashboard**, not a partner API. If this service is intended to *be* that
surface, the "approved contract" is an internal one and the public
field-level proposal below is only a placeholder for it.

### 3.2 Dependency register

| # | Dependency | Used for | Proposed interface | Owner (role) | Status |
| --- | --- | --- | --- | --- | --- |
| D1 | Product catalogue | Which ride products and vehicle classes exist, per city | `GET /ride-products` | Bolt catalogue owner | **Unassigned** |
| D2 | Service area | Where rides can be booked | part of D1 response | Bolt operations owner | **Unassigned** |
| D3 | Pricing and availability | Fare range, ETA, whether a ride is possible at all | `POST /ride-estimates` | Bolt pricing owner | **Unassigned** |
| D4 | Booking system | Creating the canonical booking | `POST /bookings` | Bolt booking platform owner | **Unassigned** |
| D5 | Booking status | Assignment, driver status, completion, cancellation | `GET /bookings/{reference}` | Bolt dispatch owner | **Unassigned** |
| D6 | Messaging | Passenger SMS (booking confirmation, time-selection invitation) | `POST /notifications` | Bolt messaging owner | **Unassigned** |
| D7 | Identity | Authenticating this service and its operators | Bolt-approved service identity | Bolt identity owner | **Unassigned** |
| D8 | Groups, users, travel policies | Whether a given business user may book, and under what constraints | **not yet known** | Bolt product owner | **Unassigned** |

---

## 4. Proposed field-level contract

The shapes below are what the adapter in `src/bolt_sandbox/providers/bolt.py`
sends and expects. **They are the most likely thing to change.** The adapter
is isolated so that a change here touches one module.

### 4.1 `GET {base}/ride-products`

Response:

```json
{
  "data": [
    {
      "id": "bolt_ride_classic",
      "service_type": "ride",
      "display_name": "Bolt",
      "currency": "EUR",
      "timezone": "Europe/Berlin",
      "capabilities": {
        "booking_modes": ["on_demand", "scheduled", "flexible_date"],
        "stops_supported": true,
        "vehicle_classes": ["bolt", "bolt_xl"]
      },
      "availability": "available",
      "availability_source": "bolt_service_area",
      "source_version": "2026-10-01"
    }
  ]
}
```

Only products and areas that are genuinely enabled may be returned. A product
that is configured locally but not enabled downstream must not be offered.

### 4.2 `POST {base}/ride-estimates`

Request:

```json
{
  "product_id": "bolt_ride_classic",
  "booking_mode": "flexible_date",
  "pickup": {"latitude": 52.52, "longitude": 13.405},
  "dropoff": {"latitude": 52.51, "longitude": 13.39},
  "stops": [],
  "pickup_at": null,
  "booked_local_date": "2026-11-10",
  "timezone": "Europe/Berlin"
}
```

Response:

```json
{
  "data": {
    "fare": {"minimum": 1150, "maximum": 1450, "currency": "EUR"},
    "route": {"distance_meters": 4200, "duration_seconds": 780},
    "availability": "available",
    "availability_source": "bolt_service_area",
    "pricing_source": "bolt_pricing",
    "pricing_source_version": "2026-10-01",
    "routing_source": "bolt_routing",
    "routing_source_version": "2026-10-01"
  }
}
```

The stored estimate records `pricing_source`, `pricing_source_version`,
`routing_source`, and `routing_source_version`. A quote that cannot state
where its price came from must not be issued.

### 4.3 `POST {base}/bookings`

Headers: `Authorization: Bearer <service token>`, `Idempotency-Key: ride:{ride_id}`.

Request:

```json
{
  "reference": "ride_abc123",
  "product_id": "bolt_ride_classic",
  "booking_mode": "scheduled",
  "pickup": {"latitude": 52.52, "longitude": 13.405},
  "dropoff": {"latitude": 52.51, "longitude": 13.39},
  "stops": [],
  "pickup_at": "2026-11-10T14:30:00Z",
  "booked_local_date": null,
  "timezone": "Europe/Berlin",
  "requester": {"name": "Example business contact", "reference": "visit-42"},
  "passenger": {"name": "Guest Example", "locale": "en"},
  "driver_note": "Meet at the sample entrance",
  "expense_note": "Client visit - cost centre 4711"
}
```

Notes on the proposal:

- `reference` is this service's ride identifier and must be echoed back by the
  booking system so a booking can be reconciled without a second index.
- `driver_note` and `expense_note` are separate because Bolt treats them
  differently: the driver note reaches the driver, the expense note reaches
  the company's rides report. Conflating them loses one of them.
- The passenger's **phone number is not sent in this payload**. Bolt's
  published flow sends the passenger an SMS when the ride is booked, which
  implies Bolt already holds the passenger contact for a booking. This service
  holds its own copy of the passenger's number for the guest time-selection
  invitation. This is an open question, not a settled decision — see Q3.
- The idempotency key is derived from the ride identifier and never changes,
  so a retry of the same ride resolves to the same downstream booking.

Response:

```json
{
  "data": {
    "id": "bolt_booking_789",
    "status": "accepted",
    "provider_status": "searching",
    "driver": null,
    "source_version": "2026-10-01"
  }
}
```

### 4.4 `GET {base}/bookings/{reference}`

Returns the same object as 4.3. `404` means the booking system has no record
for that reference, which is a reconciliation failure rather than a transient
error.

### 4.5 `POST {base}/notifications`

Request:

```json
{
  "reference": "ride_abc123",
  "channel": "sms",
  "template_key": "flexible_booking_time_selection",
  "recipient_phone": "+15550102030",
  "locale": "en",
  "variables": {"booked_local_date": "2026-11-10", "timezone": "Europe/Berlin"}
}
```

Response:

```json
{
  "data": {"id": "bolt_msg_1", "status": "accepted", "source_version": "2026-10-01"}
}
```

### 4.6 Provider status mapping

The booking system's status is mapped onto the local ride states as follows.
Unmapped statuses are ignored and leave the local state unchanged — an
unrecognised status must never be guessed at.

| Provider status | Local ride state |
| --- | --- |
| `searching` | `SEARCHING` |
| `dispatch_window_open` | `DISPATCH_WINDOW_OPEN` |
| `driver_assigned` | `DRIVER_ASSIGNED` |
| `driver_arriving` | `DRIVER_ARRIVING` |
| `driver_arrived` | `DRIVER_ARRIVED` |
| `trip_started` | `TRIP_STARTED` |
| `completed` | `COMPLETED` |
| `cancelled` | `CANCELLED` |
| `no_drivers_available` | `NO_DRIVERS_AVAILABLE` |
| `failed` | `FAILED` |

---

## 5. Failure behaviour when a downstream system is slow or unavailable

This section must be agreed with each dependency owner before launch. The
proposed behaviour is:

| Situation | Proposed behaviour |
| --- | --- |
| Pricing system slow (> 2s) | The quote request fails with `503 provider_unavailable` and `Retry-After`. No price is invented and no quote is stored. |
| Pricing system unavailable | Same as above. A ride cannot be quoted, so it cannot be booked. |
| Booking submission times out | The submission is **uncertain**. The ride's `booking.state` becomes `uncertain`, the ride is **not** resubmitted, and a reconciliation read is scheduled. |
| Booking submission rejected (4xx) | The ride's `booking.state` becomes `failed` with a safe error code. The ride stays visible to the requester with its failure reason. No retry. |
| Booking status read times out | The previous state is kept. The read is retried with backoff. The ride is never moved backwards. |
| Booking status read returns an unknown status | The local state is unchanged and the raw status is recorded for inspection. |
| Messaging unavailable | The guest capability is still issued and the ride is still bookable; the notification status becomes `failed` and is retried. The guest can still be reached through an operator fallback. |
| Dispatch reports no drivers | The ride moves to `NO_DRIVERS_AVAILABLE` and the requester is notified through the event stream. |

**Rule:** a downstream failure is never converted into a successful-looking
local state. Where a downstream fact is unknown, the local record says so.

---

## 6. Authentication, authorization, data classification, and audit

| Question | Proposed answer | Needs a decision from |
| --- | --- | --- |
| How does this service authenticate to Bolt? | A Bolt-approved service identity with a short-lived token, not a static API key. | Identity owner |
| How are operators authenticated? | Bolt-approved operator identity, with roles for booking, assignment, and cancellation. | Identity owner |
| What is the passenger's contact data classification? | Personal data belonging to a third party (the guest). | Privacy owner |
| Where may data be processed? | To be confirmed; the service has no residency control today. | Privacy owner |
| What must be audited? | Booking submission, cancellation, driver assignment, credential issue/rotate/revoke, retention runs, operator replay of a webhook. | Security owner |
| What is the retention schedule? | Proposed in `docs/postgresql-schema.md` §6; needs approval. | Privacy owner |
| How is a key rotated or revoked in an emergency? | Not implemented. Required before live traffic. | Security owner |

---

## 7. Open decisions

These are the questions that must be answered before the service can serve a
real booking. Each has a role that must answer it.

| # | Question | Blocks | Answered by |
| --- | --- | --- | --- |
| Q0 | **Which integration path is this: an internal Bolt service, a partner API, or is this service itself the Ride Booker surface?** (Section 3.1.) | The entire field-level contract | Bolt product owner + platform owner |
| Q1 | Is Ride Booker the right first workflow, and is a business user booking for a guest the right first user? | Everything | Bolt product owner |
| Q2 | Which geography and which ride product are enabled first? | D1, D2 | Bolt product owner |
| Q3 | How does the driver reach the passenger, and may this service send the passenger's phone number to the booking system? | D4, D6 | Bolt privacy owner + product owner |
| Q4 | Does the booking system push status updates, or must this service poll? | D5, worker design | Bolt dispatch owner |
| Q5 | Does the guest's time-selection invitation go through Bolt messaging or through the business tool's own channel? Note that Bolt already sends the passenger an SMS when the ride is booked, so there may be two messages. | D6 | Bolt product owner |
| Q6 | What is the cancellation authority: the business user, the guest, or both, and up to when? | Cancel semantics | Bolt product owner |
| Q7 | What service identity and secret store are approved? | Step 3 | Identity owner |
| Q8 | What are the approved retention windows and residency expectations? | Step 6 | Privacy owner |
| Q9 | Is the public webhook surface required, or does the approved integration use internal events only? | Step 5 | Bolt product owner |
| Q10 | What are the agreed traffic and failure scenarios for load and security testing? | Step 7 | Bolt operations owner |
| Q11 | Must the first release carry Bolt for Business **groups**, **users**, and **travel policies**? If a booking is constrained by a travel policy or a spending limit, this service needs to know about it before it accepts the booking. | D8, booking validation | Bolt product owner |
| Q12 | Which **vehicle classes** are enabled per city, and how does this service learn the list for the city a ride is booked in? | D1, product configuration | Bolt catalogue owner |

---

## 8. What the repository implements today, against this contract

| Contract element | Implemented? | Notes |
| --- | --- | --- |
| D1 catalogue | Adapter only | `providers/bolt.py` implements the proposed shape; no Bolt system is connected. |
| D3 pricing/availability | Adapter only | Quotes carry the price source and version. |
| D4 booking submission | Adapter only | Submission is durable and idempotent; uncertain outcomes are reconciled, never resubmitted. |
| D5 booking status | Adapter only | Provider status drives ride transitions; a local operator entry never implies dispatch. |
| D6 messaging | Adapter only | The guest invitation is queued and marked `queued`/`not_sent` honestly. |
| D7 identity | No | The repository's own scoped application credentials are still in use. |
| Public webhooks | Yes | Endpoints, signed delivery, retries, dead-letter, and replay are implemented against this repository's own event contract. |
| Retention | Implemented, unapproved | Policies run and are audited; the windows are proposals. |

---

## 9. Exit criterion for this milestone

This milestone is complete when **all** of the following are true:

1. **Q0 is answered.** The integration path is settled: an internal Bolt
   service, a partner API, or this service being the Ride Booker surface.
   Nothing else in this document can be finalised before that, because it
   determines who writes the contract.
2. Q1 and Q2 are answered by a named Bolt product owner.
3. D1 through D6 each have a named owner and an agreed interface.
4. The sequence diagram in section 2 and the field-level contract in
   section 4 are replaced by the versions those owners approved.
5. Section 5 (failure behaviour) is agreed with each dependency owner.
6. Section 6 (identity, data classification, audit) is agreed with the
   security and privacy owners.

Until then, the correct state of this repository is: *a working-shaped
implementation of a proposal, ready to be corrected by the owners it needs.*
