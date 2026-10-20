"""The single place where a ride's status changes.

Every transition - operator, device, scheduler, or downstream provider - goes
through :func:`transition_ride`, so the resource row, the version and
sequence counters, the append-only history, and the immutable event are
always updated together.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from rideops.auth import Principal
from rideops.db import Ride, RideTransition
from rideops.repository import emit_event
from rideops.ride_states import (
    RIDE_PROGRESS_CHAIN,
    InvalidRideTransition,
    RideActor,
    RideMode,
    RideStatus,
    validate_ride_transition,
)

TERMINAL_STATUSES = frozenset(
    {
        RideStatus.COMPLETED,
        RideStatus.CANCELLED,
        RideStatus.EXPIRED,
        RideStatus.NO_DRIVERS_AVAILABLE,
        RideStatus.FAILED,
    }
)


def now() -> datetime:
    return datetime.now(timezone.utc)


def timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def ride_event_snapshot(ride: Ride) -> dict:
    """The redacted ride snapshot carried by every ride event."""
    return {
        "id": ride.public_id,
        "service_type": "ride",
        "booking_mode": ride.booking_mode,
        "status": ride.status,
        "pickup_at": timestamp(ride.pickup_at),
        "booked_local_date": ride.booked_local_date.isoformat() if ride.booked_local_date else None,
        "timezone": ride.timezone_name,
        "environment": ride.environment,
    }


def ride_principal(ride: Ride) -> Principal:
    return Principal(ride.application_id, "", None, ride.environment, frozenset())


def transition_ride(
    session: Session,
    ride: Ride,
    target: RideStatus,
    event_type: str,
    actor: RideActor = RideActor.LOCAL_WORKER,
    *,
    permanent_failure: bool = False,
) -> None:
    """Apply one validated transition and its event atomically."""
    current = RideStatus(ride.status)
    validate_ride_transition(
        RideMode(ride.booking_mode),
        current,
        target,
        actor,
        permanent_failure=permanent_failure,
    )
    moment = now()
    ride.status = target.value
    ride.version += 1
    ride.event_sequence += 1
    ride.status_changed_at = moment
    ride.updated_at = moment
    if target in TERMINAL_STATUSES:
        ride.terminal_at = moment
    session.add(
        RideTransition(
            ride_id=ride.id,
            sequence=ride.event_sequence,
            from_status=current.value,
            to_status=target.value,
            actor=actor.value,
            occurred_at=moment,
        )
    )
    emit_event(
        session,
        principal=ride_principal(ride),
        resource_type="ride",
        resource_id=ride.public_id,
        sequence=ride.event_sequence,
        event_type=event_type,
        data=ride_event_snapshot(ride),
    )


def transition_ride_or_raise(
    session: Session,
    ride: Ride,
    target: RideStatus,
    event_type: str,
    actor: RideActor,
    *,
    permanent_failure: bool = False,
) -> bool:
    """Apply a transition, returning False when it is not allowed from here."""
    try:
        transition_ride(
            session,
            ride,
            target,
            event_type,
            actor,
            permanent_failure=permanent_failure,
        )
    except InvalidRideTransition:
        return False
    return True


def advance_along_chain(
    session: Session,
    ride: Ride,
    target: RideStatus,
    actor: RideActor = RideActor.SIMULATION,
) -> bool:
    """Advance a ride through the intermediate states up to ``target``.

    A ride that is dispatched, negotiated, and driven passes through an
    ordered set of states. When something further along is reached - the
    simulation put the offer live, or a driver was assigned - the ride is
    advanced one state at a time so that every state it passed through is
    recorded.
    """
    chain = list(RIDE_PROGRESS_CHAIN)
    if target not in chain:
        return False
    target_index = chain.index(target)
    current = RideStatus(ride.status)
    if current in chain:
        current_index = chain.index(current)
        if current_index >= target_index:
            return True
        steps = chain[current_index + 1 : target_index + 1]
    else:
        steps = chain[: target_index + 1]
    for step in steps:
        if not transition_ride_or_raise(
            session, ride, step, f"ride.{step.value.lower()}", actor
        ):
            return False
    return True
