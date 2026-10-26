from enum import StrEnum


class DeliveryStatus(StrEnum):
    REQUESTED = "REQUESTED"
    SEARCHING = "SEARCHING"
    OFFERED = "OFFERED"
    COUNTERED = "COUNTERED"
    COURIER_ASSIGNED = "COURIER_ASSIGNED"
    COURIER_ARRIVING_PICKUP = "COURIER_ARRIVING_PICKUP"
    COURIER_ARRIVED_PICKUP = "COURIER_ARRIVED_PICKUP"
    AWAITING_SENDER_HANDOFF = "AWAITING_SENDER_HANDOFF"
    PARCEL_PICKED_UP = "PARCEL_PICKED_UP"
    IN_TRANSIT = "IN_TRANSIT"
    COURIER_ARRIVED_DROPOFF = "COURIER_ARRIVED_DROPOFF"
    AWAITING_RECIPIENT = "AWAITING_RECIPIENT"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"
    NO_COURIERS_AVAILABLE = "NO_COURIERS_AVAILABLE"
    DELIVERY_FAILED = "DELIVERY_FAILED"
    FAILED = "FAILED"


class DeliveryActor(StrEnum):
    APP = "app"
    LOCAL_WORKER = "local_worker"
    SIMULATION = "simulation"
    SYSTEM = "system"


TERMINAL_DELIVERY_STATUSES = frozenset(
    {
        DeliveryStatus.DELIVERED,
        DeliveryStatus.CANCELLED,
        DeliveryStatus.NO_COURIERS_AVAILABLE,
        DeliveryStatus.DELIVERY_FAILED,
        DeliveryStatus.FAILED,
    }
)

_APP_CANCELLABLE = frozenset(
    {
        DeliveryStatus.REQUESTED,
        DeliveryStatus.SEARCHING,
        DeliveryStatus.OFFERED,
        DeliveryStatus.COUNTERED,
        DeliveryStatus.COURIER_ASSIGNED,
        DeliveryStatus.COURIER_ARRIVING_PICKUP,
        DeliveryStatus.COURIER_ARRIVED_PICKUP,
        DeliveryStatus.AWAITING_SENDER_HANDOFF,
    }
)

#: The states a delivery passes through while a courier is carrying it.
_COURIER_PROGRESS = (
    DeliveryStatus.COURIER_ASSIGNED,
    DeliveryStatus.COURIER_ARRIVING_PICKUP,
    DeliveryStatus.COURIER_ARRIVED_PICKUP,
    DeliveryStatus.AWAITING_SENDER_HANDOFF,
    DeliveryStatus.PARCEL_PICKED_UP,
    DeliveryStatus.IN_TRANSIT,
    DeliveryStatus.COURIER_ARRIVED_DROPOFF,
    DeliveryStatus.AWAITING_RECIPIENT,
    DeliveryStatus.DELIVERED,
)

_TRANSITIONS = {
    (DeliveryStatus.REQUESTED, DeliveryStatus.SEARCHING),
    (DeliveryStatus.SEARCHING, DeliveryStatus.OFFERED),
    (DeliveryStatus.SEARCHING, DeliveryStatus.NO_COURIERS_AVAILABLE),
    (DeliveryStatus.OFFERED, DeliveryStatus.COUNTERED),
    (DeliveryStatus.OFFERED, DeliveryStatus.COURIER_ASSIGNED),
    (DeliveryStatus.OFFERED, DeliveryStatus.NO_COURIERS_AVAILABLE),
    (DeliveryStatus.COUNTERED, DeliveryStatus.COURIER_ASSIGNED),
    (DeliveryStatus.COUNTERED, DeliveryStatus.OFFERED),
    (DeliveryStatus.COUNTERED, DeliveryStatus.NO_COURIERS_AVAILABLE),
    (DeliveryStatus.COURIER_ASSIGNED, DeliveryStatus.COURIER_ARRIVING_PICKUP),
    (DeliveryStatus.COURIER_ARRIVING_PICKUP, DeliveryStatus.COURIER_ARRIVED_PICKUP),
    (DeliveryStatus.COURIER_ARRIVED_PICKUP, DeliveryStatus.AWAITING_SENDER_HANDOFF),
    (DeliveryStatus.AWAITING_SENDER_HANDOFF, DeliveryStatus.PARCEL_PICKED_UP),
    (DeliveryStatus.AWAITING_SENDER_HANDOFF, DeliveryStatus.DELIVERY_FAILED),
    (DeliveryStatus.PARCEL_PICKED_UP, DeliveryStatus.IN_TRANSIT),
    (DeliveryStatus.IN_TRANSIT, DeliveryStatus.COURIER_ARRIVED_DROPOFF),
    (DeliveryStatus.COURIER_ARRIVED_DROPOFF, DeliveryStatus.AWAITING_RECIPIENT),
    (DeliveryStatus.AWAITING_RECIPIENT, DeliveryStatus.DELIVERED),
    (DeliveryStatus.AWAITING_RECIPIENT, DeliveryStatus.DELIVERY_FAILED),
}

#: Who may move a delivery. The simulation drives the courier's progress; the
#: requester chooses the courier and may cancel.
_WORKER_ACTORS = frozenset({DeliveryActor.LOCAL_WORKER, DeliveryActor.SIMULATION})


class InvalidDeliveryTransition(ValueError):
    pass


def initial_delivery_status() -> DeliveryStatus:
    return DeliveryStatus.REQUESTED


def validate_delivery_transition(
    current: DeliveryStatus,
    target: DeliveryStatus,
    actor: DeliveryActor,
    *,
    permanent_failure: bool = False,
) -> None:
    if current in TERMINAL_DELIVERY_STATUSES:
        raise InvalidDeliveryTransition("Terminal deliveries cannot transition.")

    if target == DeliveryStatus.CANCELLED:
        if actor != DeliveryActor.APP or current not in _APP_CANCELLABLE:
            raise InvalidDeliveryTransition(
                "Delivery cancellation is only allowed before parcel pickup."
            )
        return

    if target == DeliveryStatus.FAILED:
        if actor not in (DeliveryActor.SYSTEM, DeliveryActor.SIMULATION) or not permanent_failure:
            raise InvalidDeliveryTransition(
                "Only a classified permanent system fault may fail a delivery."
            )
        return

    # The requester chooses the courier, and may make a new offer instead of
    # accepting a counter-offer.
    if target in (DeliveryStatus.COURIER_ASSIGNED, DeliveryStatus.OFFERED):
        if actor not in (DeliveryActor.APP, DeliveryActor.SIMULATION):
            raise InvalidDeliveryTransition("Only the requester may choose a courier.")
        if (current, target) not in _TRANSITIONS:
            raise InvalidDeliveryTransition("Delivery transition is not allowed.")
        return

    if actor not in _WORKER_ACTORS or (current, target) not in _TRANSITIONS:
        raise InvalidDeliveryTransition("Delivery transition is not allowed.")
