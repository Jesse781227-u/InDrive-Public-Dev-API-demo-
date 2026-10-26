"""The simulated delivery lifecycle.

A delivery follows the same peer-to-peer shape as a ride: the sender proposes
a price, couriers respond with their own prices, the sender chooses one, and
the courier carries the parcel through its addresses to the recipient.

Everything here is simulated. The product says so in the API, in the console,
and in the event stream.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from rideops.db import (
    Delivery,
    DeliveryCourier,
    DeliveryCourierAssignment,
    DeliveryOffer,
    DeliveryTransition,
    utcnow,
)
from rideops.delivery_states import (
    DeliveryActor,
    DeliveryStatus,
    validate_delivery_transition,
)
from rideops.providers.simulation import (
    generate_courier_responses,
    simulated_order_id,
)
from rideops.repository import emit_event, new_public_id, schedule_job

logger = logging.getLogger(__name__)

DISPATCH_PENDING = "pending"
DISPATCH_RESPONDED = "responded"
DISPATCH_ASSIGNED = "assigned"
DISPATCH_UNCONFIRMED = "unconfirmed"
DISPATCH_FAILED = "failed"
DISPATCH_COMPLETED = "completed"
DISPATCH_CANCELLED = "cancelled"

#: The states a delivery passes through once a courier is carrying it, and how
#: long each step takes.
_COURIER_STEPS: tuple[tuple[DeliveryStatus, int], ...] = (
    (DeliveryStatus.COURIER_ASSIGNED, 8),
    (DeliveryStatus.COURIER_ARRIVING_PICKUP, 16),
    (DeliveryStatus.COURIER_ARRIVED_PICKUP, 24),
    (DeliveryStatus.AWAITING_SENDER_HANDOFF, 32),
    (DeliveryStatus.PARCEL_PICKED_UP, 42),
    (DeliveryStatus.IN_TRANSIT, 54),
    (DeliveryStatus.COURIER_ARRIVED_DROPOFF, 64),
    (DeliveryStatus.AWAITING_RECIPIENT, 76),
    (DeliveryStatus.DELIVERED, 90),
)


@dataclass(frozen=True)
class DeliveryDispatchOutcome:
    state: str
    error_code: str | None = None
    order_id: str | None = None


def _principal(delivery: Delivery):
    from rideops.auth import Principal

    return Principal(
        delivery.application_id, "", None, delivery.environment, frozenset()
    )


def _load(session: Session, delivery_public_id: str, application_id: Any, environment: str):
    return session.scalar(
        select(Delivery)
        .where(
            Delivery.public_id == delivery_public_id,
            Delivery.application_id == application_id,
            Delivery.environment == environment,
        )
        .with_for_update()
    )


def _transition(
    session: Session,
    delivery: Delivery,
    target: DeliveryStatus,
    actor: DeliveryActor,
    *,
    event_type: str | None = None,
    permanent_failure: bool = False,
) -> None:
    """Move a delivery one state on, recording the transition and the event."""
    current = DeliveryStatus(delivery.status)
    validate_delivery_transition(
        current, target, actor, permanent_failure=permanent_failure
    )
    now = utcnow()
    delivery.status = target.value
    delivery.version += 1
    delivery.event_sequence += 1
    delivery.status_changed_at = now
    delivery.updated_at = now
    if target in {
        DeliveryStatus.DELIVERED,
        DeliveryStatus.CANCELLED,
        DeliveryStatus.NO_COURIERS_AVAILABLE,
        DeliveryStatus.DELIVERY_FAILED,
        DeliveryStatus.FAILED,
    }:
        delivery.terminal_at = now
    session.add(
        DeliveryTransition(
            delivery_id=delivery.id,
            sequence=delivery.event_sequence,
            from_status=current.value,
            to_status=target.value,
            actor=actor.value,
            occurred_at=now,
        )
    )
    emit_event(
        session,
        principal=_principal(delivery),
        resource_type="delivery",
        resource_id=delivery.public_id,
        sequence=delivery.event_sequence,
        event_type=event_type or f"delivery.{target.value.lower()}",
        data=_event_snapshot(delivery),
    )


def _event_snapshot(delivery: Delivery) -> dict[str, Any]:
    return {
        "id": delivery.public_id,
        "service_type": "delivery",
        "status": delivery.status,
        "fare": {
            "recommended": delivery.recommended_fare_minor,
            "offered": delivery.offered_fare_minor,
            "agreed": delivery.agreed_fare_minor,
            "currency": delivery.currency,
        },
        "stops": len(delivery.stops or []),
        "environment": delivery.environment,
    }


def dispatch_delivery(
    session: Session,
    *,
    delivery_public_id: str,
    application_id: Any,
    environment: str,
) -> DeliveryDispatchOutcome:
    """Put the sender's offer live and collect the couriers' responses."""
    delivery = _load(session, delivery_public_id, application_id, environment)
    if delivery is None:
        return DeliveryDispatchOutcome(state="missing")
    if delivery.dispatch_state not in {DISPATCH_PENDING, DISPATCH_UNCONFIRMED, DISPATCH_FAILED}:
        return DeliveryDispatchOutcome(
            state=delivery.dispatch_state, order_id=delivery.dispatch_order_id
        )

    responses = generate_courier_responses(
        seed=delivery.public_id,
        offered_fare_minor=delivery.offered_fare_minor,
        currency=delivery.currency,
        recommended_fare_minor=delivery.recommended_fare_minor,
    )
    for response in responses:
        session.add(
            DeliveryOffer(
                public_id=new_public_id("dof"),
                delivery_id=delivery.id,
                application_id=delivery.application_id,
                environment=delivery.environment,
                external_offer_id=response.external_offer_id,
                courier_label=response.driver_label[:80],
                courier_rating=response.driver_rating,
                vehicle_summary={
                    "description": response.vehicle_description,
                    "vehicle_class": response.vehicle_class,
                },
                offered_fare_minor=response.offered_fare_minor,
                currency=response.currency,
                arrival_estimate_seconds=response.arrival_estimate_seconds,
                status="pending",
                source="simulated",
            )
        )

    delivery.dispatch_state = DISPATCH_RESPONDED
    delivery.dispatch_order_id = simulated_order_id(delivery.public_id)
    delivery.dispatch_started_at = utcnow()
    delivery.dispatch_error_code = None

    if DeliveryStatus(delivery.status) is DeliveryStatus.REQUESTED:
        _transition(
            session, delivery, DeliveryStatus.SEARCHING, DeliveryActor.SIMULATION
        )
    _transition(session, delivery, DeliveryStatus.OFFERED, DeliveryActor.SIMULATION)
    if responses:
        _transition(session, delivery, DeliveryStatus.COUNTERED, DeliveryActor.SIMULATION)
    return DeliveryDispatchOutcome(
        state=delivery.dispatch_state, order_id=delivery.dispatch_order_id
    )


def accept_courier(
    session: Session,
    delivery: Delivery,
    offer: DeliveryOffer,
) -> None:
    """The sender accepts a courier's response."""
    now = utcnow()
    offer.status = "accepted"
    offer.updated_at = now
    for other in session.scalars(
        select(DeliveryOffer).where(
            DeliveryOffer.delivery_id == delivery.id,
            DeliveryOffer.id != offer.id,
            DeliveryOffer.status == "pending",
        )
    ).all():
        other.status = "declined"
        other.updated_at = now
    delivery.agreed_fare_minor = offer.offered_fare_minor
    delivery.dispatch_state = DISPATCH_ASSIGNED

    courier = DeliveryCourier(
        application_id=delivery.application_id,
        environment=delivery.environment,
        display_name=offer.courier_label[:80],
        rating=offer.courier_rating,
        vehicle_summary=offer.vehicle_summary or {},
        source="simulation",
    )
    session.add(courier)
    session.flush()
    session.add(
        DeliveryCourierAssignment(
            delivery_id=delivery.id,
            courier_id=courier.id,
            application_id=delivery.application_id,
            environment=delivery.environment,
            assigned_at=now,
        )
    )
    _transition(
        session, delivery, DeliveryStatus.COURIER_ASSIGNED, DeliveryActor.APP
    )


def close_negotiation(
    session: Session,
    *,
    delivery_public_id: str,
    application_id: Any,
    environment: str,
) -> DeliveryDispatchOutcome:
    """The offer window closes and a courier takes the offered price."""
    delivery = _load(session, delivery_public_id, application_id, environment)
    if delivery is None:
        return DeliveryDispatchOutcome(state="missing")
    if DeliveryStatus(delivery.status) not in {
        DeliveryStatus.OFFERED,
        DeliveryStatus.COUNTERED,
    }:
        return DeliveryDispatchOutcome(
            state=delivery.dispatch_state, order_id=delivery.dispatch_order_id
        )
    now = utcnow()
    for offer in session.scalars(
        select(DeliveryOffer).where(
            DeliveryOffer.delivery_id == delivery.id,
            DeliveryOffer.status == "pending",
        )
    ).all():
        offer.status = "declined"
        offer.updated_at = now
    delivery.agreed_fare_minor = delivery.offered_fare_minor
    delivery.dispatch_state = DISPATCH_ASSIGNED
    courier = DeliveryCourier(
        application_id=delivery.application_id,
        environment=delivery.environment,
        display_name="Simulated courier",
        rating=4.8,
        vehicle_summary={"description": "Simulated van", "vehicle_class": "van"},
        source="simulation",
    )
    session.add(courier)
    session.flush()
    session.add(
        DeliveryCourierAssignment(
            delivery_id=delivery.id,
            courier_id=courier.id,
            application_id=delivery.application_id,
            environment=delivery.environment,
            assigned_at=now,
        )
    )
    _transition(
        session, delivery, DeliveryStatus.COURIER_ASSIGNED, DeliveryActor.SIMULATION
    )
    return DeliveryDispatchOutcome(
        state=delivery.dispatch_state, order_id=delivery.dispatch_order_id
    )


def advance_delivery(
    session: Session,
    *,
    delivery_public_id: str,
    application_id: Any,
    environment: str,
) -> str:
    """Move a delivery one step further along its journey."""
    delivery = _load(session, delivery_public_id, application_id, environment)
    if delivery is None:
        return "missing"
    current = DeliveryStatus(delivery.status)
    for target, _seconds in _COURIER_STEPS:
        if current is target:
            break
    else:
        return "idle"
    index = [step for step, _ in _COURIER_STEPS].index(target)
    if index + 1 >= len(_COURIER_STEPS):
        return "idle"
    following = _COURIER_STEPS[index + 1][0]
    _transition(session, delivery, following, DeliveryActor.SIMULATION)
    if following is DeliveryStatus.DELIVERED:
        delivery.dispatch_state = DISPATCH_COMPLETED
    return following.value.lower()


def schedule_next_step(
    session: Session,
    delivery: Delivery,
    *,
    delay_seconds: int,
    generation: int,
) -> None:
    """Queue the next simulated step of the delivery's journey."""
    schedule_job(
        session,
        principal=_principal(delivery),
        job_type="simulate_delivery_progress",
        payload={"delivery_id": delivery.public_id, "generation": generation},
        dedupe_key=f"delivery:{delivery.public_id}:progress:{generation}",
        run_at=utcnow() + timedelta(seconds=delay_seconds),
    )
