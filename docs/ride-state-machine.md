# Ride & Delivery Lifecycle

This document defines lifecycle transitions, actors, and persistence guarantees for ride and delivery resources.

**Data sources:** the recommended fare comes from the product's configured fare table; route, ETA, and availability are `unconfigured` while no routing source is connected. Location comes only from an authorized device report; browser/OS geolocation may use GPS, Wi-Fi, or other sources, and the API cannot verify the sensor or source. Driver summaries are operator-entered in the development workflow and simulated once the simulation reports an assignment. Test fixtures are not represented as operational records.

**Ownership:** the simulation owns the dispatch. The ride is a record of what the simulation did. A local operator entry never implies a dispatch.

**The fare is negotiated.** The platform publishes a recommended minimum bidding fare; the requester proposes what to pay; drivers accept, counter, or decline. A counter-offer is a priced response from a distinct driver and is stored as its own record, so the price that was refused is as auditable as the price that was agreed.

See [`api-contract.md`](api-contract.md) for endpoint shapes, [`product-contract.md`](product-contract.md) for the product design, and [`postgresql-schema.md`](postgresql-schema.md) for durable storage.

## 1. Shared transition guarantees

- Rides and deliveries are separate aggregates with separate rows, state machines, transitions and event types. They share only platform infrastructure.
- A transition is accepted only by the server-side lifecycle engine. API clients may request create, cancel, or supported reschedule actions, but cannot set status directly.
- PostgreSQL serializes implemented state changes on the resource row. In one transaction, update resource/version/sequence/timestamps, append history and immutable event, create matching webhook delivery rows, and persist applicable outbox work.
- `sequence` starts at 1 and increments once per committed resource event. Event delivery is at least once. Consumers deduplicate on event ID; ordering is per webhook endpoint and resource, by sequence, not global.
- Every trigger/job carries an expected state/version or generation. Stale jobs are no-ops. Retry after commit cannot duplicate a transition/event/delivery. A transient worker/Redis failure is retried, not represented as a terminal business failure.
- Timestamps are server-generated UTC `TIMESTAMPTZ`. A due time does not become a transition timestamp. Every event contains the resulting resource snapshot, prior/current status where applicable, and sequence.
- The worker claims work in a short transaction, does the work outside every lock-holding transaction, and records the outcome in a further short transaction. An expired lease is reclaimed, so a worker restart neither loses nor duplicates work.
- The worker handles flexible-booking scheduling and expiry, the simulated dispatch, webhook delivery, and retention. Operator enrollment creates an explicit ride assignment; an authorized device can report its location and apply the next valid ride lifecycle transition. Deliveries instead run the simulated courier workflow: the sender's offer goes live, couriers respond, the sender chooses, and the courier's journey advances.

### 1.1 Actors

| Actor | Meaning |
| --- | --- |
| `app` | The authenticated business application. |
| `guest_capability` | The holder of a one-time guest action capability. |
| `scheduler` | The durable worker acting on a due time. |
| `operator` | A local operator command. A development workflow, not a dispatch. |
| `driver_device` | The ride-bound device credential. |
| `simulation` | The simulation moved the ride on. |
| `system` | A classified permanent fault. |

## 2. Ride states

The service-specific booking mode is one of `on_demand`, `scheduled`, `flexible_date`. States are shared where their meaning is the same; `SCHEDULED`, `FLEXIBLE_BOOKING_OPEN`, and `FLEXIBLE_TIME_SELECTED` are explicit booking lifecycle states, not nullable scheduling metadata.

| State | Meaning | Terminal? |
|---|---|---|
| `REQUESTED` | Creation and estimate consumption committed; the fare offer has not yet gone live. | No |
| `FLEXIBLE_BOOKING_OPEN` | Guest has a secure opportunity to choose a time on the booked local service date. | No |
| `FLEXIBLE_TIME_SELECTED` | Guest selected one allowed pickup time; durable scheduling work awaits processing. | No |
| `SCHEDULED` | Fixed pickup timestamp is committed; dispatch window has not opened. | No |
| `DISPATCH_WINDOW_OPEN` | Configured pre-pickup window has opened; dispatch search may begin. | No |
| `SEARCHING` | The offer has been submitted and the owning system has not yet confirmed it is live. | No |
| `OFFERED` | The requester's fare offer is live. Drivers may accept it, counter it, or decline it. | No |
| `COUNTERED` | At least one driver has countered. The requester may accept a counter-offer or make a new offer. | No |
| `DRIVER_ASSIGNED` | A driver has been bound to this ride — by the owning system, or by an operator in the development workflow. | No |
| `DRIVER_ARRIVING` | The driver is on the way. | No |
| `DRIVER_ARRIVED` | The driver has arrived. | No |
| `TRIP_STARTED` | The trip is under way. | No |
| `COMPLETED` | The trip is complete. | Yes |
| `CANCELLED` | Cancelled before trip start. | Yes |
| `EXPIRED` | Flexible booking expired before guest selected a time. | Yes |
| `NO_DRIVERS_AVAILABLE` | The owning system reported that no driver could be assigned. | Yes |
| `FAILED` | A classified permanent fault. | Yes |

### 2.1 Ride transition table

All ride event names are shown in the final column. Initial resource creation emits sequence 1. A transition event carries the immutable transition snapshot and resulting ride view; a guest action token is never included in an event.

| From | To | Actor / trigger | Guard and atomic effects | Time/event |
|---|---|---|---|---|
| (new) | `REQUESTED` | Authenticated app creates on-demand ride | Valid ride quote, unexpired and unconsumed; quote app/environment/product match; requester and passenger are distinct validated records; booking mode is `on_demand`; atomically consume quote and insert ride. | Set `created_at`; emit `ride.requested`, sequence 1; no dispatch job is enqueued. |
| (new) | `FLEXIBLE_BOOKING_OPEN` | Authenticated app creates flexible-date guest ride | Valid quote; `booking_mode=flexible_date`; configured service-area date and local time-zone window is available; guest action is issued for this ride/date only. `pickup_at` is null until selection. | Set `created_at`, `booking_expires_at`; emit `ride.flexible_booking_open`; create one-use action capability. No SMS/email is sent; retrieval is a test control-plane operation. |
| (new) | `SCHEDULED` | Authenticated app creates fixed-time guest ride | Valid quote; `booking_mode=scheduled`; timestamp passes configured date/time checks. A selected time MUST include/resolve to an IANA time zone; reject ambiguous/nonexistent local time unless client supplies an explicit UTC offset. | Set `created_at`, `pickup_at`; emit `ride.scheduled`; no dispatch job is enqueued. |
| `REQUESTED` or eligible `SCHEDULED` | `SEARCHING` | Explicit operator enrollment action, or the owning system reporting a dispatch search | Transition is recorded before assignment. | Set `status_changed_at`; append transition and `ride.searching`. |
| `FLEXIBLE_BOOKING_OPEN` | `FLEXIBLE_TIME_SELECTED` | Guest capability holder selects time | Valid one-time capability in authorization header; not expired/consumed/revoked; service-local date matches booking date; chosen time is inside configured bookable window and satisfies lead/cutoff rules. Lock ride and token, consume token once, persist UTC pickup instant and local zone/offset. | Set `guest_time_selected_at`, `pickup_at`; emit `ride.flexible_time_selected`; queue `schedule_flexible_ride` with expected version and schedule generation. |
| `FLEXIBLE_BOOKING_OPEN` | `EXPIRED` | Scheduled expiry worker | Booking deadline reached and no time selection committed; expected generation/state matches. | Set `expired_at`, `terminal_at`; emit `ride.expired`. |
| `FLEXIBLE_TIME_SELECTED` | `SCHEDULED` | `schedule_flexible_ride` worker | Selection remains valid and job expected version/generation match the ride. | Set `scheduled_at`; emit `ride.scheduled`; queue the dispatch, because the pickup time is now known. |
| `SCHEDULED` | `DISPATCH_WINDOW_OPEN` | Scheduler or the owning system | The configured pre-pickup window has opened. | Record transition and `ride.dispatch_window_open`. |
| `DISPATCH_WINDOW_OPEN` | `SEARCHING` | Explicit operator enrollment action, or the owning system reporting a dispatch search | Scheduled/flexible ride remains eligible. | Record transition; no external dispatch request is made by the local operator. |
| `SCHEDULED` | `SEARCHING` | Explicit operator enrollment action, or the owning system reporting a dispatch search | Scheduled/flexible ride remains eligible. | Record transition and `ride.searching`. |
| `SEARCHING` | `OFFERED` | The owning system confirms the requester's fare offer is live | The offer is now visible to drivers. | Append transition and `ride.offered`. |
| `OFFERED` | `COUNTERED` | A driver counters the offer | The counter-offer is stored as a `ride_offers` row; the requester may accept it or re-offer. | Append transition and `ride.countered`; record the offer. |
| `OFFERED` | `DRIVER_ASSIGNED` | A driver accepts the requester's fare | The agreed fare is recorded. | Append transition and `ride.driver_assigned`; set `agreed_fare_minor`. |
| `COUNTERED` | `DRIVER_ASSIGNED` | The requester accepts a driver's counter-offer | The offer must still be open. The accepted offer is bound to the ride and the other offers are declined. | Append transition and `ride.driver_assigned`; set `agreed_fare_minor`. |
| `COUNTERED` | `OFFERED` | The requester makes a new offer instead | The new offer must not be below the recommended minimum; the previous offers are closed. | Append transition and `ride.offer_changed`; the fare is still open. |
| `SEARCHING` | `DRIVER_ASSIGNED` | The simulation reports an assignment, or the local operator CLI assigns a driver summary and device label | One transaction creates the assignment, and a short-lived ride-bound credential for the operator path. | Append transition and `ride.driver_assigned`. A simulated driver summary is stored with source `simulation`. |
| `DRIVER_ASSIGNED` | `DRIVER_ARRIVING` | Assigned device status update, or the owning system | Same assignment and next transition only. | Server timestamp; append transition/event atomically. |
| `DRIVER_ARRIVING` | `DRIVER_ARRIVED` | Assigned device status update, or the owning system | Same assignment and next transition only. | Server timestamp; append transition/event atomically. |
| `DRIVER_ARRIVED` | `TRIP_STARTED` | Assigned device status update, or the owning system | Same assignment and next transition only. | Server timestamp; append transition/event atomically. |
| `TRIP_STARTED` | `COMPLETED` | Assigned device status update, or the owning system | Same assignment and next transition only. | Set terminal time; append transition/event atomically. |
| `REQUESTED`, `SCHEDULED`, `DISPATCH_WINDOW_OPEN`, or `SEARCHING` | `NO_DRIVERS_AVAILABLE` | The owning system reports no driver could be assigned | Only the owning system or the sandbox worker may produce this outcome. | Set terminal time; emit `ride.no_drivers_available`. |
| Any nonterminal ride state | `CANCELLED` | Authorized app cancellation, or the owning system cancelling the booking | Owned by app/environment, cancellation policy permits at current state/time, before trip start; lock row against worker. Repeated cancellation of `CANCELLED` is an idempotent successful read/replay with no second event. | Set `cancelled_at`, `terminal_at`; revoke unused guest actions; emit `ride.cancelled`. |
| `SCHEDULED` | `SCHEDULED` | Authorized app `POST /rides/{id}/reschedule` | Fixed-time ride only; state remains `SCHEDULED`; new time passes current configured checks. Increment schedule generation. | Update `pickup_at`; emit `ride.rescheduled`; no dispatch job is enqueued. |
| `FLEXIBLE_BOOKING_OPEN` | `FLEXIBLE_BOOKING_OPEN` | Authorized app reschedules the booked date | Before expiry; new date passes service-area rules. Revoke old capability, issue a fresh one-use capability, reset expiry. | Update booked date/window and expiry; emit `ride.flexible_booking_rescheduled`; the notification is queued again. |
| `FLEXIBLE_TIME_SELECTED`, `SCHEDULED`, or `DISPATCH_WINDOW_OPEN` (flexible-date ride only) | `SCHEDULED` | Authorized app reschedules a selected flexible ride | Before the transition to `SEARCHING`; new date/time valid; revoke old guest capability. | Update pickup time and generation; emit `ride.rescheduled`; no dispatch job is enqueued. |
| Any nonterminal state | `FAILED` | A classified permanent fault, reported by the owning system or the system itself | Transient worker faults are retried and do not become business outcomes. | Set terminal time; emit `ride.failed`. |

No transition leaves terminal states. The fare may only be changed while the offer is open: a ride past `DRIVER_ASSIGNED` cannot be re-offered, which matches the rule that the fare is fixed once the ride is under way, and a delivery past `COURIER_ASSIGNED` cannot be re-offered, which matches the rule that the fare is fixed once a courier is chosen. The flexible-ride reschedule cutoff is the committed transition to `SEARCHING`; fixed-time rides are currently reschedulable while `SCHEDULED`. Dispatch-window opening is not timer-driven. A post-`TRIP_STARTED` cancellation returns `409 ride_not_cancellable`; reschedule after search begins is rejected. `EXPIRED` is implemented for flexible booking.

### 2.1.2 The dispatch block

The ride carries a `dispatch` block that states what is known about the dispatch:

| Field | Meaning |
| --- | --- |
| `mode` | Always `simulated`. |
| `state` | `local`, `pending`, `submitting`, `submitted`, `uncertain`, `failed`, or `reconciled`. |
| `order_id` | The simulated order's identifier, once it exists. |
| `error_code` | A safe failure code, never a raw message. |
| `submitted_at` / `last_reconciled_at` | Server timestamps. |

The rules:

1. **Submission is durable and idempotent.** The submission is queued as work, not performed inside the request. The idempotency key is derived from the ride's public identifier and never changes.
2. **A timeout is uncertain, not failed.** An uncertain submission is reconciled by reading the booking back. It is never resubmitted, and it is never assumed to have failed.
3. **The simulation advances the ride.** When the dispatch reaches a state further along the ride's lifecycle, the record advances through the intermediate states and each transition is recorded, so the history shows every state the ride passed through.
4. **A flexible-date ride is dispatched only once its time is known.** The offer goes live when the guest's selected time is committed as `SCHEDULED`, not when the flexible booking is opened.
5. **Dispatch is never inferred locally.** A driver appears on a ride only when the owning system reports the assignment, or when an operator explicitly assigns one in the development workflow. The two are distinguished by the driver summary's `source`.

### 2.1.1 Device-reported ride monitoring

The lifecycle worker does not create drivers, assignments, or coordinates. A local operator must explicitly supply the driver summary and enroll a device to an eligible pending/searching ride; the command atomically records `SEARCHING` as needed, assigns the driver, and issues a short-lived device credential shown once. The credential permits location and ordered lifecycle writes and is bound to the exact ride, assignment, application, and environment. A ride ID alone is never authorization.

`POST /v1/rides/{ride_id}/location` accepts a device-generated `update_id`, numeric latitude/longitude, accuracy in `(0, 500]` metres by default (configurable with `DRIVER_LOCATION_MAX_ACCURACY_METERS`), and RFC 3339 `observed_at` from the device. This is an observation-acceptance ceiling, not a ride or delivery distance requirement: reports up to 500 m accuracy may be useful for approximate driver visibility. Any future pickup/drop-off confirmation must use a separate, stricter rule and cannot rely on location alone. Updates more than 120 seconds old or 30 seconds in the future are rejected; observations must be strictly newer than the latest accepted observation. In one PostgreSQL transaction the API verifies the credential is active, the ride/assignment binding and eligible state, and inserts an append-only update with both `observed_at` (device time) and `received_at` (server time). An identical retry is safe; a reused update ID with different data conflicts. GET returns only the latest report while it is no more than 120 seconds old and the ride is in `DRIVER_ASSIGNED`, `DRIVER_ARRIVING`, `DRIVER_ARRIVED`, or `TRIP_STARTED`. No report, stale report, missing assignment, ineligible state, or terminal ride returns a conflict; no fallback coordinate is generated.

The browser device client at `/driver-client` requests location permission after explicit user action and submits the device's observation. Fixed test coordinates remain fixtures and are not represented as device reports. The source is recorded as `driver_device_reported`; this does not verify the sensor origin. Remote browser use requires HTTPS. Mapping, routing, and geocoding are not configured.

### 2.2 Flexible guest time selection and notification

Guest booking flow:

1. The app creates a `flexible_date` ride with local date and guest contact. The ride is created with `dispatch.state = pending`; the offer goes live only once the time is known.
2. A single-ride, single-action capability is stored encrypted and as a keyed digest for the test control-plane retrieval flow. It expires at the booking deadline and is never included in events or ride IDs.
3. The guest time-selection invitation is queued through the messaging adapter. While no messaging route is connected, the response marks the notification `not_sent` and the capability is retrieved through the app-scoped test control plane. **No message is claimed to have been sent when none was.**
4. `POST /v1/guest-bookings/select-time` accepts the token only in a dedicated authorization header and a local date/time/zone body. The transaction locks ride and token, validates date/window/expiry, consumes the token, resolves the instant, transitions to `FLEXIBLE_TIME_SELECTED`, and persists the booking transition once. A duplicate redemption never creates a second selection.
5. The worker commits the selected time to `SCHEDULED` and puts the offer on the table.
6. The app-scoped test control plane can retrieve the action capability once using the notification ID; this is not an inbox and does not mark a message sent or delivered. Guest cancellation is not a public unauthenticated API action; the app may cancel under its credentials. Time rules come from product configuration.

### 2.3 Ride runtime and timing

There are no timer-driven dispatch or ride-progress steps in the local environment. PostgreSQL worker jobs expire flexible-booking capabilities, commit the selected time to `SCHEDULED`, put the offer on the table, advance the ride, deliver webhooks, and apply retention. A ride otherwise stays where it is. Device status reports timestamp transitions at server receipt time. Product schedule-window validation is configuration-driven.

## 3. Courier delivery state machine

Delivery is a parcel resource, not a passenger ride, but it follows the same peer-to-peer shape: the sender proposes a fare, couriers respond, the sender chooses one, and the courier carries the parcel through its addresses to the recipient. The simulation owns the courier workflow; the sender chooses the courier and may cancel.

The current runtime is simulated. A delivery starts at `REQUESTED`; the simulation puts the sender's offer on the table, `SEARCHING` becoming `OFFERED`; couriers counter or accept, the sender chooses a courier, and the courier's journey advances through the handoffs up to the recipient, ending at `DELIVERED`. A market/product config controls package limits; there is no universal parcel size, weight, prohibited-item list, wait time or disposition rule.

| State | Meaning | Terminal? |
|---|---|---|
| `REQUESTED` | Delivery and quote consumption committed; the fare offer has not yet gone live. | No |
| `SEARCHING` | The sender's offer has been submitted and the simulation has not yet confirmed it is live. | No |
| `OFFERED` | The sender's fare offer is live; couriers may accept it, counter it, or decline it. | No |
| `COUNTERED` | At least one courier has countered; the sender may accept a counter-offer or make a new offer. | No |
| `COURIER_ASSIGNED` | A courier has been chosen and assigned to the parcel. | No |
| `COURIER_ARRIVING_PICKUP` | The courier is on the way to the pickup. | No |
| `COURIER_ARRIVED_PICKUP` | The courier arrived at the pickup. | No |
| `AWAITING_SENDER_HANDOFF` | The courier awaits the sender's handoff of the parcel. | No |
| `PARCEL_PICKED_UP` | The parcel has been picked up. | No |
| `IN_TRANSIT` | The journey is under way. | No |
| `COURIER_ARRIVED_DROPOFF` | The courier arrived at the drop-off. | No |
| `AWAITING_RECIPIENT` | The courier awaits the recipient's handoff or confirmation. | No |
| `DELIVERED` | The parcel reached the recipient. | Yes |
| `CANCELLED` | Cancelled before parcel pickup. | Yes |
| `NO_COURIERS_AVAILABLE` | The simulation reported that no courier could take the offered price. | Yes |
| `DELIVERY_FAILED` | A classified permanent fault in a handoff or the delivery outcome. | Yes |
| `FAILED` | A classified permanent fault. | Yes |

### 3.1 Delivery transition table

The simulated courier workflow moves a delivery through its offer and its journey. The durable jobs are keyed to the delivery's event sequence, so a retried or stale job is a no-op.

| From | To | Actor / trigger | Guard and atomic effects | Time/event |
|---|---|---|---|---|
| (new) | `REQUESTED` | Authenticated app creates delivery | Valid unexpired unused delivery quote; product, app/environment and package measurements match configured rules. Sender and recipient are distinct contact roles. Consume quote and insert delivery atomically. | `delivery.requested`, sequence 1; queue `simulate_delivery_dispatch`. |
| `REQUESTED` | `SEARCHING` | Simulation (`simulate_delivery_dispatch`) | The offer has not yet gone live. | Set transition; emit `delivery.searching`. |
| `SEARCHING` | `OFFERED` | Simulation | The sender's fare offer is live. | Append transition and `delivery.offered`. |
| `SEARCHING` | `NO_COURIERS_AVAILABLE` | Simulation | No courier could take the offered price. | Set terminal time; emit `delivery.no_couriers_available`. |
| `OFFERED` | `COUNTERED` | Simulation | A courier countered; the counter is stored as a `delivery_offers` row. | Append transition and `delivery.countered`; record the offer. |
| `OFFERED` | `COURIER_ASSIGNED` | The sender accepts a courier's response | The accepted offer is bound to the delivery and the other offers are declined; the agreed fare is recorded. | Append transition and `delivery.courier_assigned`; set the agreed fare. |
| `OFFERED` | `NO_COURIERS_AVAILABLE` | Simulation | The offer window closed with no acceptance. | Set terminal time; emit `delivery.no_couriers_available`. |
| `COUNTERED` | `COURIER_ASSIGNED` | The sender accepts a counter-offer | The offer must still be open. The accepted offer is bound and the other offers are declined; the agreed fare is recorded. | Append transition and `delivery.courier_assigned`; set the agreed fare. |
| `COUNTERED` | `OFFERED` | The sender makes a new offer instead | The new offer must not be below the recommended minimum; the previous offers are closed. | Append transition and `delivery.offered`; the fare is still open. |
| `COUNTERED` | `NO_COURIERS_AVAILABLE` | Simulation | The offer window closed with no acceptance. | Set terminal time; emit `delivery.no_couriers_available`. |
| `COURIER_ASSIGNED` | `COURIER_ARRIVING_PICKUP` | Simulation (`simulate_delivery_progress`) | The courier is on the way. | Append transition and `delivery.courier_arriving_pickup`. |
| `COURIER_ARRIVING_PICKUP` | `COURIER_ARRIVED_PICKUP` | Simulation | The courier reached the pickup. | Append transition and `delivery.courier_arrived_pickup`. |
| `COURIER_ARRIVED_PICKUP` | `AWAITING_SENDER_HANDOFF` | Simulation | Awaiting the sender's handoff. | Append transition and `delivery.awaiting_sender_handoff`. |
| `AWAITING_SENDER_HANDOFF` | `PARCEL_PICKED_UP` | Simulation | The parcel was picked up. | Append transition and `delivery.parcel_picked_up`. |
| `AWAITING_SENDER_HANDOFF` | `DELIVERY_FAILED` | Simulation | The handoff did not complete. | Set terminal time; emit `delivery.delivery_failed`. |
| `PARCEL_PICKED_UP` | `IN_TRANSIT` | Simulation | The journey began. | Append transition and `delivery.in_transit`. |
| `IN_TRANSIT` | `COURIER_ARRIVED_DROPOFF` | Simulation | The courier reached the drop-off. | Append transition and `delivery.courier_arrived_dropoff`. |
| `COURIER_ARRIVED_DROPOFF` | `AWAITING_RECIPIENT` | Simulation | Awaiting the recipient's handoff or confirmation. | Append transition and `delivery.awaiting_recipient`. |
| `AWAITING_RECIPIENT` | `DELIVERED` | Simulation | The parcel reached the recipient. | Set terminal time; emit `delivery.delivered`. |
| `AWAITING_RECIPIENT` | `DELIVERY_FAILED` | Simulation | The outcome failed. | Set terminal time; emit `delivery.delivery_failed`. |
| Any nonterminal delivery state | `CANCELLED` | Authorized app cancellation | Cancellation is only allowed before parcel pickup; the current cancellation validator permits it from the pre-pickup states. | Server timestamp; append transition and `delivery.cancelled`. |

No transition leaves terminal states. The fare may only be changed while the offer is open: a delivery past `COURIER_ASSIGNED` cannot be re-offered, which matches the rule that the fare is fixed once a courier is chosen. A rescheduling endpoint is not provided.

### 3.2 Delivery timing

Delivery progress is timer-driven, like ride progress. The durable worker owns it: when the courier workflow is dispatched it queues the next journey step, and each step re-queues the following one until the parcel reaches the recipient, so a delivery in flight always has a due job rather than stalling. Pending deliveries without a courier workflow are represented as unavailable rather than inferred.

## 4. Lifecycle diagrams

### Ride modes

```mermaid
stateDiagram-v2
    [*] --> REQUESTED: create on-demand
    [*] --> SCHEDULED: create fixed-time
    [*] --> FLEXIBLE_BOOKING_OPEN: create flexible-date

    REQUESTED --> SEARCHING: operator enrollment or simulation
    SCHEDULED --> SEARCHING: operator enrollment or simulation
    DISPATCH_WINDOW_OPEN --> SEARCHING: operator enrollment or simulation
    FLEXIBLE_BOOKING_OPEN --> FLEXIBLE_TIME_SELECTED: one-use guest capability
    FLEXIBLE_BOOKING_OPEN --> EXPIRED: booking deadline
    FLEXIBLE_TIME_SELECTED --> SCHEDULED: schedule_flexible_ride job
    SCHEDULED --> SCHEDULED: app reschedule before cutoff
    FLEXIBLE_BOOKING_OPEN --> FLEXIBLE_BOOKING_OPEN: app changes date; rotate token
    FLEXIBLE_TIME_SELECTED --> SCHEDULED: app reschedule before search
    DISPATCH_WINDOW_OPEN --> SCHEDULED: flexible-date app reschedule before search
    SCHEDULED --> DISPATCH_WINDOW_OPEN: dispatch window opens

    SEARCHING --> OFFERED: the offer goes live
    OFFERED --> COUNTERED: a driver counters
    COUNTERED --> OFFERED: the requester re-offers
    OFFERED --> DRIVER_ASSIGNED: a driver accepts the offered fare
    COUNTERED --> DRIVER_ASSIGNED: the requester accepts a counter
    OFFERED --> NO_DRIVERS_AVAILABLE: no driver accepted
    COUNTERED --> NO_DRIVERS_AVAILABLE: no driver accepted
    SEARCHING --> DRIVER_ASSIGNED: simulated assignment or explicit operator assignment
    DRIVER_ASSIGNED --> DRIVER_ARRIVING: device status or simulation
    DRIVER_ARRIVING --> DRIVER_ARRIVED: device status or simulation
    DRIVER_ARRIVED --> TRIP_STARTED: device status or simulation
    TRIP_STARTED --> COMPLETED: device status or provider

    REQUESTED --> CANCELLED: app cancellation or provider
    FLEXIBLE_BOOKING_OPEN --> CANCELLED: app cancellation or provider
    FLEXIBLE_TIME_SELECTED --> CANCELLED: app cancellation or provider
    SCHEDULED --> CANCELLED: app cancellation or provider
    DISPATCH_WINDOW_OPEN --> CANCELLED: app cancellation or provider
    SEARCHING --> CANCELLED: app cancellation or provider
    DRIVER_ASSIGNED --> CANCELLED: app cancellation or provider
    DRIVER_ARRIVING --> CANCELLED: app cancellation or provider
    DRIVER_ARRIVED --> CANCELLED: app cancellation or provider

    REQUESTED --> NO_DRIVERS_AVAILABLE: provider reports no driver
    SCHEDULED --> NO_DRIVERS_AVAILABLE: provider reports no driver
    DISPATCH_WINDOW_OPEN --> NO_DRIVERS_AVAILABLE: provider reports no driver
    SEARCHING --> NO_DRIVERS_AVAILABLE: provider reports no driver

    REQUESTED --> FAILED: permanent fault
    FLEXIBLE_BOOKING_OPEN --> FAILED: permanent fault
    FLEXIBLE_TIME_SELECTED --> FAILED: permanent fault
    SCHEDULED --> FAILED: permanent fault
    DISPATCH_WINDOW_OPEN --> FAILED: permanent fault
    SEARCHING --> FAILED: permanent fault
    DRIVER_ASSIGNED --> FAILED: permanent fault
    DRIVER_ARRIVING --> FAILED: permanent fault
    DRIVER_ARRIVED --> FAILED: permanent fault
    TRIP_STARTED --> FAILED: permanent fault
```

`SCHEDULED` self-transition is a reschedule with a new generation and `ride.rescheduled` event. Flexible date changes while open revoke the old token and issue another. No guest token can change a fixed schedule or read a ride.

### Delivery (persisted runtime subset only)

```mermaid
stateDiagram-v2
    [*] --> REQUESTED: create delivery
    REQUESTED --> SEARCHING: simulation dispatch
    REQUESTED --> CANCELLED: app cancellation
    SEARCHING --> OFFERED: offer goes live
    SEARCHING --> NO_COURIERS_AVAILABLE: no courier accepted
    OFFERED --> COUNTERED: courier counters
    OFFERED --> COURIER_ASSIGNED: sender accepts courier
    OFFERED --> NO_COURIERS_AVAILABLE: no courier accepted
    COUNTERED --> OFFERED: sender re-offers
    COUNTERED --> COURIER_ASSIGNED: sender accepts counter
    COUNTERED --> NO_COURIERS_AVAILABLE: no courier accepted
    COURIER_ASSIGNED --> COURIER_ARRIVING_PICKUP: simulation
    COURIER_ARRIVING_PICKUP --> COURIER_ARRIVED_PICKUP: simulation
    COURIER_ARRIVED_PICKUP --> AWAITING_SENDER_HANDOFF: simulation
    AWAITING_SENDER_HANDOFF --> PARCEL_PICKED_UP: simulation
    AWAITING_SENDER_HANDOFF --> DELIVERY_FAILED: simulation
    PARCEL_PICKED_UP --> IN_TRANSIT: simulation
    IN_TRANSIT --> COURIER_ARRIVED_DROPOFF: simulation
    COURIER_ARRIVED_DROPOFF --> AWAITING_RECIPIENT: simulation
    AWAITING_RECIPIENT --> DELIVERED: simulation
    AWAITING_RECIPIENT --> DELIVERY_FAILED: simulation
```

## 5. Events and delivery semantics

Shared event envelope fields: opaque `id`, `type`, UTC `created_at`, API version, environment, `resource_type`, resource ID, per-resource `sequence`, and immutable `data` snapshot. Ride types use `ride.*`; delivery types use `delivery.*`. Examples include `ride.scheduled`, `ride.flexible_time_selected`, `ride.rescheduled`, `ride.no_drivers_available`, `delivery.parcel_picked_up`, `delivery.awaiting_recipient`, `delivery.delivered`, and `delivery.delivery_failed`. `event.type` is validated against a versioned allowlist. A flexible guest token and raw phone numbers are excluded from event payloads.

The envelope is serialised once at commit time into the exact bytes that are delivered. Event creation and all matching endpoint delivery rows commit with the resource transition. A unique `(resource_type, resource_id, sequence)` prevents duplicate event sequence; a unique transition reference prevents duplicate event per transition. Signed webhook delivery retries are at least once with exponential backoff/jitter and a configured 72-hour total cap. A later matching event for one endpoint/resource waits until earlier matching delivery is successful or dead-lettered. Dead-letter is visible and manually replayable; replay preserves event ID/body and adds an attempt. There is no global ordering across resources.

## 6. Operational policy configuration

- Market availability, service-area coverage, booking windows, local time zones, and lead times are configured per product and service area.
- Flexible booking deadlines, selection hours, cancellation/rescheduling cutoffs, and late-driver behavior require explicit policy.
- Business authorization, identity verification, payment, messaging consent and delivery, and guest consent require dedicated workflows.
- Delivery size/weight limits, contents restrictions, recipient confirmation, failed handoff, returns, liability, and insurance require explicit policy.
- After flexible-time selection, only the authenticated app may reschedule before dispatch; the guest capability is single-use.
- Retention windows for guest capabilities, idempotency records, request observations, device location observations, and event snapshots are configured per deployment and audited on every run. They are proposals until the privacy owner approves them; see [`postgresql-schema.md`](postgresql-schema.md) §6.
