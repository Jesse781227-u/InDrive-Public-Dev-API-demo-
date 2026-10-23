# inDrive Developer API Contract

This contract defines the simulated inDrive developer API surface: product discovery, fare estimates, booking, negotiation, lifecycle updates, event access, and webhook delivery. Ride and delivery resources have separate schemas and validation while sharing authentication, idempotency, pagination, and observability conventions.

**Status.** This portfolio sandbox demonstrates an inDrive-style API integration. No live inDrive service is connected; the behaviour below is produced by a local simulation. The product design is set out in [`product-contract.md`](product-contract.md).

## 1. Contract choices

### Quotes are separate resources/endpoints

Use `POST /v1/ride-estimates` and `POST /v1/delivery-quotes`, not one polymorphic `POST /estimates`. Both are "quote" experiences in the shared platform, but fields and validation differ: ride mode/time zone/stops versus sender/recipient/package measurements. Separate endpoints and database tables reject invalid cross-service shapes early and prevent a parcel from being represented as a passenger journey. `GET /v1/products` remains shared and each product explicitly carries `service_type` and service-specific capabilities.

### Shared contract conventions

- All resource routes begin `/api/indrive/v1`. The URL convention is `/api/{namespace}/v1/{resource}`; the namespace separates APIs developed by different teams, and this product is one.
- App/environment-scoped API key or client-credentials auth. Separate `test` and `live`.
- **Live mutations can be made read-only.** A deployment sets `LIVE_MUTATIONS_ENABLED=false` to refuse `/v1` mutations in the `live` environment with `403 environment_read_only`.
- Example scopes: `products:read`, `ride_estimates:write`, `delivery_quotes:write`, `rides:read`, `rides:write`, `deliveries:read`, `deliveries:write`, `webhooks:read`, `webhooks:write`, `events:read`, `keys:read`, `keys:write`, `applications:read`, `applications:write`. Scope does not imply another scope.
- API mutations carry a client-generated `idempotency_key` UUID in the request body, so a retry can never create a second ride. The `Idempotency-Key` header is accepted as an alternative. Device location writes instead use a required payload `update_id` UUID so retries are bound to the report. Errors use the `meta` envelope with a stable `meta.reason`, the request ID as `meta.debug_id`, and the correct HTTP status. Every response includes `X-Request-Id`; collection pages use opaque app/environment/filter-bound cursors.
- Resources use opaque IDs; times use RFC 3339 UTC except requested local scheduling fields, which also identify an IANA time zone and explicit offset when ambiguous; currency uses ISO code and integer minor units.
- Resources carry an `etag` holding their version. A `PATCH` may send it back in `If-Match`; a mismatch is `412 Precondition Failed`.
- No API returns or accepts raw credentials through query strings. Secrets appear once, are never logged, and webhook consumers verify the raw request body signature.
- Guest action capability is a separate one-ride/one-operation secret, never a ride ID. No guest listing/read-by-ride-ID route exists.
- Fixture inputs are rejected by runtime quote routes. Test fixtures are isolated and explicitly labeled.

### Prices and routes name their source

Every quote and every ride states where its recommended fare and its route came from, and which version of that source was used: `fare_source`, `fare_source_version`, `routing_source`, `routing_source_version`. A fare that cannot name its source is not issued; a request against a product with no usable fare table fails with `503 pricing_unconfigured`.

### The fare is negotiated, not looked up

The fare model is peer to peer. The platform publishes a **recommended
minimum bidding fare** for a route; the requester proposes what to pay, and
drivers accept, counter, or decline. There is no fixed price and therefore no
price range.

The consequences for this contract:

| Field | Meaning |
|---|---|
| `fare.recommended` | The recommended minimum fare for the route, in minor units. Never null. |
| `fare.offered` | What the requester proposed. Defaults to `fare.recommended` when the requester does not say. Never below `recommended`. |
| `fare.agreed` | What was actually agreed, when a driver accepted the offer or the requester accepted a counter-offer. Null until then. |

`fare.source` and `fare.source_version` name where the recommendation came
from. A fare that cannot name its source is not issued.

The negotiation itself is visible:

- `GET /api/indrive/v1/rides/{ride_id}/offers` lists the drivers' responses:
  who responded, what they asked for, their rating, their vehicle, their
  arrival estimate, and whether the offer is still open.
- `PATCH /api/indrive/v1/rides/{ride_id}` with `{"accepted_offer_id": "..."}`
  accepts one counter-offer. The ride becomes `DRIVER_ASSIGNED` and
  `fare.agreed` is set.
- `PATCH /api/indrive/v1/rides/{ride_id}` with `{"offered_fare": 900}` makes
  a new offer instead. The ride returns to `OFFERED` and the previous offers
  are closed.
- **The fare cannot be changed once the ride is `DRIVER_ASSIGNED`.** This
  matches the rule that the fare can only be changed while the offer is
  still open.

A quote does not reserve a driver.

### The dispatch is simulated

`POST /api/indrive/v1/rides` returns `202 Accepted`. It commits the ride, its transition, its event, and any webhook delivery intent, and then queues durable work for the worker. The worker puts the offer on the table and collects the simulated drivers' responses, outside any lock-holding transaction.

The dispatch is idempotent: a ride's identifier determines its responses exactly, so a replayed ride is the same ride.

`booking.state` reports what is known:

| State | Meaning |
| --- | --- |
| `pending` | The offer has not gone live yet. |
| `responded` | The offer is live and the simulated drivers have responded. |
| `assigned` | A driver was chosen, by the requester or by the offer lapsing. |
| `unconfirmed` | The dispatch was simulated as never confirming. |
| `failed` | The dispatch could not be simulated. |
| `cancelled` | The ride was cancelled. |

A dispatch failure is never converted into a successful-looking state.

## 2. v1 endpoint map

**Status** lists the success code. Every v1 route requires valid app/environment auth except scoped guest action routes. The `/developers` sandbox signup endpoint is public, test-only, and rate-limited.

This table is the v1 contract. The implementation status of each route is summarised in the README. No outside ride platform, dispatcher, or messaging route is connected: the dispatch and the passenger messaging are produced by the local simulation.

| Method | Path | Purpose | Required scope | Success |
|---|---|---|---|---|
| `POST` | `/developers/api/apps` | Create a sandbox app, select API areas, and issue its initial one-time test key. Public, rate-limited; creates only the `test` environment. | None; source-network limit | `201` |
| (operator control plane) | Provision live applications, environments, scopes and products | Operator action; public signup never grants live access. | Operator role | N/A |
| `POST` | `/api/indrive/v1/oauth/token` | App client-credentials token. **Not implemented.** The repository issues scoped application bearer keys instead. | Client credentials | `200` |
| `GET` | `/api/indrive/v1/applications/me` | Read authenticated app/environment. **Not implemented.** | `applications:read` | `200` |
| `PATCH` | `/api/indrive/v1/applications/me` | Update allowed app metadata. **Not implemented.** | `applications:write` | `200` |
| `GET` | `/api/indrive/v1/keys` | List app key metadata and scopes; never returns secrets. | `keys:read` | `200` |
| `POST` | `/api/indrive/v1/keys` | Create a key with a subset of the calling key's scopes; secret returned once and encrypted for idempotent replay. | `keys:write` | `201` |
| `DELETE` | `/api/indrive/v1/keys/{key_id}` | Revoke an app key. | `keys:write` | `200` |
| `GET` | `/api/indrive/v1/usage` | Read recent usage by endpoint for this app/environment. | `usage:read` | `200` |
| `GET` | `/api/indrive/v1/products` | List the configured products, optionally filtered by `service_type` (`ride` or `delivery`). | `products:read` | `200` |
| `GET` | `/api/indrive/v1/products/{product_id}` | Read product/capability summary. | `products:read` | `200` |
| `POST` | `/api/indrive/v1/ride-estimates` | Quote passenger journey for selected ride product and booking mode. | `ride_estimates:write` | `201` |
| `POST` | `/api/indrive/v1/delivery-quotes` | Quote parcel movement for delivery product and package; the response carries the recommended minimum fare and its source, and the package is checked against the product policy. | `delivery_quotes:write` | `201` |
| `POST` | `/api/indrive/v1/rides` | Create on-demand, fixed scheduled, or flexible-date guest ride from one ride estimate. | `rides:write` | `202` |
| `GET` | `/api/indrive/v1/rides` | List rides owned by the authenticated application/environment, newest first with a signed opaque cursor. | `rides:read` | `200` |
| `GET` | `/api/indrive/v1/rides/{ride_id}` | Read owned ride. | `rides:read` | `200` |
| `PATCH` | `/api/indrive/v1/rides/{ride_id}` | Update a ride: cancel it, reschedule it, accept a driver offer, or make a new offer. The operation is selected by the body, not by a verb in the path. | `rides:write` | `200` |
| `GET` | `/api/indrive/v1/rides/{ride_id}/offers` | List the drivers' responses to the requester's fare offer. | `rides:read` | `200` |
| `POST` | `/api/indrive/v1/rides/{ride_id}/location` | Ingest one authorized, ride-bound device-reported location observation. | Dedicated short-lived device credential (`rides:location:write`) | `201` |
| `POST` | `/api/indrive/v1/rides/{ride_id}/status` | Apply the next allowed lifecycle transition from the assigned device. | Dedicated short-lived device credential (`rides:lifecycle:write`) | `202` |
| `GET` | `/api/indrive/v1/rides/{ride_id}/location` | Read latest sufficiently fresh device-reported location only in an eligible ride state. | `rides:read` | `200` |
| `GET` | `/api/indrive/v1/rides/{ride_id}/driver` | Read limited assigned driver summary through ride ownership. | `rides:read` | `200` |
| `POST` | `/api/indrive/v1/guest-bookings/select-time` | Consume one-use flexible-booking capability; `Authorization: GuestAction <token>`, no ride ID in path. | Single-purpose guest capability; no app credential or OAuth scope | `200` |
| `POST` | `/api/indrive/v1/test/guest-notifications/{notification_id}/retrieve` | Retrieve a guest action capability from the local test control plane. Test-only, app-scoped and audited. | `rides:read` | `200` |
| `POST` | `/api/indrive/v1/deliveries` | Create parcel delivery from one delivery quote; the sender's offer becomes the recommended minimum or the proposed fare. | `deliveries:write` | `202` |
| `GET` | `/api/indrive/v1/deliveries` | List app deliveries, cursor-paginated. | `deliveries:read` | `200` |
| `GET` | `/api/indrive/v1/deliveries/{delivery_id}` | Read owned delivery. | `deliveries:read` | `200` |
| `PATCH` | `/api/indrive/v1/deliveries/{delivery_id}` | Update a delivery; cancellation only. | `deliveries:write` | `200` |
| `POST` | `/api/indrive/v1/webhooks` | Create HTTPS event endpoint; signing secret shown once. | `webhooks:write` | `201` |
| `GET` | `/api/indrive/v1/webhooks` | List endpoints. | `webhooks:read` | `200` |
| `GET` | `/api/indrive/v1/webhooks/{webhook_id}` | Read endpoint metadata. | `webhooks:read` | `200` |
| `PATCH` | `/api/indrive/v1/webhooks/{webhook_id}` | Update URL/subscriptions/enablement. | `webhooks:write` | `200` |
| `DELETE` | `/api/indrive/v1/webhooks/{webhook_id}` | Disable endpoint without deleting event history. | `webhooks:write` | `204` |
| `POST` | `/api/indrive/v1/webhooks/{webhook_id}/rotate-secret` | Rotate signing secret and disclose overlap. | `webhooks:write` | `200` |
| `GET` | `/api/indrive/v1/webhooks/{webhook_id}/deliveries` | Inspect delivery records/attempt status. | `webhooks:read` | `200` |
| `POST` | `/api/indrive/v1/webhooks/{webhook_id}/deliveries/{delivery_id}/replay` | Queue manual replay. | `webhooks:write` | `202` |
| `GET` | `/api/indrive/v1/events` | App event feed; filters by event type/resource/date. | `events:read` | `200` |
| `GET` | `/api/indrive/v1/events/{event_id}` | Read immutable event. | `events:read` | `200` |
| `GET` | `/api/indrive/v1/simulation` | Read the simulation's pace. | `simulation:read` | `200` |
| `PATCH` | `/api/indrive/v1/simulation` | Change the simulation's pace. | `simulation:write` | `200` |

No driver/courier directory, direct messaging, passenger account, payment, routing, or booking marketplace is included.

### Disabling the delivery surface

`DELIVERY_SURFACE_ENABLED=false` takes the parcel-delivery routes out of service. They then return `403 delivery_surface_deferred`, and delivery products are omitted from `GET /v1/products`. When enabled, delivery negotiation and courier progress are simulated locally; no courier network is connected.

Ride monitoring responses reuse the same safe ride serialization as `GET /v1/rides/{ride_id}`. `GET /v1/rides` returns `{data: [...], has_more, next_cursor}`; cursor payloads are signed, time/id ordered, and bound to the authenticated application and environment. Driver summaries expose only a display label, optional vehicle description, and assignment timestamp; they contain no database or device identifier. App-facing driver/location reads return `404 resource_not_found` outside the caller's tenant/environment, `409 ride_terminal` after a terminal state, and `409 ride_driver_unassigned` when no assignment exists. Location reads also require state `DRIVER_ASSIGNED`, `DRIVER_ARRIVING`, `DRIVER_ARRIVED`, or `TRIP_STARTED`; other states, missing reports, or a report older than 120 seconds return `409 ride_location_unavailable`.

Device ingestion uses `Authorization: DriverDevice dd_<environment>_<public-id>.<secret>`. The local operator command explicitly assigns an operator-provided driver summary and authorizes a device for one ride; the short-lived credential is bound to that assignment, permits `rides:location:write` and `rides:lifecycle:write`, expires within 24 hours, and is stored only as a keyed digest. It is distinct from application bearer keys. Driver names, vehicle summaries, and assignments are operator-entered and are not verified against a real fleet. Assignment and tenant/environment are checked again in each write transaction. A report requires a client-generated UUID `update_id`, numeric latitude/longitude, `accuracy_meters` in `(0,500]` by default, and RFC 3339 `observed_at` with an offset. `DRIVER_LOCATION_MAX_ACCURACY_METERS` configures this observation-acceptance ceiling; it is not a ride or delivery distance requirement. Readings up to 500 m accuracy may be useful for approximate driver visibility, but do not establish a precise position. Any future pickup/drop-off confirmation must use a separate, stricter rule and cannot rely on location alone. Observation time must be no more than 120 seconds old or 30 seconds in the future and strictly newer than the last accepted report. Repeating the same update ID and payload returns the original success; reusing it with different data conflicts. Responses include `observed_at` (device time), `received_at` (server time), accuracy, and source `driver_device_reported`. The browser/OS geolocation service may use GPS, Wi-Fi, or other sources; the API trusts the authorized request and cannot attest to device integrity or sensor origin. No location exists until an OS/browser-permission-granted device sends a valid reading; there is no interpolation or fallback.

Status request example: `POST /v1/rides/{ride_id}/status` with `{"update_id":"<uuid>","status":"DRIVER_ARRIVING"}` and the same `DriverDevice` authorization. Only the immediate allowed next state is accepted, update IDs are retry-safe, and server time is used for lifecycle timestamps. The browser page currently submits a location observation only; a driver client can call this documented status route after the assigned driver explicitly reports a supported action.

Ride list/detail/driver/location and device status writes are implemented. An operator assigns an eligible pending ride; its assigned device can then advance it through ordered states. Automated dispatch is not configured for rides; deliveries instead run the simulated courier workflow, which puts the sender's offer on the table and carries the parcel to the recipient. The browser client at `/driver-client` requests one device location reading after an explicit action. Remote browser use requires HTTPS, OS/browser permission, and an authorized assigned device.

`POST /v1/rides/{ride_id}/status` accepts `{"update_id":"<uuid>","status":"DRIVER_ARRIVING"}` from the ride-bound device credential. Only the next allowed transition is accepted; retries with the same update UUID and target replay safely. Ride lifecycle/status timestamps are server receipt times. The device endpoint does not authorize assignment or dispatch by itself.

`GET /internal/metrics` is a separate operational endpoint, not part of `/v1`. It requires the configured `METRICS_TOKEN` bearer secret and reports PostgreSQL-persisted request observations, pending outbox jobs, device-location observation age, and ride transitions. Counts over `METRICS_WINDOW_SECONDS` are rolling-window gauges, not monotonic counters; HTTP error counts include statuses `400` and above. Assignment transitions are persisted operator/device-reported state changes, not dispatch outcomes. It does not include personal labels. If the token is unset, metrics are unavailable (`503`).

`GET /v1/usage?days=7` is the app-facing subset: request and error totals grouped by endpoint for the authenticated application/environment, over 1–30 days. It also reports the configured per-app, per-endpoint requests-per-minute ceiling. This is telemetry, not billing or a commercial quota system. Signup and setup instructions are at [`developer-onboarding.md`](developer-onboarding.md).

## 3. Request and response shapes

Examples use placeholder values and are intentionally nonfunctional. Sample IDs, names, phone numbers, routes and prices are fictional. `environment` is always explicit in returned representations.

### Product discovery

```json
{
  "data": [{
    "id": "prd_ride_sample",
    "service_type": "ride",
    "display_name": "Sample ride",
    "capabilities": {
      "booking_modes": ["on_demand", "scheduled", "flexible_date"],
      "stops_supported": true
    },
    "service_area": {"id": "area_sample", "timezone": "Africa/Lagos"},
    "currency": "NGN",
    "availability": "unconfigured",
    "availability_source": "local_simulation",
    "environment": "test"
  }],
  "has_more": false,
  "next_cursor": null
}
```

Delivery products use `service_type: "delivery"` and `capabilities.package_constraints` read from the configured product and service-area policy. Ride-only fields never appear on delivery products and vice versa.

### Ride quote

`POST /v1/ride-estimates`:

```json
{
  "product_id": "prd_ride_sample",
  "booking_mode": "flexible_date",
  "booked_local_date": "2026-11-10",
  "timezone": "Africa/Lagos",
  "pickup": {"latitude": 52.52, "longitude": 13.405, "address": "Sample pickup"},
  "dropoff": {"latitude": 52.51, "longitude": 13.39},
  "stops": []
}
```

For `on_demand`, omit all schedule fields. For `scheduled`, provide `pickup_at` RFC 3339 with offset and `timezone`; for `flexible_date`, provide local date/time zone but no `pickup_at`. The endpoint rejects fields inappropriate to its `booking_mode`. The estimate binds the mode and schedule/date so `POST /v1/rides` cannot change quote intent.

The response has `id: est_*`, `service_type: ride`, `booking_mode`, the bound schedule, the route and stops, the recommended fare with currency, `fare.source`, `fare.source_version`, `route_source`, `route_source_version`, `availability`, `availability_source`, the expiry, and the environment. `distance_meters` and `duration_seconds` are `null` while no routing source is connected. A quote does not reserve a driver. Missing or invalid fare-table configuration returns `503 pricing_unconfigured`.

### Guest ride creation (requester and passenger are distinct)

`POST /v1/rides`, idempotency protected:

```json
{
  "estimate_id": "est_sample",
  "requester": {
    "name": "Example business contact",
    "email": "requester@example.invalid",
    "reference": "visit-42"
  },
  "passenger": {
    "name": "Guest Example",
    "phone": "+15550102030",
    "locale": "en"
  },
  "driver_note": "Meet at the sample entrance",
  "expense_note": "Client visit - cost centre 4711",
  "offered_fare": 1200,
  "idempotency_key": "6f1b0e1a-3f5e-4f2a-9d3b-1c0b2f5a7e11",
  "metadata": {"booking_ref": "demo-42"}
}
```

`driver_note` and `expense_note` are separate because they go to different
places: the driver note reaches the driver, and the expense note reaches the
company's rides report. Conflating them loses one of them.

`offered_fare` is what the requester proposes. It defaults to the quote's
recommended fare, which is what the app pre-fills, and it may not be
below it. `idempotency_key` is a client-generated UUID.

Requester is the authenticated app/business contact arranging the ride; passenger is the person riding. The guest does not require an API account. The server validates phone syntax, consumes the estimate once, and returns `202` with ride ID, booking mode, initial state, requester/passenger-safe fields, `pickup_at` where fixed/selected, and a `dispatch` block describing what is known about the dispatch. No guest action secret appears in a ride response or event. For flexible rides the response indicates `FLEXIBLE_BOOKING_OPEN`; the guest notification is simulated, and the test control plane makes the guest action available for retrieval.

The `booking` block:

```json
{
  "booking": {
    "mode": "simulated",
    "simulated": true,
    "state": "pending",
    "provider_booking_id": null,
    "error_code": null,
    "submitted_at": null,
    "last_reconciled_at": null
  }
}
```

`state` is one of `pending`, `responded`, `assigned`, `unconfirmed`, `failed`, or `cancelled`.

Guest time selection uses `Authorization: GuestAction <single-use-token>`, a required `Idempotency-Key`, and body:

```json
{
  "local_date": "2026-11-10",
  "local_time": "14:30:00",
  "timezone": "Africa/Lagos",
  "utc_offset": "+01:00"
}
```

The token authorizes only choosing a valid time for one booking once. The idempotency record is scoped to the booking's app/environment, guest action route, and action-token digest; a same-key replay returns the original safe response, and a different key cannot reuse a consumed capability. No public route accepts a ride ID for guest redemption/read. Expired, revoked, invalid or consumed tokens return a stable non-enumerating error.

### Delivery quote and creation

`POST /v1/delivery-quotes`:

```json
{
  "product_id": "prd_delivery_sample",
  "pickup": {"latitude": 52.52, "longitude": 13.405},
  "dropoff": {"latitude": 52.51, "longitude": 13.39},
  "package": {
    "description": "Sample document envelope",
    "dimensions_mm": {"length": 240, "width": 160, "height": 20},
    "weight_grams": 300,
    "category": "documents"
  }
}
```

Quote response uses `dqt_*`, `service_type: delivery`, package measurements, null/unconfigured route fields, configured price and source, quote expiry, and policy version. Package constraints are checked against the selected operator product configuration. Example prices are test fixtures. No formula-based fare or road distance/ETA is returned.

`POST /v1/deliveries`:

```json
{
  "quote_id": "dqt_sample",
  "requester": {"name": "Example business contact", "reference": "parcel-19"},
  "sender": {"name": "Sender Example", "phone": "+15550102030"},
  "recipient": {"name": "Recipient Example", "phone": "+15550102031"},
  "pickup_note": "Meet at the sample curbside pickup",
  "dropoff_note": "Recipient meets courier at the sample curb"
}
```

The response is `202` with `del_*`, `service_type: delivery`, package summary, sender/recipient-safe fields, initial `REQUESTED` status, configured price source and environment. It contains no passenger ride fields. The delivery is dispatched by the local simulation: the offer goes live, simulated couriers respond, the sender chooses one, and the parcel is carried through the handoffs up to the recipient. No real courier, operator, message or recipient confirmation is fabricated.

### Stable errors, IDs, pagination, idempotency

Errors use an application/problem+json-compatible body such as:

```json
{
  "meta": {
    "code": 409,
    "reason": "quote_already_consumed",
    "message": "Create a new quote before retrying this operation.",
    "title": "Quote already consumed",
    "debug_id": "req_sample",
    "details": [
      {"message": "Create a new quote before retrying this operation.", "fields": ["quote_id"]}
    ]
  }
}
```

This is the error shape the product publishes. `meta.code` repeats the HTTP status so
a client need not read it twice, `meta.reason` is the stable machine-readable
code to branch on, `meta.message` and `meta.title` are for people, and
`meta.debug_id` ties the failure to the server logs.

Branch on `meta.reason`, not on message text. Cross-app/environment reads are indistinguishable from absent IDs (`404`). Missing scopes return `403 insufficient_scope`; malformed JSON `400`; well-formed invalid fields `422`; state/idempotency conflicts `409`; rate limit `429` with `Retry-After`. All authenticated mutations require an idempotency key, scoped by app/environment/method/normalized route and bound to canonical request hash. Cursor pagination orders by `created_at DESC, id DESC`, returns the collection under its resource name with `prev`/`next` cursors, and rechecks ownership on every page. 

## 4. Events and webhook contract

Shared event envelope: `id`, namespaced `type`, UTC `created_at`, `api_version`, `environment`, `resource_type`, resource ID, per-resource `sequence`, and `data` snapshot. State changes use `ride.*` or `delivery.*`; no ambiguous `trip.*` lifecycle. Resource sequences are independent; they do not impose global ordering. Scheduled events include schedule mode and timestamps but exclude guest capability/token and redact/minimize phone data.

The envelope is serialised **once**, at commit time, into the exact bytes that are delivered. Webhook signatures are computed over those stored bytes, so a signature can never be invalidated by a later re-serialisation that differs in key order or spacing.

### 4.1 Webhook registration

`POST /v1/webhooks` accepts an HTTPS `url` and a non-empty `event_types` array. Event types may be an exact type (`ride.requested`), a group (`ride.*`), or `*`. An unknown event type is rejected with `422 invalid_field`.

The destination URL is validated at registration and re-validated immediately before every delivery:

- the scheme must be `https`;
- the URL must not contain embedded credentials, a fragment, or a non-standard port;
- the host must resolve to a publicly routable address — a private, loopback, link-local, multicast, or reserved address is refused.

`WEBHOOK_ALLOW_PRIVATE_TARGETS` relaxes the address check for a local integration harness. The live environment refuses to start with it enabled.

The signing secret is 256 bits, returned once in the `signing_secret` field, and stored encrypted at rest. `POST /v1/webhooks/{id}/rotate-secret` issues a new version and discloses the window during which the previous secret is still accepted (`previous_secret_accepted_until`).

### 4.2 Delivery

Delivery headers:

| Header | Value |
| --- | --- |
| `X-inDrive-Event-Id` | The event's public identifier. |
| `X-inDrive-Event-Type` | The event type. |
| `X-inDrive-Signature` | `v1=<hex>` — `HMAC-SHA256(secret, "<timestamp>.<raw body>")`. |
| `X-inDrive-Signature-Timestamp` | The RFC 3339 timestamp used in the signature. |
| `X-inDrive-Signature-Version` | The secret version that signed the request. |
| `X-inDrive-Delivery-Id` | The delivery's public identifier. |
| `X-inDrive-Attempt` | The attempt number, starting at 1. |

Rules:

- a redirect is a failure; redirects are never followed;
- only a `2xx` within the configured timeout succeeds;
- a `3xx` is a failure, not a success;
- the body is the stored event bytes, byte for byte.

Retries use exponential backoff with bounded jitter, up to `WEBHOOK_MAX_ATTEMPTS` attempts and a `WEBHOOK_DEADLINE_HOURS` deadline. A delivery that exhausts both is **dead-lettered**: it stays inspectable through `GET /v1/webhooks/{id}/deliveries` and can be replayed with
`POST /v1/webhooks/{id}/deliveries/{delivery_id}/replay`. Replay preserves the event identifier and body and resets the attempt count.

Delivery is **at least once**; duplicates are expected. Per-endpoint, per-resource order is preserved: a later sequence for the same endpoint and resource is held until the earlier one has succeeded or been dead-lettered.

PostgreSQL event, delivery, and attempt rows are authoritative. Redis is not used for webhook scheduling.

### 4.3 The worker never holds a lock while waiting on a remote host

A delivery is claimed in one transaction, the outbound request is performed outside any transaction, and the outcome is recorded in a further transaction. An expired lease is returned to the pending queue so a worker that dies mid-delivery does not strand the delivery.

## 5. Runtime alignment and policy decisions

- [`ride-state-machine.md`](ride-state-machine.md) documents the supported runtime transitions, including the delivery journey states.
- [`postgresql-schema.md`](postgresql-schema.md) maps each resource and transition to separate domain tables, durable jobs, event rows, idempotency, and webhook attempts.
- `ride_estimates` uniquely create one `rides` row; `delivery_quotes` uniquely create one `deliveries` row. Neither quote can be consumed by the other service.
- Per-resource sequence is shared by transition, event and current projection. Create sequence is 1; next transition increments once. Resource mutation, transition, event, matched webhook delivery and outbox jobs commit atomically.
- On-demand, fixed scheduled and flexible-date are distinct ride booking modes; scheduled dispatch is an explicit persisted window. Delivery uses courier-specific resource/status fields and separate courier assignments/locations.
- `GET /v1/products` exposes `service_type`. The quoted routes separate service schemas. Shared auth, cursor, errors, idempotency, events and webhooks do not merge ride/delivery resources.
- Service-area policy defines schedule dates/windows, time-zone handling, expiry, dispatch lead, search deadline, cancel/reschedule cutoff, and delivery package limits.
- **A ride's status is changed by the app, the guest capability, the scheduler, an
  authorized device, or the simulation - and by nothing else.** A `simulation`
  actor appears in the transition history when the simulation moved the ride on.
  The operator command remains a development workflow and never implies a
  dispatch.
- **The simulation drives the dispatch.** The offer goes live, the simulated drivers respond, and the ride advances through the intermediate states one transition at a time, so the history shows every state it passed through.
- Demo products carry a fixed test-only recommended-fare table, marked in responses; route distance and ETA are unavailable, and the fare source is reported alongside the fare.
- A deployment can set `LIVE_MUTATIONS_ENABLED=false` to refuse `/v1` mutations in the `live` environment with `403 environment_read_only`.

The `/driver-client` browser integration requires HTTPS except for localhost, explicit user action, browser/OS location permission, an enrolled device, and secure delivery of the short-lived credential. It submits device-reported data; the API cannot verify the sensor source or device integrity. A reported location is never proof of identity or proof of pickup. Delivery progression runs through the simulated courier workflow: the assigned courier's journey passes through the handoffs from pickup to recipient, and the transition history shows each state it passed through.
