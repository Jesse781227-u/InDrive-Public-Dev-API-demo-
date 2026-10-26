"""The events a webhook can subscribe to, and what each one means.

This is the single list. The API validates a subscription against it, and the
developer portal renders it, so the catalogue a developer reads is the one the
API enforces. A state change emits ``<resource>.<state in lower case>``; the
test suite checks that every state of both state machines is listed here.
"""

from __future__ import annotations

EVENT_CATALOGUE: tuple[tuple[str, str], ...] = (
    # Booking
    ("ride.requested", "A ride was created and is waiting to go to drivers."),
    ("ride.scheduled", "A ride was booked for a fixed pickup time."),
    ("ride.rescheduled", "A scheduled ride's pickup time changed."),
    ("ride.flexible_booking_open", "A flexible-date ride is waiting for the guest to choose a time."),
    ("ride.flexible_time_selected", "The guest chose a pickup time."),
    ("ride.flexible_booking_rescheduled", "The guest changed the time they chose."),
    ("ride.dispatch_window_open", "A booked ride is close enough to its pickup time to go to drivers."),
    ("ride.booking_submitted", "The ride was handed to the dispatch."),
    ("ride.booking_reconciled", "An uncertain hand-off to the dispatch was resolved."),
    # The negotiation
    ("ride.searching", "The offer is being shown to nearby drivers."),
    ("ride.offered", "The requester's offer is live and drivers can respond."),
    ("ride.countered", "At least one driver made a counter-offer at a different price."),
    ("ride.offer_changed", "The requester raised or changed their offer."),
    ("ride.driver_assigned", "A driver was agreed, at the price in fare.agreed."),
    # The trip
    ("ride.driver_arriving", "The driver is on the way to the pickup."),
    ("ride.driver_arrived", "The driver is at the pickup."),
    ("ride.trip_started", "The passenger is on board."),
    ("ride.completed", "The ride finished."),
    # Endings
    ("ride.cancelled", "The ride was cancelled."),
    ("ride.expired", "Nobody took the offer before it expired."),
    ("ride.no_drivers_available", "No driver responded."),
    ("ride.failed", "The ride could not be completed."),
    # Deliveries
    ("delivery.requested", "A delivery was created."),
    ("delivery.searching", "The offer is being shown to nearby couriers."),
    ("delivery.offered", "The sender's offer is live and couriers can respond."),
    ("delivery.countered", "At least one courier made a counter-offer at a different price."),
    ("delivery.offer_changed", "The sender raised or changed their offer."),
    ("delivery.courier_assigned", "A courier was agreed, at the price in fare.agreed."),
    ("delivery.courier_arriving_pickup", "The courier is on the way to the pickup."),
    ("delivery.courier_arrived_pickup", "The courier is at the pickup."),
    ("delivery.awaiting_sender_handoff", "The courier is waiting for the sender to hand over the parcel."),
    ("delivery.parcel_picked_up", "The courier has the parcel."),
    ("delivery.in_transit", "The parcel is on its way to the next address."),
    ("delivery.courier_arrived_dropoff", "The courier is at a drop-off address."),
    ("delivery.awaiting_recipient", "The courier is waiting for the recipient."),
    ("delivery.delivered", "The parcel reached its last address."),
    ("delivery.cancelled", "The delivery was cancelled."),
    ("delivery.no_couriers_available", "No courier responded."),
    ("delivery.delivery_failed", "The parcel could not be handed over."),
    ("delivery.failed", "The delivery could not be completed."),
)

EVENT_TYPES: frozenset[str] = frozenset(name for name, _ in EVENT_CATALOGUE)
