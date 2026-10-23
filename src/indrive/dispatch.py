"""The simulated dispatch lifecycle.

A ride, once created, is dispatched by the local simulation. The offer goes
live, simulated drivers respond with their own prices, the requester chooses
one - or lets the negotiation lapse and a driver accepts the original offer -
and only then does the ride progress to completion.

Every step is a real transition with a real event, so the console's history is
the truth about what happened. Every step is also labelled as simulated: the
`dispatch` block on a ride says so explicitly, and the event stream says so on
each entry.

Nothing here talks to an outside system, and nothing here pretends to.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indrive.auth import Principal
from indrive.config import current_config
from indrive.db import (
    DispatchCallOutcome,
    Driver,
    GuestAction,
    Ride,
    RideDriverAssignment,
    RideOffer,
    SimulationSettings,
)
from indrive.providers.base import (
    BookingReceipt,
    BookingRequest,
    ProviderError,
    ProviderOutcomeUncertain,
)
from indrive.providers.registry import ProviderBundle
from indrive.ride_states import RideActor, RideStatus
from indrive.ride_transitions import (
    advance_along_chain,
    now,
    transition_ride,
)
from indrive.repository import schedule_job

logger = logging.getLogger(__name__)

#: How the simulation's dispatch outcome is recorded.
DISPATCH_PENDING = "pending"
DISPATCH_RESPONDED = "responded"
DISPATCH_ASSIGNED = "assigned"
DISPATCH_UNCONFIRMED = "unconfirmed"
DISPATCH_FAILED = "failed"


@dataclass(frozen=True)
class DispatchOutcome:
    state: str
    error_code: str | None = None
    order_id: str | None = None


def _load_ride(session: Session, ride_public_id: str, application_id: Any, environment: str) -> Ride | None:
    return session.scalar(
        select(Ride)
        .where(
            Ride.public_id == ride_public_id,
            Ride.application_id == application_id,
            Ride.environment == environment,
        )
        .with_for_update()
    )


def _build_request(session: Session, ride: Ride, idempotency_key: str) -> BookingRequest:
    from indrive.db import Product

    product_row = session.get(Product, ride.product_id)
    product_external_id = product_row.public_id if product_row is not None else ""
    # The passenger's phone number is never forwarded: there is no outside
    # system to forward it to.
    passenger = {key: value for key, value in (ride.passenger or {}).items() if key != "phone"}
    return BookingRequest(
        reference=ride.public_id,
        idempotency_key=idempotency_key,
        product_external_id=product_external_id,
        booking_mode=ride.booking_mode,
        offered_fare_minor=ride.offered_fare_minor,
        recommended_fare_minor=ride.recommended_fare_minor,
        currency=ride.currency,
        pickup=dict(ride.pickup or {}),
        dropoff=dict(ride.dropoff or {}),
        stops=list(ride.stops or []),
        pickup_at=ride.pickup_at,
        booked_local_date=ride.booked_local_date.isoformat() if ride.booked_local_date else None,
        timezone_name=ride.timezone_name,
        requester=dict(ride.requester or {}),
        passenger=passenger,
        driver_note=ride.driver_note,
        expense_note=ride.expense_note,
        directives=dict(ride.metadata_json or {}).get("simulate") or {},
        simulation_settings=simulation_settings(session, current_config()),
    )


def _record_call(
    session: Session,
    *,
    provider: str,
    operation: str,
    resource_id: str,
    environment: str,
    idempotency_key: str,
    status: str,
    attempt: int,
    error_code: str | None = None,
    order_id: str | None = None,
) -> None:
    session.add(
        DispatchCallOutcome(
            provider=provider,
            operation=operation,
            resource_id=resource_id,
            environment=environment,
            idempotency_key=idempotency_key,
            status=status,
            error_code=error_code,
            external_booking_id=order_id,
            attempt=attempt,
        )
    )


def dispatch_ride(
    engine,
    providers: ProviderBundle,
    *,
    ride_public_id: str,
    application_id: Any,
    environment: str,
) -> DispatchOutcome:
    """Put the requester's offer live and collect the simulated responses."""
    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return DispatchOutcome(state="missing")
            if ride.dispatch_state not in {DISPATCH_PENDING, DISPATCH_UNCONFIRMED, DISPATCH_FAILED}:
                return DispatchOutcome(state=ride.dispatch_state, order_id=ride.dispatch_order_id)
            idempotency_key = f"ride:{ride.public_id}:dispatch"
            attempt = ride.dispatch_attempts + 1
            request = _build_request(session, ride, idempotency_key)
    finally:
        session.close()

    receipt: BookingReceipt | None = None
    error: ProviderError | None = None
    try:
        receipt = providers.booking.submit_booking(request)
    except ProviderError as failure:
        error = failure
    except Exception:  # pragma: no cover - defensive
        logger.exception("The dispatch simulation raised an unexpected error")
        error = ProviderOutcomeUncertain("The dispatch simulation failed unexpectedly.")

    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return DispatchOutcome(state="missing")
            ride.dispatch_attempts = attempt
            if error is not None:
                ride.dispatch_state = (
                    DISPATCH_UNCONFIRMED if error.uncertain else DISPATCH_FAILED
                )
                ride.dispatch_error_code = error.code
                _record_call(
                    session,
                    provider=providers.name,
                    operation="dispatch_ride",
                    resource_id=ride.public_id,
                    environment=ride.environment,
                    idempotency_key=idempotency_key,
                    status=ride.dispatch_state,
                    attempt=attempt,
                    error_code=error.code,
                )
                return DispatchOutcome(state=ride.dispatch_state, error_code=error.code)
            assert receipt is not None
            ride.dispatch_state = DISPATCH_RESPONDED
            ride.dispatch_order_id = receipt.external_booking_id
            ride.dispatch_error_code = None
            ride.dispatch_started_at = now()
            _record_call(
                session,
                provider=providers.name,
                operation="dispatch_ride",
                resource_id=ride.public_id,
                environment=ride.environment,
                idempotency_key=idempotency_key,
                status="succeeded",
                attempt=attempt,
                order_id=receipt.external_booking_id,
            )
            _record_offers(session, ride, receipt)
            _move_to_offered(session, ride, receipt)
            return DispatchOutcome(
                state=ride.dispatch_state, order_id=receipt.external_booking_id
            )
    finally:
        session.close()


def _record_offers(session: Session, ride: Ride, receipt: BookingReceipt) -> None:
    """Persist the simulated drivers' responses to the requester's offer."""
    for offer in receipt.offers:
        existing = session.scalar(
            select(RideOffer).where(
                RideOffer.ride_id == ride.id,
                RideOffer.external_offer_id == offer.external_offer_id,
            )
        )
        if existing is not None:
            existing.offered_fare_minor = offer.offered_fare_minor
            existing.driver_rating = offer.driver_rating
            existing.vehicle_summary = offer.vehicle_summary or {}
            existing.arrival_estimate_seconds = offer.arrival_estimate_seconds
            existing.distance_meters = offer.distance_meters
            continue
        session.add(
            RideOffer(
                public_id=new_offer_public_id(),
                ride_id=ride.id,
                application_id=ride.application_id,
                environment=ride.environment,
                external_offer_id=offer.external_offer_id,
                driver_label=offer.driver_label[:80],
                driver_rating=offer.driver_rating,
                vehicle_summary=offer.vehicle_summary or {},
                offered_fare_minor=offer.offered_fare_minor,
                currency=offer.currency,
                arrival_estimate_seconds=offer.arrival_estimate_seconds,
                distance_meters=offer.distance_meters,
                status="pending",
                source=receipt.source,
            )
        )


def new_offer_public_id() -> str:
    from indrive.repository import new_public_id

    return new_public_id("offr")


def _move_to_offered(session: Session, ride: Ride, receipt: BookingReceipt) -> None:
    """Take the ride from its post-creation state into the negotiation.

    The ride is advanced one state at a time, so the history shows it
    searching, then offering, then being countered.
    """
    current = RideStatus(ride.status)
    if current in {RideStatus.OFFERED, RideStatus.COUNTERED}:
        return
    target = RideStatus.COUNTERED if receipt.offers else RideStatus.OFFERED
    advance_along_chain(session, ride, target, RideActor.SIMULATION)


def close_negotiation(
    engine,
    providers: ProviderBundle,
    *,
    ride_public_id: str,
    application_id: Any,
    environment: str,
) -> DispatchOutcome:
    """Close the negotiation: a simulated driver accepts the offered fare.

    This is what happens when the requester neither accepts a counter-offer nor
    makes a new one. The offer stands, and a driver takes it.
    """
    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return DispatchOutcome(state="missing")
            current = RideStatus(ride.status)
            if current not in {RideStatus.OFFERED, RideStatus.COUNTERED}:
                return DispatchOutcome(state=ride.dispatch_state, order_id=ride.dispatch_order_id)
            now_ = now()
            ride.agreed_fare_minor = ride.offered_fare_minor
            ride.dispatch_state = DISPATCH_ASSIGNED
            ride.version += 1
            ride.event_sequence += 1
            ride.updated_at = now_
            for offer in session.scalars(
                select(RideOffer).where(
                    RideOffer.ride_id == ride.id,
                    RideOffer.status == "pending",
                )
            ).all():
                offer.status = "declined"
                offer.updated_at = now_
            driver = Driver(
                application_id=ride.application_id,
                environment=ride.environment,
                display_name="Simulated driver",
                vehicle_summary={"description": "Simulated vehicle"},
                source="simulation",
            )
            session.add(driver)
            session.flush()
            session.add(
                RideDriverAssignment(
                    ride_id=ride.id,
                    driver_id=driver.id,
                    application_id=ride.application_id,
                    environment=ride.environment,
                    assigned_at=now_,
                )
            )
            transition_ride(
                session,
                ride,
                RideStatus.DRIVER_ASSIGNED,
                "ride.driver_assigned",
                RideActor.SIMULATION,
            )
            return DispatchOutcome(state=ride.dispatch_state, order_id=ride.dispatch_order_id)
    finally:
        session.close()


#: The simulated timeline of a ride once a driver is assigned.
PROGRESS_STEPS: tuple[RideStatus, ...] = (
    RideStatus.DRIVER_ARRIVING,
    RideStatus.DRIVER_ARRIVED,
    RideStatus.TRIP_STARTED,
    RideStatus.COMPLETED,
)


def advance_ride(
    engine,
    *,
    ride_public_id: str,
    application_id: Any,
    environment: str,
) -> str:
    """Move a ride one step further along its simulated progress."""
    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return "missing"
            current = RideStatus(ride.status)
            if current == RideStatus.DRIVER_ASSIGNED:
                target = RideStatus.DRIVER_ARRIVING
            elif current == RideStatus.DRIVER_ARRIVING:
                target = RideStatus.DRIVER_ARRIVED
            elif current == RideStatus.DRIVER_ARRIVED:
                target = RideStatus.TRIP_STARTED
            elif current == RideStatus.TRIP_STARTED:
                target = RideStatus.COMPLETED
            else:
                return "idle"
            transition_ride(
                session,
                ride,
                target,
                f"ride.{target.value.lower()}",
                RideActor.SIMULATION,
            )
            if target == RideStatus.COMPLETED:
                ride.dispatch_state = "completed"
            return target.value.lower()
    finally:
        session.close()


def notify_guest(
    engine,
    providers: ProviderBundle,
    *,
    ride_public_id: str,
    notification_public_id: str,
    application_id: Any,
    environment: str,
) -> str:
    """Simulate the guest's time-selection invitation.

    No message leaves the process, so the notification is recorded as
    *simulated* rather than *sent*. Saying "sent" would be a lie the console
    would then display.
    """
    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return "missing"
            action = session.scalar(
                select(GuestAction).where(
                    GuestAction.notification_public_id == notification_public_id,
                    GuestAction.ride_id == ride.id,
                )
            )
            if action is None:
                return "missing"
            if action.notification_status in {"simulated", "sent"}:
                return action.notification_status
            action.notification_status = "simulated"
            action.notification_sent_at = now()
            action.notification_error_code = None
            return "simulated"
    finally:
        session.close()


def schedule(
    session: Session,
    *,
    application_id: Any,
    environment: str,
    job_type: str,
    payload: dict[str, Any],
    dedupe_key: str,
    run_at: datetime,
) -> None:
    """Queue the next simulated step."""
    schedule_job(
        session,
        principal=Principal(application_id, "", None, environment, frozenset()),
        job_type=job_type,
        payload=payload,
        dedupe_key=dedupe_key,
        run_at=run_at,
    )


def negotiation_deadline(seconds: int, *, reference: str) -> datetime:
    return now() + timedelta(seconds=seconds)


#: The simulation's timings, as an operator can change them.
SETTING_BOUNDS = {
    "dispatch_delay_seconds": (0, 3600),
    "offer_window_seconds": (0, 86400),
    "progress_delay_seconds": (0, 3600),
    "driver_response_count": (1, 12),
}


def simulation_settings(session: Session, config) -> dict[str, int]:
    """The simulation's timings: what is persisted, else the configuration.

    The caller's session is used, never a second one: opening a second
    session against the same database while the first holds a transaction
    would interleave two transactions on one connection.
    """
    defaults = {
        "dispatch_delay_seconds": int(config.get("SIMULATION_DISPATCH_DELAY_SECONDS", 6)),
        "offer_window_seconds": int(config.get("SIMULATION_OFFER_WINDOW_SECONDS", 120)),
        "progress_delay_seconds": int(config.get("SIMULATION_PROGRESS_DELAY_SECONDS", 8)),
        "driver_response_count": int(config.get("SIMULATION_DRIVER_RESPONSE_COUNT", 3)),
    }
    row = session.get(SimulationSettings, 1)
    if row is None:
        return defaults
    return {
        "dispatch_delay_seconds": int(row.dispatch_delay_seconds),
        "offer_window_seconds": int(row.offer_window_seconds),
        "progress_delay_seconds": int(row.progress_delay_seconds),
        "driver_response_count": int(row.driver_response_count),
    }


def update_simulation_settings(session: Session, values: dict[str, int]) -> dict[str, int]:
    """Persist new simulation timings, creating the row if it is not there."""
    row = session.get(SimulationSettings, 1)
    if row is None:
        row = SimulationSettings(id=1)
        session.add(row)
        session.flush()
    for key, value in values.items():
        setattr(row, key, value)
    row.updated_at = now()
    session.flush()
    return {
        "dispatch_delay_seconds": int(row.dispatch_delay_seconds),
        "offer_window_seconds": int(row.offer_window_seconds),
        "progress_delay_seconds": int(row.progress_delay_seconds),
        "driver_response_count": int(row.driver_response_count),
    }
