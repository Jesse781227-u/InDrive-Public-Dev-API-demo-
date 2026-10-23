# PostgreSQL Schema & Persistence Design

This document describes the current relational model and a separate reference design for future platform capabilities.

**The first diagram summarizes current ORM persistence. The second diagram and detailed table definitions describe a broader reference design, not deployed tables or implemented workflows.** The final runtime-alignment section is authoritative for current behavior.

## 1. Conventions and invariants

- PostgreSQL 15+; internal UUID primary keys are never exposed. Every public resource ID is opaque, at least 128 random bits, prefixed and treated as case-sensitive.
- Tenant boundary: `(application_id, environment)`, where environment is `test` or `live`. Every app-owned record has this pair and uses composite foreign keys to prevent cross-app/environment references. Every application query also filters both values.
- Rides and deliveries have independent domain tables, lifecycle states, timestamps, transitions and location records. No generic `trip` table or shared nullable domain payload is used.
- Products are classified as `ride` or `delivery`. Ride quotes and delivery quotes have distinct tables, public routes, validation and resource FKs.
- All time instants are `TIMESTAMPTZ` in UTC. Preserve a service-local time-zone name and offset where a guest books by local date/time. Do not infer market time zone from server locale.
- Amounts are integer minor units with ISO currency. Coordinates use bounded `NUMERIC`; package units are explicit integers.
- Use checked `TEXT` states for migration flexibility. Mutations are transactionally validated; constraints are authoritative. APIs/worker roles cannot update or delete append-only transitions/events/attempts.
- `ON DELETE RESTRICT` for domain history. App deactivation is soft. Purging and PII retention require approved retention policy and privileged maintenance.

## 2. Current ORM persistence diagram

This is a simplified view of supported current persistence. It omits credential subtypes and non-domain supporting tables. Driver summaries and assignments are operator-entered, not verified against a real fleet. Location rows store device-reported coordinates; the API does not verify whether they came from GPS or an unmodified device. Deliveries run the simulated courier workflow: the sender's offer goes live, couriers respond, the sender chooses, and the courier's journey advances through the handoffs to the recipient.

```mermaid
erDiagram
    APPLICATIONS ||--o{ APPLICATION_ENVIRONMENTS : grants
    APPLICATION_ENVIRONMENTS ||--o{ API_CREDENTIALS : owns
    APPLICATION_ENVIRONMENTS ||--o{ PRODUCTS : configures
    PRODUCTS ||--o{ RIDE_ESTIMATES : quotes
    PRODUCTS ||--o{ DELIVERY_QUOTES : quotes
    RIDE_ESTIMATES ||--o| RIDES : consumed_by
    DELIVERY_QUOTES ||--o| DELIVERIES : consumed_by
    RIDES ||--o{ RIDE_TRANSITIONS : records
    DELIVERIES ||--o{ DELIVERY_TRANSITIONS : records
    RIDES ||--o| RIDE_DRIVER_ASSIGNMENTS : assigned_by_operator_or_provider
    DRIVERS ||--o{ RIDE_DRIVER_ASSIGNMENTS : driver_summary
    RIDE_DRIVER_ASSIGNMENTS ||--o| DRIVER_DEVICE_CREDENTIALS : authorizes
    RIDE_DRIVER_ASSIGNMENTS ||--o{ RIDE_LOCATION_UPDATES : binds
    RIDES ||--o{ RIDE_LOCATION_UPDATES : records
    RIDES ||--o{ RIDE_DRIVER_STATUS_UPDATES : records
    RIDES ||--o{ EVENTS : emits
    DELIVERIES ||--o{ EVENTS : emits
    EVENTS ||--o{ WEBHOOK_DELIVERIES : fans_out
    WEBHOOK_ENDPOINTS ||--o{ WEBHOOK_DELIVERIES : receives
    WEBHOOK_ENDPOINTS ||--o{ WEBHOOK_SECRET_VERSIONS : signs_with
    WEBHOOK_DELIVERIES ||--o{ WEBHOOK_DELIVERY_ATTEMPTS : attempts
    RIDES ||--o{ GUEST_ACTIONS : authorizes
    APPLICATION_ENVIRONMENTS ||--o{ IDEMPOTENCY_RECORDS : scopes
    APPLICATION_ENVIRONMENTS ||--o{ OUTBOX_JOBS : schedules
```

The ORM retains the courier and assignment tables used by the simulated courier workflow; an assignment is simulated rather than sourced from a real courier.

## 2.1 Reference relationship diagram

The diagram below presents a broader target/reference schema. Its delivery location path is not implemented and is not part of the current ORM. Its webhook workflow **is** implemented and is described in §3.7 and §8.

```mermaid
erDiagram
    APPLICATIONS ||--|{ APPLICATION_ENVIRONMENTS : provisions
    APPLICATION_ENVIRONMENTS ||--o{ API_CREDENTIALS : owns
    APPLICATION_ENVIRONMENTS ||--o{ PRODUCTS : configures
    PRODUCTS ||--o{ RIDE_ESTIMATES : quotes
    PRODUCTS ||--o{ DELIVERY_QUOTES : quotes
    RIDE_ESTIMATES ||--o| RIDES : consumed_by
    DELIVERY_QUOTES ||--o| DELIVERIES : consumed_by
    RIDES ||--|{ RIDE_TRANSITIONS : records
    DELIVERIES ||--|{ DELIVERY_TRANSITIONS : records
    RIDES ||--o| RIDE_DRIVER_ASSIGNMENTS : receives
    DRIVERS ||--o{ RIDE_DRIVER_ASSIGNMENTS : assigned
    DELIVERIES ||--o| DELIVERY_COURIER_ASSIGNMENTS : receives
    COURIER_SUMMARIES ||--o{ DELIVERY_COURIER_ASSIGNMENTS : future_authorized_assignment
    RIDES ||--o{ RIDE_LOCATION_UPDATES : reports
    DELIVERIES ||--o| DELIVERY_LOCATIONS : locates
    RIDES ||--o{ EVENTS : emits
    DELIVERIES ||--o{ EVENTS : emits
    EVENTS ||--o{ WEBHOOK_DELIVERIES : fans_out
    WEBHOOK_ENDPOINTS ||--o{ WEBHOOK_DELIVERIES : receives
    WEBHOOK_DELIVERIES ||--o{ WEBHOOK_DELIVERY_ATTEMPTS : attempts
    RIDES ||--o{ GUEST_ACTIONS : authorizes
    APPLICATION_ENVIRONMENTS ||--o{ IDEMPOTENCY_RECORDS : scopes
    APPLICATION_ENVIRONMENTS ||--o{ OUTBOX_JOBS : schedules
```

This target diagram is not a current schema inventory. `events` uses a checked `(resource_type, ride_id, delivery_id)` pair to preserve separate domain FKs while sharing immutable event/webhook infrastructure. Exactly one resource FK is populated. Ride and delivery state fields are never combined.

## 3. Reference table definitions

The definitions in this section describe the broader design target and must not be assumed to match the current ORM/migrations. Current persistence is summarized in section 8 and the diagram above. Columns below are required unless marked nullable. All `created_at`/`updated_at` fields are `TIMESTAMPTZ NOT NULL DEFAULT now()` unless the transaction supplies a consistent timestamp. Public ID columns have unique constraints. Use composite unique keys called out below as targets for tenant-aware foreign keys.

### 3.1 Control plane and credentials

#### `applications`

`id UUID PK`; `public_id TEXT NOT NULL UNIQUE` (`app_`); `display_name TEXT NOT NULL` (1–120 chars); `support_email TEXT NULL`; `status TEXT NOT NULL CHECK IN ('active','suspended','deleted')`; `created_at`, `updated_at TIMESTAMPTZ NOT NULL`; `deleted_at TIMESTAMPTZ NULL`. Index `(status, created_at)`. Provision through a local admin/control plane, not a self-service public API route in this MVP.

#### `application_environments`

`application_id UUID FK applications ON DELETE RESTRICT`; `environment TEXT CHECK IN ('test','live')`; `enabled BOOLEAN NOT NULL`; `requested_scopes TEXT[] NOT NULL DEFAULT '{}'`; `created_at TIMESTAMPTZ NOT NULL`; PK `(application_id, environment)`. Live environment provisioning is explicit admin action and does not make any live ride/delivery adapter available.

#### `application_scopes`

`application_id UUID`, `environment TEXT`, `scope TEXT`, `granted_at TIMESTAMPTZ NOT NULL`; composite FK to environment; PK `(application_id, environment, scope)`. `scope` must be in the v1 allowlist in [`api-contract.md`](api-contract.md). Credential/OAuth scopes are subsets of this grant.

#### `api_credentials`

`id UUID PK`; `application_id UUID`, `environment TEXT` composite FK; `public_id TEXT NOT NULL`; `kind TEXT CHECK IN ('api_key','oauth_client')`; `name TEXT NOT NULL`; `secret_hash BYTEA NOT NULL` (keyed verifier with server-held pepper); `status TEXT CHECK IN ('active','revoked')`; `expires_at TIMESTAMPTZ NULL`; `rotated_from_id UUID NULL FK api_credentials`; `created_at`, `updated_at TIMESTAMPTZ NOT NULL`; `revoked_at TIMESTAMPTZ NULL`. Unique `(environment, public_id)`, `(id, application_id, environment)`, and nullable `rotated_from_id`; index `(application_id, environment, status)`. Never store plaintext credential.

#### `credential_scopes`

`credential_id UUID`, `application_id UUID`, `environment TEXT`, `scope TEXT`; PK `(credential_id, scope)`; composite FK to credential `(id, application_id, environment)` and app environment. Scope is an allowlisted app grant.

#### `oauth_access_tokens`

`id UUID PK`; `credential_id UUID`; `application_id UUID`; `environment TEXT`; `token_hash BYTEA NOT NULL UNIQUE`; `scopes TEXT[] NOT NULL`; `issued_at TIMESTAMPTZ NOT NULL`; `expires_at TIMESTAMPTZ NOT NULL`; `revoked_at TIMESTAMPTZ NULL`. Composite FK credential/app/environment; check `expires_at > issued_at`; index `(application_id, environment, expires_at)`. Store token verifier only; lifetime and revocation policy are deployment settings.

### 3.2 Product/service-area configuration

#### `service_areas`

`id UUID PK`; `public_id TEXT NOT NULL UNIQUE`; `environment TEXT CHECK IN ('test','live')`; `market_code TEXT NOT NULL` (operator-configured key); `display_name TEXT NOT NULL`; `country_code CHAR(2) NOT NULL`; `timezone_name TEXT NOT NULL` (IANA zone); `geometry JSONB NOT NULL` or configured center/radius; `active BOOLEAN NOT NULL`; `created_at`, `updated_at TIMESTAMPTZ NOT NULL`. Unique `(id, environment)` and `(environment, market_code)`. Define geography interpretation/config explicitly.

#### `service_policies`

One versioned config for one service-area and service type. `id UUID PK`; `service_area_id UUID`; `environment TEXT`; `service_type TEXT CHECK IN ('ride','delivery')`; `version INTEGER NOT NULL CHECK > 0`; `policy JSONB NOT NULL`; `active BOOLEAN NOT NULL`; `effective_at TIMESTAMPTZ NOT NULL`; nullable `retired_at`; `created_at TIMESTAMPTZ NOT NULL`. Composite FK `(service_area_id, environment)`; unique `(service_area_id, service_type, version)`, `(id, service_area_id, environment, service_type, version)`, partial unique active policy `(service_area_id, service_type) WHERE active`. Validate JSON against a versioned typed schema. Ride policy includes schedule horizon, flexible local-date/time window, dispatch lead, booking expiry, cancel/reschedule cutoffs, search deadlines, and supported booking modes. Delivery policy includes configurable package limits/units, unsupported categories, courier search, and handoff timers.

#### `products`

`id UUID PK`; `public_id TEXT NOT NULL`; `environment TEXT`; `service_area_id UUID`; `service_type TEXT CHECK IN ('ride','delivery')`; `display_name TEXT NOT NULL`; `description TEXT NULL`; `capabilities JSONB NOT NULL DEFAULT '{}'`; `service_policy_id UUID NOT NULL`; `policy_version INTEGER NOT NULL`; `currency CHAR(3) NOT NULL`; `availability TEXT CHECK IN ('available','unavailable')`; `active BOOLEAN NOT NULL`; `created_at`, `updated_at TIMESTAMPTZ NOT NULL`. Composite FKs to service area and same-environment policy `(service_policy_id, service_area_id, environment, service_type, policy_version)`; unique `(environment, public_id)` and `(id, environment, service_type, service_area_id)`; index `(environment, service_type, active, public_id)`. `capabilities` is typed by service: ride seat/luggage/vehicle features or delivery parcel-unit constraints. Do not offer a universal delivery limit.

### 3.3 Separate estimate resources

#### `ride_estimates`

`id UUID PK`; `public_id TEXT NOT NULL UNIQUE` (`est_`); `application_id UUID`; `environment TEXT`; `product_id UUID`; `service_area_id UUID`; `status TEXT CHECK IN ('available','consumed','expired')`; `booking_mode TEXT CHECK IN ('on_demand','scheduled','flexible_date')`; nullable `pickup_at TIMESTAMPTZ`; nullable `booked_local_date DATE`; nullable `timezone_name TEXT`; pickup/dropoff latitude/longitude `NUMERIC(9,6) NOT NULL`; pickup/dropoff address `TEXT NULL`; `stops JSONB NOT NULL DEFAULT '[]'` (bounded by product config); `distance_meters INTEGER NULL`; `duration_seconds INTEGER NULL`; `fare_minimum`, `fare_maximum BIGINT NOT NULL CHECK >= 0`; `currency CHAR(3) NOT NULL`; `pricing_source TEXT NOT NULL`; `routing_source TEXT NOT NULL`; `policy_version INTEGER NOT NULL`; `created_at TIMESTAMPTZ NOT NULL`; `expires_at TIMESTAMPTZ NOT NULL`; `consumed_at TIMESTAMPTZ NULL`; `metadata JSONB NOT NULL DEFAULT '{}'`. Mode/time consistency checks: on-demand has no schedule fields; scheduled has `pickup_at` and zone; flexible-date has local date/zone and no `pickup_at`. Composite FKs to app/environment and ride product/service area/policy version. Unique `(id, application_id, environment)`. Index `(application_id, environment, created_at DESC, id DESC)` and partial `(expires_at) WHERE status='available'`. Check fare range and status/consumed_at consistency; expiry authority is `expires_at <= transaction timestamp`.

#### `delivery_quotes`

Separate from ride estimate. Fields: `id UUID PK`; `public_id TEXT NOT NULL UNIQUE` (`dqt_`); `application_id UUID`; `environment TEXT`; `product_id UUID`; `service_area_id UUID`; `status TEXT CHECK IN ('available','consumed','expired')`; pickup/dropoff latitude/longitude `NUMERIC(9,6) NOT NULL`; addresses nullable; package dimensions `length_mm`, `width_mm`, `height_mm INTEGER NOT NULL CHECK > 0`; `weight_grams INTEGER NOT NULL CHECK > 0`; `parcel_category TEXT NULL` (only when configured); `package_description TEXT NULL`; `distance_meters INTEGER NULL`; `duration_seconds INTEGER NULL`; `fare_minimum`, `fare_maximum BIGINT NOT NULL CHECK >= 0`; `currency CHAR(3) NOT NULL`; `pricing_source TEXT NOT NULL`; `routing_source TEXT NOT NULL`; `policy_version INTEGER NOT NULL`; `created_at`, `expires_at TIMESTAMPTZ NOT NULL`; `consumed_at TIMESTAMPTZ NULL`. Composite FKs to app/environment and delivery product/service area/policy version. Unique `(id, application_id, environment)`. Indexes match ride estimates. Check `fare_minimum <= fare_maximum` and consumed timestamp/status consistency; expiration is authoritative at quote consumption. Package measurements are checked against the bound product policy at quote and creation; do not persist or enforce any market's example limits globally.

### 3.4 Passenger rides (separate requester and passenger)

#### `rides`

`id UUID PK`; `public_id TEXT NOT NULL UNIQUE` (`ride_`); `application_id UUID`; `environment TEXT`; `estimate_id UUID NOT NULL UNIQUE`; `product_id UUID`; `service_area_id UUID`; `booking_mode TEXT CHECK IN ('on_demand','scheduled','flexible_date')`; `status TEXT NOT NULL CHECK IN ('REQUESTED','FLEXIBLE_BOOKING_OPEN','FLEXIBLE_TIME_SELECTED','SCHEDULED','DISPATCH_WINDOW_OPEN','SEARCHING','DRIVER_ASSIGNED','DRIVER_ARRIVING','DRIVER_ARRIVED','TRIP_STARTED','COMPLETED','CANCELLED','EXPIRED','NO_DRIVERS_AVAILABLE','FAILED')`; `version BIGINT NOT NULL DEFAULT 1 CHECK > 0`; `event_sequence BIGINT NOT NULL DEFAULT 1 CHECK > 0`; `schedule_generation INTEGER NOT NULL DEFAULT 1`; `requester_name TEXT NOT NULL`; `requester_email TEXT NULL`; `requester_reference TEXT NULL`; `passenger_name TEXT NOT NULL`; `passenger_phone_ciphertext BYTEA NOT NULL`; `passenger_locale TEXT NULL`; pickup/dropoff latitude/longitude `NUMERIC(9,6) NOT NULL`; pickup/dropoff address `TEXT NULL`; `stops JSONB NOT NULL DEFAULT '[]'`; `driver_note TEXT NULL`; `expense_note TEXT NULL`; `metadata JSONB NOT NULL DEFAULT '{}'`; `pickup_at TIMESTAMPTZ NULL`; `booked_local_date DATE NULL`; `timezone_name TEXT NULL`; `selected_local_time TIME NULL`; `selected_utc_offset_seconds INTEGER NULL`; `booking_expires_at TIMESTAMPTZ NULL`; fare minimum/maximum `BIGINT NOT NULL`; `currency CHAR(3) NOT NULL`; `policy_version INTEGER NOT NULL`; safe `failure_code`, `cancellation_reason_code TEXT NULL`; `created_at`, `updated_at`, `status_changed_at TIMESTAMPTZ NOT NULL`; nullable milestone timestamps for every state entry (`search_started_at`, `flexible_booking_opened_at`, `guest_time_selected_at`, `scheduled_at`, `dispatch_window_opened_at`, `driver_assigned_at`, `driver_arriving_at`, `driver_arrived_at`, `trip_started_at`, `completed_at`, `cancelled_at`, `expired_at`, `no_drivers_available_at`, `failed_at`, `terminal_at`). Composite tenant/product/quote FKs, including `(estimate_id, application_id, environment)` to `ride_estimates`. Unique `(id, application_id, environment)` and `(estimate_id, application_id, environment)`.

Checks: mode/status consistency; flexible open has no `pickup_at` and has booked local date, zone and expiry; fixed scheduled has `pickup_at`; on-demand has no booking selection; valid coordinate/fare ranges; terminal statuses iff terminal timestamp is set. Indexed by `(application_id, environment, created_at DESC, id DESC)`, `(application_id, environment, status, created_at DESC, id DESC)`, and partial `(environment, status, pickup_at) WHERE terminal_at IS NULL`. Passenger/requester contact is encrypted/minimized and never placed in event payload unless necessary; events contain a redacted ride snapshot.

#### `drivers`, `ride_driver_assignments`, `driver_device_credentials`, `ride_location_updates`

`drivers`: `id UUID PK`; `application_id UUID`; `environment TEXT`; `display_name TEXT NOT NULL`; `vehicle_summary JSONB NOT NULL DEFAULT '{}'`; `is_test_fixture BOOLEAN NOT NULL DEFAULT FALSE`. Composite FK to the granted app/environment and unique `(id, application_id, environment)`. This is an assignment-bound summary table, not a directory; values are supplied by the local operator and are not generated by the worker. Legacy generated summaries are migrated with `is_test_fixture=TRUE` and excluded from API responses.

`ride_driver_assignments`: `id UUID PK`; `ride_id UUID NOT NULL`; `driver_id UUID NOT NULL`; `application_id UUID`; `environment TEXT`; `assigned_at TIMESTAMPTZ NOT NULL`. Composite FKs to the ride and driver; unique `(ride_id)` (write-once), `(id, application_id, environment)`, and `(id, ride_id, application_id, environment)` for tenant- and ride-safe credential/update FKs. Assignment, `SEARCHING -> DRIVER_ASSIGNED`, transition history, and event commit in one transaction. The local operator command is currently the only assignment path.

`driver_device_credentials`: `id UUID PK`; `public_id TEXT NOT NULL UNIQUE`; `assignment_id UUID NOT NULL UNIQUE`; `application_id UUID`; `environment TEXT`; `device_name TEXT NOT NULL`; `secret_hash BYTEA NOT NULL`; `expires_at TIMESTAMPTZ NOT NULL`; nullable `revoked_at`; `created_at TIMESTAMPTZ NOT NULL`. Composite FK to the exact assignment and unique `(id, application_id, environment)` plus `(id, assignment_id, application_id, environment)`. The raw one-time token is never stored; its keyed digest uses the configured credential pepper. The credential is bound to one assigned ride/environment, authorizes device-reported location and ordered status updates, and expires within 24 hours.

`ride_location_updates`: `id UUID PK`; client `update_id UUID NOT NULL`; `ride_id`, `assignment_id`, `device_credential_id` UUID NOT NULL; `application_id UUID`; `environment TEXT`; `latitude`, `longitude NUMERIC(9,6) NOT NULL CHECK` valid coordinate bounds; `accuracy_meters NUMERIC(7,2) NOT NULL CHECK 0 < accuracy <= 500` by default, configurable with `DRIVER_LOCATION_MAX_ACCURACY_METERS`; `source TEXT NOT NULL CHECK = 'driver_device_reported'`; `observed_at TIMESTAMPTZ NOT NULL` (device observation); `received_at TIMESTAMPTZ NOT NULL` (server receipt). This is an observation-acceptance ceiling, not a ride or delivery distance requirement. Readings up to 500 m accuracy may be useful for approximate driver visibility, but do not establish a precise position. Any future pickup/drop-off confirmation must use a separate, stricter rule and cannot rely on location alone. Composite FKs bind the ride and exact ride-assignment-device credential tuple, tenant, and environment; unique `(device_credential_id, update_id)` makes an identical request retry safe. Index `(ride_id, application_id, environment, observed_at)` supports latest-report lookup. Accepted updates are append-only; the latest sufficiently fresh row is the current view, not a generated coordinate. A locked ride row serializes timestamp ordering and state checks with each insert. No current location is available when no accepted report exists or its observation is older than 120 seconds. `driver_device_reported` records the request path only: the server trusts the submitted coordinates and cannot verify GPS, sensor, or device integrity.

The former driver-summary and ride-location tables are removed by the forward migration. Legacy driver summaries are retained only as explicitly flagged test fixtures, and generated coordinate snapshots are discarded. No schema trigger or worker generates coordinates. PostgreSQL stores device credential digests, assignments, accepted device reports, and lifecycle data; Redis stores rate-limit counters.

### 3.5 Parcel deliveries (distinct from rides)

#### `deliveries`

`id UUID PK`; `public_id TEXT NOT NULL UNIQUE` (`del_`); `application_id UUID`; `environment TEXT`; `quote_id UUID NOT NULL UNIQUE`; `product_id UUID`; `service_area_id UUID`; `status TEXT NOT NULL CHECK IN ('REQUESTED','SEARCHING','COURIER_ASSIGNED','COURIER_ARRIVING_PICKUP','COURIER_ARRIVED_PICKUP','AWAITING_SENDER_HANDOFF','PARCEL_PICKED_UP','IN_TRANSIT','COURIER_ARRIVED_DROPOFF','AWAITING_RECIPIENT','DELIVERED','CANCELLED','NO_COURIERS_AVAILABLE','DELIVERY_FAILED','FAILED')`; `version`, `event_sequence BIGINT NOT NULL DEFAULT 1 CHECK > 0`; `requester_name TEXT NOT NULL`; `requester_email`, `requester_reference TEXT NULL`; `sender_name TEXT NOT NULL`; `sender_phone_ciphertext BYTEA NOT NULL`; `sender_note TEXT NULL`; `recipient_name TEXT NOT NULL`; `recipient_phone_ciphertext BYTEA NOT NULL`; `recipient_note TEXT NULL`; pickup/dropoff latitude/longitude `NUMERIC(9,6) NOT NULL`, addresses `TEXT NULL`; parcel dimensions `length_mm`, `width_mm`, `height_mm INTEGER NOT NULL CHECK > 0`; `weight_grams INTEGER NOT NULL CHECK > 0`; `parcel_category TEXT NULL`; `package_description TEXT NULL`; fare min/max `BIGINT NOT NULL`; `currency CHAR(3) NOT NULL`; `policy_version INTEGER NOT NULL`; safe `failure_code`, `cancellation_reason_code TEXT NULL`; `created_at`, `updated_at`, `status_changed_at TIMESTAMPTZ NOT NULL`; nullable timestamps `search_started_at`, `courier_assigned_at`, `courier_arriving_pickup_at`, `courier_arrived_pickup_at`, `awaiting_sender_handoff_at`, `parcel_picked_up_at`, `in_transit_at`, `courier_arrived_dropoff_at`, `awaiting_recipient_at`, `delivered_at`, `cancelled_at`, `no_couriers_available_at`, `delivery_failed_at`, `failed_at`, `terminal_at`. Composite tenant, delivery product, service area and quote FKs including `(quote_id, application_id, environment)` to delivery quotes; unique `(id, application_id, environment)`, `(quote_id, application_id, environment)`.

There is no `scenario` column in current runtime or this target: delivery scenario fixtures are rejected by the API and removed from quote persistence.

Checks: configured package limits validated against immutable `policy_version`; valid route/fare; terminal statuses iff `terminal_at`; no passenger fields. Indexes `(application_id, environment, created_at DESC, id DESC)`, `(application_id, environment, status, created_at DESC, id DESC)`, and partial `(environment, status, created_at) WHERE terminal_at IS NULL`.

#### Courier assignment and delivery location

The simulated courier workflow assigns a courier to a delivery when the sender chooses one, and the courier's journey is tracked through the delivery's own status transitions; no external courier source or delivery location ingestion is configured. A future courier assignment requires an explicitly authorized operator or provider integration, and a future `delivery_locations` table would require device binding, provenance, observation/receipt times, validation, and freshness rules.

### 3.6 Histories, guest capability and notifications

#### `ride_transitions` and `delivery_transitions`

Separate append-only transition tables with matching columns but distinct resource FKs. `ride_transitions` has `ride_id UUID NOT NULL`; `delivery_transitions` has `delivery_id UUID NOT NULL`. Each has `id UUID PK`; `application_id UUID`; `environment TEXT`; `sequence BIGINT NOT NULL CHECK > 0`; `from_status TEXT NULL` (null only for initial state); `to_status TEXT NOT NULL`; `actor_type TEXT CHECK IN ('app','guest_capability','sandbox_worker','system')`; `actor_reference TEXT NULL` (safe request/job ID); `trigger TEXT NOT NULL`; `transition_key TEXT NOT NULL`; `reason_code TEXT NULL`; `occurred_at TIMESTAMPTZ NOT NULL`; `snapshot JSONB NOT NULL` (minimal/redacted). Composite tenant-aware FK to its domain resource. Unique `(ride_id, sequence)`, `(ride_id, transition_key)`, `(id, ride_id, application_id, environment)` in ride history and corresponding `(delivery_id, ...)` uniques in delivery history. State-preserving reschedule mutations also append a history operation with equal from/to status and a unique transition key. Index `(application_id, environment, occurred_at DESC, id DESC)`. App/worker roles `INSERT` and `SELECT`, no update/delete. Initial row sequence 1. State graph validation occurs in service transaction.

#### `guest_actions`

Single-purpose flexible-booking capabilities: `id UUID PK`; `public_id TEXT NOT NULL UNIQUE` (opaque notification/action ID, not a booking ID); `ride_id UUID NOT NULL`; tenant/environment; `token_digest BYTEA NOT NULL`; `status TEXT CHECK IN ('active','consumed','revoked','expired')`; `action TEXT NOT NULL CHECK = 'select_flexible_time'`; `issued_at`, `expires_at TIMESTAMPTZ NOT NULL`; nullable `consumed_at`, `revoked_at`; `created_by_generation INTEGER NOT NULL`. Composite ride FK; unique `(token_digest)` and `(id, ride_id, application_id, environment)`; index `(ride_id, status, expires_at)`. Store only a keyed digest. Never log raw token.

#### `guest_notifications`

Test notification record (reference only): `id UUID PK`; `public_id TEXT NOT NULL UNIQUE`; `ride_id UUID NOT NULL`; `guest_action_id UUID NULL`; tenant/environment; `channel TEXT NOT NULL CHECK = 'sms'`; `recipient_phone_ciphertext BYTEA NOT NULL`; `template_key TEXT NOT NULL`; `payload_ciphertext BYTEA NULL` for message body/action URL encrypted with application key; `status TEXT CHECK IN ('queued','simulated','failed','expired')`; `created_at`, `simulated_at TIMESTAMPTZ NULL`; `retrieved_at TIMESTAMPTZ NULL`; `retrieval_count SMALLINT NOT NULL DEFAULT 0 CHECK IN (0,1)`; safe error code. Composite FKs. No provider delivery IDs or external calls. The test control plane supports one audited retrieval using an atomic `retrieval_count=0` compare-and-swap; developer access is separate from guest token access.

### 3.7 Webhooks, event feed, and durable work

The definitions in this section now match the implemented ORM and the migration `b8f2c4d6a1e3`. Two differences from the text below are worth calling out: `events` stores its exact wire bytes in `body_bytes` (the signed payload) alongside `api_version`, and the `webhook_deliveries` row carries `resource_id` and `sequence` so that per-endpoint, per-resource ordering can be enforced without a join.

### 3.8 The peer-to-peer fare model and driver offers

Migration `c4e7b9a2d5f1` replaces the fixed price range with the negotiated
fare, and adds the table that makes a counter-offer a first-class record.

**Fare columns.** `ride_estimates` and `delivery_quotes` carry a single
`recommended_fare_minor` — the recommended minimum bidding fare for the route.
`rides` and `deliveries` carry three:

| Column | Meaning |
| --- | --- |
| `recommended_fare_minor` | The platform's recommended minimum for the route. Never below zero. |
| `offered_fare_minor` | What the requester proposed. Checked `>= recommended_fare_minor`. |
| `agreed_fare_minor` | What was agreed, once a driver accepted the offer or the requester accepted a counter-offer. Nullable until then. |

`fare_source` and `fare_source_version` name where the recommendation came
from. The `fare_minimum`/`fare_maximum` columns are gone: a peer-to-peer fare
has a floor, not a range.

#### `ride_offers`

One row per driver response to a requester's offer.

`id UUID PK`; `public_id TEXT NOT NULL UNIQUE` (`offr_`); `ride_id UUID NOT NULL`;
tenant/environment; `external_offer_id TEXT NOT NULL` (the platform's offer
identifier); `driver_label TEXT NOT NULL`; `driver_rating NUMERIC(3,2) NULL`;
`vehicle_summary JSONB NOT NULL DEFAULT '{}'`; `offered_fare_minor BIGINT NOT NULL
CHECK > 0`; `currency CHAR(3) NOT NULL`; `arrival_estimate_seconds INTEGER NULL`;
`distance_meters INTEGER NULL`; `status TEXT CHECK IN ('pending','accepted',
'declined','expired')`; `source TEXT NOT NULL`; created/updated timestamps.
Composite tenant-aware FK to the ride; unique `(ride_id, external_offer_id)` so
a platform re-report of the same offer updates rather than duplicates; index
`(ride_id, status, created_at)`.

The accepted offer is the one whose `agreed_fare_minor` the ride carries.
Declined and expired offers are kept, because the price that was refused is
part of the record of the transaction.

### 3.9 Webhooks, event feed, and durable work

#### `webhook_endpoints` and `webhook_secrets`

Endpoint: `id UUID PK`; `public_id TEXT NOT NULL UNIQUE` (`whk_`); tenant/environment; `url TEXT NOT NULL`; `description TEXT NULL`; `event_types TEXT[] NOT NULL`; `enabled BOOLEAN NOT NULL`; `current_secret_version_id UUID NULL`; created/updated/disabled timestamps. Composite tenant FK; unique `(id, application_id, environment)`; app list index. Validate HTTPS, DNS/IP public routability and revalidate at delivery; block redirects/private addresses.

Secret versions: `id UUID PK`; endpoint and tenant/environment; `version INTEGER NOT NULL CHECK > 0`; `secret_ciphertext BYTEA NOT NULL` (authenticated encryption under deployment-managed key); `encryption_key_id TEXT NOT NULL`; created/accept-until/revoked timestamps. Unique `(endpoint_id, version)` and tenant FK. Raw secret shown once; overlap duration is configured policy.

#### `events`

Shared immutable envelope with service-specific resource FK: `id UUID PK`; `public_id TEXT NOT NULL UNIQUE` (`evt_`); tenant/environment; `resource_type TEXT CHECK IN ('ride','delivery')`; `ride_id UUID NULL`; `delivery_id UUID NULL`; `ride_transition_id UUID NULL`; `delivery_transition_id UUID NULL`; `sequence BIGINT NOT NULL`; `type TEXT NOT NULL` checked against namespaced ride/delivery event allowlist; `api_version TEXT NOT NULL`; `payload JSONB NOT NULL`; `body_bytes BYTEA NOT NULL` (exact canonical UTF-8 JSON bytes, serialized once); `created_at TIMESTAMPTZ NOT NULL`. Check exactly one resource FK and matching transition FK are non-null and agree with `resource_type`; composite tenant-aware FKs to corresponding resource/transition; unique `(ride_id, sequence)` and `(delivery_id, sequence)` (partial indexes), unique `(ride_transition_id)` and `(delivery_transition_id)` (partial indexes), `(id, application_id, environment)`. Indexes `(application_id, environment, created_at DESC, id DESC)` and `(application_id, environment, type, created_at DESC, id DESC)`. `sequence` must equal the referenced transition sequence. Role is insert/select only. Use stored bytes unchanged for every webhook signature.

#### `webhook_deliveries`

One endpoint/event pair, inserted in the event transaction for enabled endpoints subscribed at commit time. Fields: `id UUID PK`; `public_id TEXT NOT NULL UNIQUE` (`whd_`); `endpoint_id UUID NOT NULL`; `event_id UUID NOT NULL`; tenant/environment; `status TEXT CHECK IN ('pending','in_progress','succeeded','dead_lettered','paused')`; `attempt_count INTEGER NOT NULL DEFAULT 0`; `next_attempt_at`, `first_attempt_at`, `last_attempt_at`, `succeeded_at`, `dead_lettered_at`, `deadline_at TIMESTAMPTZ NULL/NOT NULL as status requires`; nullable `lease_token UUID`, `lease_expires_at TIMESTAMPTZ`, `last_http_status SMALLINT`, `last_error_code TEXT`, `response_excerpt TEXT` (bounded/redacted); created/updated timestamps. Composite FKs; unique `(endpoint_id,event_id)`, `(id,application_id,environment)`; due index `(status,next_attempt_at)` and inspection index `(endpoint_id,created_at DESC,id DESC)`. Endpoint update/disable semantics for already queued deliveries are explicit contract configuration; no event is silently dropped.

#### `webhook_delivery_attempts`

Append-only: `id UUID PK`; `delivery_id UUID`; tenant/environment; `attempt_number INTEGER NOT NULL CHECK > 0`; `started_at TIMESTAMPTZ NOT NULL`; `completed_at TIMESTAMPTZ NULL`; `outcome TEXT CHECK IN ('in_progress','succeeded','http_error','timeout','connection_error','invalid_response')`; `http_status SMALLINT NULL`; `duration_ms INTEGER NULL CHECK >= 0`; bounded/redacted `response_excerpt TEXT NULL`; sanitized `error_code TEXT NULL`; `secret_version INTEGER NOT NULL`. Composite delivery FK; unique `(delivery_id,attempt_number)`; index `(delivery_id,attempt_number DESC)`. Never store headers or full response bodies. Success is 2xx within configured timeout; 3xx is failure, redirects not followed.

#### `outbox_jobs` (durable transactional outbox and scheduled work)

`id UUID PK`; tenant/environment; `job_type TEXT` allowlist (ride transition, delivery transition, guest notification simulation, webhook delivery/retry); exactly one typed nullable FK among `ride_id`, `delivery_id`, `guest_notification_id`, `webhook_delivery_id` as allowed by job type; `dedupe_key TEXT NOT NULL`; `payload JSONB NOT NULL` (IDs, expected state/version/generation only); `status TEXT CHECK IN ('pending','leased','completed','dead_lettered','cancelled')`; `available_at TIMESTAMPTZ NOT NULL`; `attempt_count INTEGER NOT NULL DEFAULT 0`; nullable lease token/expiry and safe last-error code; created/updated/completed times. Tenant-aware FKs; unique `(application_id, environment, job_type, dedupe_key)`; partial indexes `(available_at,id) WHERE status='pending'` and lease expiry where leased. Claim using short `FOR UPDATE SKIP LOCKED` transactions; do not hold locks during network I/O. `available_at` is the authoritative due time in PostgreSQL. Redis only provides wake-up/scheduling hints.

### 3.8 Idempotency

#### `idempotency_records`

`id UUID PK`; tenant/environment; `http_method TEXT NOT NULL`; `normalized_route TEXT NOT NULL` (includes resource ID, no query); `idempotency_key TEXT NOT NULL` (1–255 printable ASCII); `request_hash BYTEA NOT NULL` (SHA-256 canonical JSON); `state TEXT CHECK IN ('processing','completed')`; nullable `response_status SMALLINT`, `response_body JSONB`, `resource_type TEXT`, `resource_id UUID`; `created_at`, `completed_at`, `expires_at TIMESTAMPTZ`. Unique `(application_id, environment, http_method, normalized_route, idempotency_key)`; index expiry. Store original response for 24 hours from completion; minimize or encrypt PII in replay body. Same key/hash replays; same key/different hash returns conflict. Validation before operation claim may be retried; once execution starts save result including application conflicts.

## 4. Transaction boundaries

### Quote and resource creation

Ride quote and delivery quote operations use separate route, table, product type and validators. Each inserts its quote and idempotency response in one transaction. Enforce service-area policy version, route, schedule (rides), parcel bounds (deliveries), fare range and expiry.

Ride creation transaction: (1) claim idempotency record; (2) lock `ride_estimates`; check app/environment, product, expiry, availability, booking mode and policy; (3) insert ride plus requester/passenger separation and explicit booking state; (4) mark quote consumed; (5) insert initial ride transition/event; (6) insert matching webhook delivery rows and outbox jobs; (7) if flexible, create guest action digest and encrypted simulated notification; (8) save exact response and commit. Any failure rolls back all. Unique `rides.estimate_id` prevents a second ride from consuming the quote.

Delivery creation follows the same transaction shape using only `delivery_quotes`/`deliveries`, validating sender, recipient and product-specific package limits. It creates a `delivery.requested` event and delivery jobs; it cannot create a ride or driver assignment.

### Guest redemption

Hash the presented capability, lock `guest_actions` and its ride, verify active/unexpired action, date/time rules and ride status/generation; consume token and transition once, append history/event, create scheduled work/notifications, commit. A lost client response can safely retry with its action idempotency key; a second use cannot select another time. Rate-limit by app and token digest, return non-enumerating errors, and never log token values.

### Scheduled dispatch and reschedule

Fixed-time ride creation writes durable `open_dispatch_window` work for `pickup_at - configured lead`. Flexible guest selection instead writes `schedule_flexible_ride`; that worker atomically transitions `FLEXIBLE_TIME_SELECTED` to `SCHEDULED`, emits `ride.scheduled`, and enqueues `open_dispatch_window` for `pickup_at - configured lead`. App reschedule increments the schedule generation and writes fresh window work; old jobs compare expected version/generation and no-op. The flexible ride may be rescheduled while its dispatch window is open, but not after the committed transition to `SEARCHING`; fixed-time rides may be rescheduled only while still `SCHEDULED`. PostgreSQL job rows are source of truth. At dispatch-window opening/search, lock ride, verify current status and generation, transition and append event/outbox atomically. Redis sorted sets may wake workers; recovery polls PostgreSQL and reclaims expired leases. If a worker runs late, it checks status and configured pickup deadline rather than performing stale dispatch.

### Concurrent state transitions

Lock the domain row (ride or delivery) or compare-and-swap `(id, version, status, schedule_generation)`. Validate that exact domain's state graph. Update current projection/version/sequence/timestamps; insert corresponding transition, immutable event, matching endpoint delivery rows, and all follow-on scheduled outbox jobs in one transaction. Unique sequence, transition key, and event transition FK prevent duplicate commits. Stale jobs acknowledge as no-ops. Transient DB/Redis/worker failures retry, not `FAILED`.

### Idempotency

PostgreSQL unique key is authoritative; do not depend on Redis locks. Claim, domain mutation, event/outbox and serialized original response commit together wherever possible. Concurrent duplicates serialize on unique constraint/row lock; exact same payload replays response, changed payload conflicts. Idempotent replays still pass current auth/scope/ownership checks and rate limiting.

### Webhook attempts

Resource transaction inserts delivery intents; endpoint/event uniqueness makes retries safe. Worker claims a due delivery by lease, commits the claim, makes a bounded outbound request, then records an immutable attempt and updates delivery retry/success/dead-letter status in another DB transaction. Sign exact `events.body_bytes` with HMAC-SHA256 over `timestamp + "." + body`; compare consumer signatures in constant time. Retry backoff/jitter and 72-hour cap are configurable policy. Event rows, delivery rows, attempts and retry due times remain durable in PostgreSQL; jobs in Redis are disposable wakeups.

## 5. Redis and durability

Redis MAY hold atomic rate-limit counters, short-lived credential caches with revocation invalidation, worker wakeups/leases, due-job sorted-set hints, and expendable cache entries. It MUST NOT be the only record for quotes, consumption, rides, deliveries, transitions, assignments, location API state, guest token digests/consumption, notifications, event payloads, webhook configuration/secrets/deliveries/attempts, scheduled due work, outbox rows, idempotency claims or results. PostgreSQL is the recovery path after Redis loss. Sandbox/live namespaces are separate in both systems; namespace is not a substitute for tenant/environment authorization and database FKs.

## 6. Retention, deletion and privacy

Soft-delete/suspend apps; do not cascade-delete ride/delivery history or events. Apply documented retention jobs using a privileged role, with an auditable retention basis. Keep immutable non-PII event IDs/types/sequences only as needed by policy; redact/minimize snapshots and encrypt passenger/sender/recipient contact data. Plaintext guest tokens never persist; an encrypted one-time notification payload may contain the action URL briefly, and its token digest is purged after expiry/revocation policy. Webhook signing ciphertext and delivery excerpts follow explicit key/retention policy. Exact retention durations, erasure obligations, backups, KMS and PII access policy remain deployment decisions; immutability never authorizes indefinite PII retention.

### 6.1 Implemented retention policies

Retention is applied by the durable worker through a privileged job, never by a request handler. Every run writes a row to `retention_audit_records` naming the run, the policy, the window, the action taken, and the number of rows affected, so a deletion can always be explained.

| Policy | Action | Default window | What it removes |
| --- | --- | --- | --- |
| `guest_actions` | purge | 7 days | Expired guest action capabilities, including their encrypted tokens and keyed digests. |
| `idempotency_records` | purge | 30 days | Expired idempotency records, which hold the stored copy of the original response. |
| `request_observations` | purge | 30 days | Request observation rows: optional application ID, environment, source class, route, method, status, latency, and time. No request content or personal identifiers are stored. |
| `ride_location_updates` | purge | 90 days | Device-reported location observations. This is the most sensitive operational data held. |
| `event_snapshots` | redact | 365 days | The `data` snapshot and stored wire bytes of old events. The envelope — identifier, type, sequence, time — is kept for audit. |

Deletion never cascades into ride, delivery, transition, or webhook history. The windows are **proposals** until the privacy owner approves them; a live deployment must set every window explicitly, and the service refuses to start if one is unset.

### 6.2 Location data

- A reported location is never treated as proof of identity or proof of pickup.
- Device observation time and server receipt time are stored separately. The API trusts the submitted coordinates and cannot attest to the sensor origin or to device integrity.
- The accuracy ceiling is an *observation-acceptance* limit, not a distance requirement. Any future pickup or drop-off confirmation must use a separate, stricter rule and cannot rely on location alone.
- Location observations are purged on the configured window and are never written to request logs or metrics.

### 6.3 Still unresolved

Backup retention, replica and archive handling, regional data residency, key custody for the encryption keys, and the operator access policy for passenger data are deployment decisions that have not been made. They are listed in [`product-contract.md`](product-contract.md).

## 7. Open assumptions

- The provider seam exists with one implementation, the local simulation. There is no outside system to integrate with, and the seam is not a promised integration.
- Demo products carry a fixed `test_fixture` recommended fare. Runtime quotes carry the fare and route source and version; a request without a valid fare table fails with `pricing_unconfigured`.
- The worker handles flexible-booking scheduling and expiry, the simulated dispatch, delivery negotiation and progression, webhook delivery, and retention. Delivery requests are dispatched by the local simulation and progress through the simulated courier workflow.
- Device-reported location requires an enrolled device, OS/browser permission, HTTPS except localhost, an explicit device action, and an authorized ride assignment. Browser/OS geolocation may use GPS, Wi-Fi, or other sources; the server trusts the submitted values and does not verify device or sensor integrity. Device observation and server receipt times are persisted separately.
- Request metrics retain a timestamped observation (environment, source class, route endpoint, method, status and latency) without request content or personal identifiers.
- Live application provisioning and formal operator identity/authorization remain unresolved implementation work; sandbox app-key creation and rotation/revocation are available through the developer API.

## 8. Runtime migration and ORM boundary

The target design above is broader than deployed ORM tables; it must not be read as implemented functionality. Current Alembic/ORM persistence includes applications, environment grants, scopes/credentials, products, separate quotes and rides/deliveries, transition histories, guest actions, operator-created and simulated ride driver summaries/assignments, short-lived device credentials, append-only device-reported location observations, immutable events with their exact wire bytes, idempotency records, outbox jobs, request observations, idempotent device status updates, webhook endpoints and secret versions, webhook deliveries and attempts, dispatch call outcomes, and the retention audit trail. Tenant/environment composite constraints and quote/resource uniqueness are used where modeled.

Migration `b4f20d6a9c11` adds nullable route/ETA columns and `pricing_source`/`routing_source` to quote and resource rows; persists driver-summary source and device-report provenance; removes delivery quote scenario and guest-notification simulation storage; removes test-only database constraints on device credentials/reports; creates `ride_driver_status_updates` and `request_observations`. Migration `c6e81a7b4d20` renames location provenance from `driver_device_gps` to `driver_device_reported`; this is descriptive metadata, not verification of GPS or device integrity.

Migration `b8f2c4d6a1e3` adds the fare provenance columns on quotes and resources, the `api_version` and `body_bytes` columns on `events`, the guest notification status columns, the webhook endpoint/secret/delivery/attempt tables, the dispatch call outcome table, and the retention audit table. It also **removes the leftover `deliveries.scenario` column**: the earlier migration `b4f20d6a9c11` dropped that column from `delivery_quotes` but not from `deliveries`, leaving deployed databases with a column the runtime contract says does not exist.

Migration `d5a8c1e3f7b9` renames the `booking_*` columns on `rides` to `dispatch_*` and the `provider_call_outcomes` table to `dispatch_call_outcomes`, so that nothing in the schema implies an outside system owns the ride.

Migration `a1c2e3f4b5d6` adds nullable application attribution to request observations so usage summaries can be scoped to the authenticated app without changing existing public observations.

`products.capabilities.fare_table` is operator configuration with an integer minor-unit `recommended_minor` and a source of `local_fare_table` or `test_fixture`. Demo products use `test_fixture` fares. `products` reports `availability: available` and `availability_source: local_simulation`, because that is what is true.

`ride_driver_status_updates` stores retry UUID, ride, assignment, credential, target state and server occurrence timestamp; uniqueness on `(device_credential_id, update_id)` makes status retries safe. `request_observations` stores nullable application ID, environment, coarse source (`application`, `driver_device`, `public`, `unknown`), Flask route endpoint, method, status, latency in milliseconds and occurrence timestamp. The application ID is recorded only for authenticated app/device calls and powers the app-scoped `/v1/usage` endpoint; older and public observations remain unattributed. Metrics derive from these PostgreSQL rows, current pending outbox rows, accepted device-reported location observations, ride transitions, provider call outcomes, ride booking reconciliation state, and webhook delivery status. Counts and averages filtered to the configured rolling window are gauges, not monotonic counters; request errors count HTTP status `400+`. Driver assignment transition counts describe persisted assignments, not dispatch outcomes. Redis remains limited to rate-limit counters and signup throttling.

`dispatch_call_outcomes` records one row per simulated dispatch - adapter, operation, resource, environment, idempotency key, attempt, status, safe error code, and the order identifier when one is known. It is the evidence used to trace a ride's dispatch and to measure dispatch failures.

The wider target design's courier lifecycle assignment/location is not currently implemented. PostgreSQL remains authoritative for all implemented application state and history.
