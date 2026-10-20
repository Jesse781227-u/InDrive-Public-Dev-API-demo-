# inDrive Ride Operations API

A backend for creating and tracking ride and delivery bookings on the inDrive
platform, built around inDrive's **peer-to-peer fare model**: the platform
publishes a recommended minimum fare, the requester proposes what to pay, and
drivers accept, counter, or decline.

**This repository is an inDrive project.** It follows inDrive's published API
conventions — URL shape, error envelope, cursor pagination, idempotency,
conditional updates — from inDrive's own engineering handbook.

## Why inDrive and not Bolt

Bolt already ships **Ride Booker**, an access-controlled guest-booking product
with SMS, expense notes, and vehicle selection. Building a parallel Bolt
Ride Booker backend would duplicate a product that already exists.

inDrive is a different platform with a different model, and it has published
enough of that model to build against. That model is the substance of this
repository, not a relabelling:

| | A fixed-price platform | inDrive |
| --- | --- | --- |
| Fare | A price range looked up from a pricebook | A **recommended minimum bidding fare**; the rider proposes what to pay |
| Drivers | Assigned by a dispatch engine | **Accept, counter, or decline** the offer; the rider chooses |
| Ride types | Static per product | **Comfort** and **XL**, per city, and changing |
| Price changes | Fixed once booked | **Only while the offer is open** — never mid-ride |

A quote therefore publishes one recommended amount. A ride records the amount
that was offered, and optionally the amount that was agreed. Every driver
response is a first-class record, because the price that was refused is as
much a part of the transaction as the price that was accepted.

## What is true today, and what is not

| Area | State | Detail |
| --- | --- | --- |
| Ride estimating, booking, cancellation, rescheduling | **Implemented** | Full request/response handling, idempotency, tenant scoping, and a server-validated state machine. |
| Fare negotiation | **Implemented** | Recommended fare, offered fare, agreed fare, driver offers, acceptance, and re-offering. |
| Flexible-date guest booking | **Implemented** | One-time guest capability, time selection, expiry, and rescheduling. See Q13 — inDrive's consumer app does not schedule city rides, so this mode may have no inDrive counterpart. |
| Guest passenger notification | **Adapter only** | The invitation is queued through the messaging adapter. The local environment has no messaging route, so the status honestly reads `not_sent`. |
| Order submission to the owning system | **Adapter only** | The adapter implements a proposed contract. No inDrive system is connected. |
| Order status reconciliation | **Adapter only** | The provider's status drives the ride state. A local operator entry never implies a dispatch. |
| Fare and availability | **Adapter only** | Estimates carry the fare and route source and version. The local environment uses a configured recommended-fare table. |
| Webhook event delivery | **Implemented** | Endpoint registration, signed delivery over exact bytes, retries with backoff, dead-lettering, replay, and per-resource ordering. |
| Retention and deletion | **Implemented, unapproved** | Policies run and are audited. The windows are proposals awaiting the privacy owner. |
| Parcel delivery | **Deferred** | The code exists; the surface is switched off for the first release with `DELIVERY_SURFACE_ENABLED=false`. |
| Driver device reporting | **Development workflow** | An operator binds a device to a ride and the device reports its own location and status. This is **not** an inDrive driver app and the API cannot verify that a report came from an inDrive driver or from GPS. |
| Payments, billing, driver applications | **Not implemented** | Out of scope for the first release. |

Read [`docs/indrive-integration-contract.md`](docs/indrive-integration-contract.md)
before treating any of the "adapter only" rows as an integration. That document
is the **proposal** that an inDrive product owner, platform owner, privacy
owner, and operations owner must review and replace with an approved contract.

### The rule this codebase follows

> A downstream fact that is unknown is reported as unknown.

No fare, availability, dispatch outcome, notification, or order identifier is
ever invented. When no downstream system is connected, the API reports
`unconfigured`, `not_sent`, `local`, or `pending` — never a fabricated
success.

## What inDrive publishes, and what it does not

- **Published conventions, followed here.** inDrive's engineering handbook
  fixes the URL shape (`/api/{namespace}/v1/{resource}/{id}`), bearer JWT
  authentication, a body `idempotency_key` UUID, `etag` plus `If-Match` with
  `412` on a stale version, a `meta` error envelope, and
  `{"<resource>": [...], "cursors": {...}}` collections. The table in the
  contract document maps each rule to this service.
- **Published product behaviour, modelled here.** The recommended minimum
  bidding fare; the accept/counter/decline negotiation; Comfort and XL as
  per-city ride types; the 90-day City-to-City horizon; the expense note that
  reaches the rides report; the note for the driver; and the passenger SMS.
- **Not published: a ride API.** inDrive's developer portal publishes only
  Food, Stores, Self Service, and Micromobility. There is no published ride,
  business, or fleet API — so the integration is necessarily an internal
  inDrive service, a partner API granted under agreement, or this service
  being the client-side surface itself. That decision is question **Q0**, and
  it gates everything else.
- **Fleet and business delivery are adjacent products** this repository's
  driver-assignment and courier machinery already resembles. They are the
  obvious second and third releases.

## Architecture

```
src/indrive_ops/
  api.py              HTTP surface: routes, validation, idempotency, pagination
  app.py              application factory, health, metrics, operator commands
  auth.py             scoped application credentials and driver-device credentials
  config.py           configuration and fail-closed production validation
  crypto.py           authenticated encryption for guest capabilities and webhook secrets
  db.py               ORM model
  errors.py           the inDrive `meta` error envelope
  events.py           canonical event envelope and wire bytes
  http.py             bounded HTTP transport with no redirect following
  providers/          downstream adapters (catalogue, fare, orders, messaging)
  repository.py       idempotency, quote consumption, event emission, outbox
  retention.py        retention and deletion policies with an audit trail
  ride_states.py      ride state machine
  ride_transitions.py the single place a ride status changes
  webhooks.py         webhook target validation, signing, retry policy
  webhook_service.py  endpoint management, fan-out, delivery execution
  worker.py           the durable worker
```

### The provider seam

Request handlers never call a downstream system directly. They resolve a
*contract* through an adapter:

| Contract | Adapter | Local behaviour | Downstream behaviour |
| --- | --- | --- | --- |
| Catalogue | `providers/registry.py` | Local product table | `GET /ride-products` |
| Fare and availability | `providers/registry.py` | Configured recommended-fare table | `POST /ride-estimates` |
| Orders | `providers/registry.py` | Local record is authoritative | `POST /orders`, `GET /orders/{id}`, `PATCH /orders/{id}` |
| Messaging | `providers/registry.py` | Not sent | `POST /notifications` |

The provider is selected explicitly with `RIDE_PROVIDER`. There is no implicit
fallback: a deployment that selects `indrive` without a complete configuration
**refuses to start**.

### Why an order submission is not a request handler concern

Creating a ride returns `202 Accepted`. The order is then submitted by the
durable worker, outside any database transaction, so no row lock is held while
waiting on a remote host.

The idempotency key is derived from the ride's public identifier and never
changes, so a retry of the same ride resolves to the same downstream order.
If the submission times out, the outcome is **uncertain**: the ride records
`booking.state = uncertain` and the worker reconciles by reading the order
back. It never resubmits blindly, and it never assumes the order failed.

### Live traffic is refused unless a real system is connected

A deployment with no downstream order system must not appear to accept real
bookings — the local record would be the only one, and it would silently
diverge from whatever actually dispatched the ride. Live mutations are
therefore only served when `RIDE_PROVIDER=indrive` is configured, and the live
environment fails to start if it is not.

## Capabilities

- Scoped application credentials, tenant/environment isolation, stable JSON
  errors with inDrive's `meta` envelope, request IDs, migrations, and
  Redis-backed rate limiting.
- Cursor-paginated resources and events with signed, filter-bound cursors,
  returned under their resource name with `prev`/`next` cursors.
- Replay-safe mutations: every authenticated mutation takes an
  `idempotency_key` UUID in the body, and a same-key/different-body retry is
  a conflict.
- Conditional updates: resources carry an `etag`, `PATCH` honours `If-Match`,
  and a stale version is `412`.
- Device-reported location with separate observation and receipt times,
  ordered freshness and accuracy validation, and retry-safe writes.
- Signed webhook delivery with exact-body signatures, retry with bounded
  jitter, a 72-hour deadline, dead-lettering, and operator replay.
- Audited retention and deletion of guest capabilities, idempotency records,
  request observations, device location observations, and event snapshots.
- Prometheus-style metrics for request volume, latency and errors, outbox
  depth and age, provider call outcomes, booking reconciliation state, and
  webhook queue depth.

## Local setup

Requires Python 3.11 or later, PostgreSQL 15+, and Redis. Set stable
`CREDENTIAL_PEPPER`, `GUEST_TOKEN_ENCRYPTION_KEY`, `WEBHOOK_SECRET_ENCRYPTION_KEY`,
and `METRICS_TOKEN` values through a secret manager. The encryption keys must
decode to 32 bytes. Local seed products use a clearly labelled test-fixture
fare table.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
$env:DATABASE_URL = "postgresql+psycopg://localhost:5432/ride_ops"
$env:REDIS_URL = "redis://localhost:6379/0"
$env:APP_ENVIRONMENT = "test"
$env:CREDENTIAL_PEPPER = "local-development-pepper-value"
$env:GUEST_TOKEN_ENCRYPTION_KEY = "base64urlsafe-32-byte-key-here-------"
$env:WEBHOOK_SECRET_ENCRYPTION_KEY = "base64urlsafe-32-byte-key-here-------"
$env:METRICS_TOKEN = "local-metrics-token"
python -m flask --app indrive_ops:create_app db-upgrade
python -m flask --app indrive_ops:create_app create-demo
python -m flask --app indrive_ops:create_app run --debug
```

Check which downstream adapters the deployment is using:

```powershell
python -m flask --app indrive_ops:create_app provider-status
```

### The worker

Run the durable worker as a separate process. It claims one unit of work at a
time, executes it outside any lock-holding transaction, and records the
outcome. A worker that dies mid-job releases its lease and the job is retried.

```powershell
python -m flask --app indrive_ops:create_app worker
```

`worker-once` processes one due unit of work. `retention-run` applies the
retention policies once and reports what it removed.

### The device client

The local HTTP development server is for `localhost` only; remote device access
requires HTTPS. Open `/driver-client` in a secure browser context, enter the
API base URL, the assigned ride ID, and the one-time token, then select
**Share current location**. The browser requests one OS/browser reading after
an explicit user action; the credential is cleared before the request is sent.

The API accepts device-reported data. Browser/OS geolocation may combine GPS,
Wi-Fi, or other sources, and the API can neither attest to device integrity
nor to the sensor origin. A reported location is never treated as proof of
identity or proof of pickup.

## Deployment topology

Deploy the repository root as two services sharing PostgreSQL and Redis.
Railpack detects Python and installs the project dependencies, including
Gunicorn.

- **API service:** uses [`railpack.json`](railpack.json), which runs the Flask
  factory under Gunicorn and binds the injected `PORT`. Set the pre-deploy
  command to `python -m flask --app indrive_ops:create_app db-upgrade` and the
  healthcheck path to `/health/ready`.
- **Worker service:** set `RAILPACK_CONFIG_FILE=railpack.worker.json` to use
  [`railpack.worker.json`](railpack.worker.json). It runs the durable worker as
  a separate process. Do not run the worker in the API web process, and do not
  give the worker service a public domain.

Run migrations only from the API service. Railway-provided `postgres://` and
`postgresql://` URLs are normalized to the installed psycopg 3 driver.

### Service variables

Set these in the deployment's secret store. Do not commit secrets.

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` (reference the PostgreSQL service name in your project) |
| `REDIS_URL` | `${{Redis.REDIS_URL}}` (reference the Redis service name in your project) |
| `APP_ENVIRONMENT` | `live` |
| `CREDENTIAL_PEPPER` | Stable, high-entropy secret shared by the API and worker services; at least 32 characters |
| `GUEST_TOKEN_ENCRYPTION_KEY` | Stable URL-safe Base64 encoding of exactly 32 random bytes; shared by the API and worker |
| `WEBHOOK_SECRET_ENCRYPTION_KEY` | Stable URL-safe Base64 encoding of exactly 32 random bytes; shared by the API and worker |
| `METRICS_TOKEN` | High-entropy secret for `/internal/metrics` |
| `RIDE_PROVIDER` | `indrive` in a live deployment |
| `INDRIVE_API_BASE_URL` | `https://` base URL of the approved inDrive ride service |
| `INDRIVE_API_TOKEN` | Partner credential for the approved inDrive ride service |
| `INDRIVE_PARTNER_NAME` | Optional; when set, the credential is exchanged for a session token |
| `INDRIVE_API_TIMEOUT_SECONDS` | Optional; defaults to `5` |
| `DELIVERY_SURFACE_ENABLED` | `false` for the first release |
| `WEBHOOK_ENABLED` | `true` unless the agreed integration uses internal events only |
| `WEBHOOK_MAX_ATTEMPTS` | Optional; defaults to `8` |
| `WEBHOOK_DEADLINE_HOURS` | Optional; defaults to `72` |
| `RETENTION_*_DAYS` | The approved retention windows; see the schema document |

Use the same `DATABASE_URL`, `REDIS_URL`, `APP_ENVIRONMENT`, and stable secrets
on both application services. The live environment **refuses to start** if a
required secret is missing, if the downstream base URL is not HTTPS, if the
provider is not `indrive`, or if a retention window is unset.

### Health and metrics

`GET /health/live` reports process liveness. `GET /health/ready` verifies
PostgreSQL and Redis and returns `503` if either is unavailable; it does not
expose dependency error details.

Set `METRICS_TOKEN` and scrape `GET /internal/metrics` with
`Authorization: Bearer <token>`. Request counts, average latency, and HTTP
errors are rolling-window values over `METRICS_WINDOW_SECONDS` (default 3600
seconds), exported as gauges because they can decrease as observations age
out. Pending queue depth and oldest age are a current PostgreSQL snapshot.
Provider call outcomes, ride booking reconciliation state, and webhook queue
depth are included. Demo/test is a separate environment series.

## Operator commands

| Command | Purpose |
| --- | --- |
| `db-upgrade` | Apply versioned database migrations. |
| `create-demo` | Create a local demo application, products, scopes, and a one-time API key. |
| `driver-device-enroll` | Bind an operator-supplied driver summary and device to an eligible ride and issue a one-time device credential. |
| `worker` / `worker-once` | Run the durable worker, or process one due unit of work. |
| `retention-run` | Apply the retention policies once and report what was removed. |
| `provider-status` | Report the configured downstream adapters. |

The device credential is shown once and expires within 24 hours. Deliver it
only to the authorized device over a secure channel. Never place it in logs,
URLs, source control, or the application bearer-key store.

## Tests

```powershell
python -m pytest
```

## Before live traffic

This repository is not ready to serve real passengers. The following are
outstanding and are tracked in
[`docs/indrive-integration-contract.md`](docs/indrive-integration-contract.md):

1. An approved inDrive contract and named owners for every downstream
   dependency, and an answer to Q0 about the integration path.
2. inDrive-approved service identity, secret storage, key rotation, and
   revocation.
3. Approved retention, deletion, residency, and audit policy.
4. A monitoring, alerting, backup, restore, and rollback procedure that has
   been rehearsed.
5. An OpenAPI 3.x specification for this service, linted with Spectral and
   kept in sync — as inDrive's own guideline requires.
6. A pilot in one approved geography with a reconciliation report against
   inDrive's authoritative records.

## Where this repository stands against the build plan

| Plan step | State | What is missing |
| --- | --- | --- |
| 1. Establish the real product and integration contract | **Proposal written** | An inDrive product owner must answer Q0–Q13 and replace the proposed field-level contract with an approved one. This is the blocker for everything else. |
| 2. Reframe the repository around the agreed use case | **Done, provisionally** | Scoped to inDrive's ride products and the peer-to-peer fare model. The delivery surface is deferred behind a flag. Terminology must be re-checked against the approved contract. |
| 3. Close the production identity and access model | **Partly done** | Fail-closed configuration, separate guest and webhook encryption keys, and an audit trail for downstream calls and retention runs are implemented. inDrive-approved service identity, operator roles, and key rotation procedures are not. |
| 4. Replace local stand-ins with real service adapters | **Seam built, no system connected** | The adapters implement the proposed contract, following inDrive's published conventions. They cannot be pointed at an inDrive system until step 1 completes. |
| 5. Finish the event, webhook, and worker behaviour | **Done** | Webhook endpoints, signed exact-body delivery, retries, dead-lettering, replay, per-resource ordering, worker lease recovery, and atomic event generation are implemented and tested. |
| 6. Complete operational policy and compliance behaviour | **Implemented, unapproved** | Retention policies run and are audited; location handling rules are documented. The windows, residency, and access expectations need the privacy and security owners. |
| 7. Harden the service and deployment | **Partly done** | Production configuration fails closed; health checks, lease recovery, and metrics for provider failures, booking reconciliation state, and webhook queue depth are in place. Backups, restore rehearsal, rollback, alerting, and load testing need the operating team. |
| 8. Pilot, reconcile, and launch | **Not started** | Requires an approved integration, an enabled geography, and inDrive's authoritative records to reconcile against. |
