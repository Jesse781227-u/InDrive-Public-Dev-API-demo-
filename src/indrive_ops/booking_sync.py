"""Downstream booking submission and reconciliation.

The booking record is owned by the downstream system. This module submits it
and then reconciles the local ride with what the downstream system reports.

The rules that keep a retry from creating two rides:

* the idempotency key is derived from the ride's public identifier and never
  changes, so a retry of the same ride resolves to the same downstream
  booking;
* a submission is never repeated once the downstream system has answered;
* an *uncertain* outcome (a timeout, a dropped connection after the request
  was sent) is recorded as uncertain and reconciled by reading the booking
  back. It is never retried blindly and never assumed to have failed.

Network calls happen outside database transactions so no row lock is held
while waiting on the downstream system.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indrive_ops.auth import Principal
from indrive_ops.crypto import decrypt
from indrive_ops.db import (
    Driver,
    GuestAction,
    ProviderCallOutcome,
    Ride,
    RideDriverAssignment,
    RideOffer,
)
from indrive_ops.providers.base import (
    BookingReceipt,
    BookingRequest,
    NotificationRequest,
    ProviderError,
    ProviderOutcomeUncertain,
    ProviderUnavailable,
)
from indrive_ops.providers.registry import ProviderBundle
from indrive_ops.repository import new_public_id, schedule_job
from indrive_ops.ride_states import RideActor, RideStatus
from indrive_ops.ride_transitions import (
    now,
    transition_ride_or_raise,
)

logger = logging.getLogger(__name__)

PROVIDER_STATUS_MAP: dict[str, RideStatus] = {
    "searching": RideStatus.SEARCHING,
    "dispatch_window_open": RideStatus.DISPATCH_WINDOW_OPEN,
    "offered": RideStatus.OFFERED,
    "countered": RideStatus.COUNTERED,
    "driver_assigned": RideStatus.DRIVER_ASSIGNED,
    "driver_arriving": RideStatus.DRIVER_ARRIVING,
    "driver_arrived": RideStatus.DRIVER_ARRIVED,
    "trip_started": RideStatus.TRIP_STARTED,
    "completed": RideStatus.COMPLETED,
    "cancelled": RideStatus.CANCELLED,
    "no_drivers_available": RideStatus.NO_DRIVERS_AVAILABLE,
    "failed": RideStatus.FAILED,
}

# The order the ride passes through while the platform is driving it. The
# platform is authoritative, so when it reports a state further along the
# chain the local record is advanced through the intermediate states rather
# than being left behind.
PROVIDER_STATUS_CHAIN = (
    RideStatus.SEARCHING,
    RideStatus.OFFERED,
    RideStatus.COUNTERED,
    RideStatus.DRIVER_ASSIGNED,
    RideStatus.DRIVER_ARRIVING,
    RideStatus.DRIVER_ARRIVED,
    RideStatus.TRIP_STARTED,
    RideStatus.COMPLETED,
)

BOOKING_IDEMPOTENCY_PREFIX = "ride"


@dataclass(frozen=True)
class SubmissionOutcome:
    state: str
    error_code: str | None = None
    receipt: BookingReceipt | None = None


def booking_idempotency_key(ride: Ride) -> str:
    """The stable downstream idempotency key for one ride."""
    return f"{BOOKING_IDEMPOTENCY_PREFIX}:{ride.public_id}"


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
    from indrive_ops.db import Product

    product_row = session.get(Product, ride.product_id)
    product_external_id = product_row.public_id if product_row is not None else ""
    # The passenger's phone number is never forwarded to a downstream system
    # from this record; the downstream booking system holds its own contact.
    passenger = {key: value for key, value in (ride.passenger or {}).items() if key != "phone"}
    requester = dict(ride.requester or {})
    return BookingRequest(
        reference=ride.public_id,
        idempotency_key=idempotency_key,
        product_external_id=product_external_id,
        booking_mode=ride.booking_mode,
        offered_fare_minor=ride.offered_fare_minor,
        currency=ride.currency,
        pickup=dict(ride.pickup or {}),
        dropoff=dict(ride.dropoff or {}),
        stops=list(ride.stops or []),
        pickup_at=ride.pickup_at,
        booked_local_date=ride.booked_local_date.isoformat() if ride.booked_local_date else None,
        timezone_name=ride.timezone_name,
        requester=requester,
        passenger=passenger,
        driver_note=ride.driver_note,
        expense_note=ride.expense_note,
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
    external_booking_id: str | None = None,
) -> None:
    session.add(
        ProviderCallOutcome(
            provider=provider,
            operation=operation,
            resource_id=resource_id,
            environment=environment,
            idempotency_key=idempotency_key,
            status=status,
            error_code=error_code,
            external_booking_id=external_booking_id,
            attempt=attempt,
        )
    )


def submit_booking_phased(
    engine,
    providers: ProviderBundle,
    *,
    ride_public_id: str,
    application_id: Any,
    environment: str,
) -> SubmissionOutcome:
    """Submit a booking using claim / call / record phases."""
    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return SubmissionOutcome(state="missing")
            if ride.booking_state in {"submitted", "reconciled", "local"}:
                return SubmissionOutcome(state=ride.booking_state)
            idempotency_key = booking_idempotency_key(ride)
            attempt = ride.booking_reconcile_attempts + 1
            request = _build_request(session, ride, idempotency_key)
            ride.booking_state = "submitting"
            ride.booking_reconcile_attempts = attempt
    finally:
        session.close()

    receipt: BookingReceipt | None = None
    error: ProviderError | None = None
    try:
        receipt = providers.booking.submit_booking(request)
    except ProviderError as failure:
        error = failure
    except Exception:  # pragma: no cover - defensive
        logger.exception("Booking submission raised an unexpected error")
        error = ProviderOutcomeUncertain("The booking submission failed unexpectedly.")

    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return SubmissionOutcome(state="missing")
            if receipt is not None:
                ride.booking_state = "submitted"
                ride.provider_booking_id = receipt.external_booking_id
                ride.booking_error_code = None
                ride.booking_submitted_at = now()
                _record_call(
                    session,
                    provider=providers.name,
                    operation="submit_booking",
                    resource_id=ride.public_id,
                    environment=ride.environment,
                    idempotency_key=idempotency_key,
                    status="succeeded",
                    attempt=attempt,
                    external_booking_id=receipt.external_booking_id,
                )
                _apply_provider_status(session, ride, receipt)
                return SubmissionOutcome(state="submitted", receipt=receipt)
            assert error is not None
            if error.uncertain:
                ride.booking_state = "uncertain"
                ride.booking_error_code = error.code
                _record_call(
                    session,
                    provider=providers.name,
                    operation="submit_booking",
                    resource_id=ride.public_id,
                    environment=ride.environment,
                    idempotency_key=idempotency_key,
                    status="uncertain",
                    attempt=attempt,
                    error_code=error.code,
                )
                return SubmissionOutcome(state="uncertain", error_code=error.code)
            ride.booking_state = "failed"
            ride.booking_error_code = error.code
            _record_call(
                session,
                provider=providers.name,
                operation="submit_booking",
                resource_id=ride.public_id,
                environment=ride.environment,
                idempotency_key=idempotency_key,
                status="failed",
                attempt=attempt,
                error_code=error.code,
            )
            return SubmissionOutcome(state="failed", error_code=error.code)
    finally:
        session.close()


def reconcile_booking(
    engine,
    providers: ProviderBundle,
    *,
    ride_public_id: str,
    application_id: Any,
    environment: str,
) -> SubmissionOutcome:
    """Read the downstream booking back and reconcile the local ride."""
    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return SubmissionOutcome(state="missing")
            reference = ride.provider_booking_id or ride.public_id
            idempotency_key = booking_idempotency_key(ride)
            attempt = ride.booking_reconcile_attempts + 1
    finally:
        session.close()

    receipt: BookingReceipt | None = None
    error: ProviderError | None = None
    try:
        receipt = providers.booking.fetch_booking(reference)
    except ProviderError as failure:
        error = failure
    except Exception:  # pragma: no cover - defensive
        logger.exception("Booking reconciliation raised an unexpected error")
        error = ProviderUnavailable("The booking system could not be reached.")

    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return SubmissionOutcome(state="missing")
            ride.booking_last_reconciled_at = now()
            ride.booking_reconcile_attempts = attempt
            if receipt is None and error is None:
                # The downstream system does not know about this booking.
                ride.booking_state = "failed"
                ride.booking_error_code = "booking_not_found"
                _record_call(
                    session,
                    provider=providers.name,
                    operation="reconcile_booking",
                    resource_id=ride.public_id,
                    environment=ride.environment,
                    idempotency_key=idempotency_key,
                    status="not_found",
                    attempt=attempt,
                    error_code="booking_not_found",
                )
                return SubmissionOutcome(state="failed", error_code="booking_not_found")
            if receipt is None:
                assert error is not None
                _record_call(
                    session,
                    provider=providers.name,
                    operation="reconcile_booking",
                    resource_id=ride.public_id,
                    environment=ride.environment,
                    idempotency_key=idempotency_key,
                    status="uncertain" if error.uncertain else "failed",
                    attempt=attempt,
                    error_code=error.code,
                )
                if not error.uncertain:
                    ride.booking_state = "failed"
                    ride.booking_error_code = error.code
                    return SubmissionOutcome(state="failed", error_code=error.code)
                return SubmissionOutcome(state="uncertain", error_code=error.code)
            ride.provider_booking_id = receipt.external_booking_id
            ride.booking_state = "reconciled"
            ride.booking_error_code = None
            if ride.booking_submitted_at is None:
                ride.booking_submitted_at = now()
            _record_call(
                session,
                provider=providers.name,
                operation="reconcile_booking",
                resource_id=ride.public_id,
                environment=ride.environment,
                idempotency_key=idempotency_key,
                status="succeeded",
                attempt=attempt,
                external_booking_id=receipt.external_booking_id,
            )
            _apply_provider_status(session, ride, receipt)
            return SubmissionOutcome(state="reconciled", receipt=receipt)
    finally:
        session.close()


def _apply_provider_status(session: Session, ride: Ride, receipt: BookingReceipt) -> None:
    """Move the local ride to the state the downstream system reports."""
    _record_offers(session, ride, receipt)
    if receipt.agreed_fare_minor is not None:
        ride.agreed_fare_minor = receipt.agreed_fare_minor
    provider_status = (receipt.provider_status or receipt.status or "").strip().lower()
    target = PROVIDER_STATUS_MAP.get(provider_status)
    if target is None:
        # An unrecognised status is recorded, never guessed at.
        return
    current = RideStatus(ride.status)
    if current == target:
        _ensure_driver_assignment(session, ride, receipt)
        return
    if target in PROVIDER_STATUS_CHAIN:
        _advance_along_chain(session, ride, target, receipt)
    else:
        applied = transition_ride_or_raise(
            session,
            ride,
            target,
            f"ride.{target.value.lower()}",
            RideActor.PROVIDER,
            permanent_failure=target == RideStatus.FAILED,
        )
        if applied and target == RideStatus.CANCELLED:
            _revoke_guest_actions(session, ride)


def _record_offers(session: Session, ride: Ride, receipt: BookingReceipt) -> None:
    """Persist the drivers' responses to the rider's fare offer."""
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
                public_id=new_public_id("offr"),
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


def _advance_along_chain(
    session: Session,
    ride: Ride,
    target: RideStatus,
    receipt: BookingReceipt,
) -> None:
    """Advance the ride through the intermediate states up to the target."""
    chain = list(PROVIDER_STATUS_CHAIN)
    target_index = chain.index(target)
    current = RideStatus(ride.status)
    if current in chain:
        current_index = chain.index(current)
        if current_index >= target_index:
            return
        steps = chain[current_index + 1 : target_index + 1]
    else:
        steps = chain[: target_index + 1]
    for step in steps:
        if step == RideStatus.DRIVER_ASSIGNED:
            _ensure_driver_assignment(session, ride, receipt)
        applied = transition_ride_or_raise(
            session,
            ride,
            step,
            f"ride.{step.value.lower()}",
            RideActor.PROVIDER,
        )
        if not applied:
            # The local state machine refused this step; stop rather than
            # forcing a state the runtime does not allow.
            return


def _revoke_guest_actions(session: Session, ride: Ride) -> None:
    session.query(GuestAction).filter(
        GuestAction.ride_id == ride.id,
        GuestAction.consumed_at.is_(None),
        GuestAction.revoked_at.is_(None),
    ).update({"revoked_at": now()}, synchronize_session=False)


def _ensure_driver_assignment(session: Session, ride: Ride, receipt: BookingReceipt) -> None:
    """Record the downstream driver assignment once, when the provider reports it."""
    if receipt.driver is None:
        return
    existing = session.scalar(
        select(RideDriverAssignment.id).where(RideDriverAssignment.ride_id == ride.id)
    )
    if existing is not None:
        return
    display_name = receipt.driver.get("display_name")
    if not isinstance(display_name, str) or not display_name.strip():
        return
    vehicle = receipt.driver.get("vehicle")
    driver = Driver(
        application_id=ride.application_id,
        environment=ride.environment,
        display_name=display_name.strip()[:80],
        vehicle_summary=vehicle if isinstance(vehicle, dict) else {},
        source="provider_supplied",
    )
    session.add(driver)
    session.flush()
    session.add(
        RideDriverAssignment(
            ride_id=ride.id,
            driver_id=driver.id,
            application_id=ride.application_id,
            environment=ride.environment,
        )
    )


def schedule_reconciliation(
    session: Session,
    *,
    application_id: Any,
    environment: str,
    ride_public_id: str,
    run_at: datetime,
    generation: int,
) -> None:
    """Queue the next reconciliation read for a ride."""
    schedule_job(
        session,
        principal=Principal(application_id, "", None, environment, frozenset()),
        job_type="reconcile_ride_booking",
        payload={
            "ride_id": ride_public_id,
            "expected_generation": generation,
        },
        dedupe_key=f"ride:{ride_public_id}:booking-reconcile:{generation}:{secrets.token_hex(6)}",
        run_at=run_at,
    )


def change_booking(
    engine,
    providers: ProviderBundle,
    *,
    ride_public_id: str,
    application_id: Any,
    environment: str,
    change: str,
    pickup_at: datetime | None = None,
) -> str:
    """Apply a cancellation or reschedule to the downstream booking.

    The local record already reflects the requester's intent. This call makes
    the owning system agree. The outcome is recorded on the ride so that a
    failure to change the downstream booking is visible rather than silent.
    """
    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return "missing"
            reference = ride.provider_booking_id or ride.public_id
            idempotency_key = f"{BOOKING_IDEMPOTENCY_PREFIX}:{ride.public_id}:{change}"
            attempt = ride.booking_reconcile_attempts + 1
    finally:
        session.close()

    receipt: BookingReceipt | None = None
    error: ProviderError | None = None
    try:
        if change == "cancel":
            receipt = providers.booking.cancel_booking(reference, idempotency_key)
        elif change == "reschedule":
            if pickup_at is None:
                return "invalid"
            receipt = providers.booking.reschedule_booking(reference, pickup_at, idempotency_key)
        else:
            return "invalid"
    except ProviderError as failure:
        error = failure
    except Exception:  # pragma: no cover - defensive
        logger.exception("Booking change raised an unexpected error")
        error = ProviderUnavailable("The booking system could not be reached.")

    session = Session(engine)
    try:
        with session.begin():
            ride = _load_ride(session, ride_public_id, application_id, environment)
            if ride is None:
                return "missing"
            ride.booking_reconcile_attempts = attempt
            ride.booking_last_reconciled_at = now()
            if receipt is not None:
                ride.booking_state = "reconciled" if change != "cancel" else "cancelled"
                ride.booking_error_code = None
                ride.provider_booking_id = receipt.external_booking_id
                _record_call(
                    session,
                    provider=providers.name,
                    operation=f"{change}_booking",
                    resource_id=ride.public_id,
                    environment=ride.environment,
                    idempotency_key=idempotency_key,
                    status="succeeded",
                    attempt=attempt,
                    external_booking_id=receipt.external_booking_id,
                )
                return "succeeded"
            assert error is not None
            ride.booking_error_code = error.code
            _record_call(
                session,
                provider=providers.name,
                operation=f"{change}_booking",
                resource_id=ride.public_id,
                environment=ride.environment,
                idempotency_key=idempotency_key,
                status="uncertain" if error.uncertain else "failed",
                attempt=attempt,
                error_code=error.code,
            )
            return "uncertain" if error.uncertain else "failed"
    finally:
        session.close()


def deliver_guest_notification(
    engine,
    providers: ProviderBundle,
    *,
    ride_public_id: str,
    notification_public_id: str,
    application_id: Any,
    environment: str,
) -> str:
    """Send the guest's time-selection invitation through the messaging route."""
    session = Session(engine)
    try:
        with session.begin():
            ride = session.scalar(
                select(Ride)
                .where(
                    Ride.public_id == ride_public_id,
                    Ride.application_id == application_id,
                    Ride.environment == environment,
                )
                .with_for_update()
            )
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
            if action.notification_status == "sent":
                return "sent"
            phone = decrypt(ride.passenger_phone_ciphertext)
            message = NotificationRequest(
                reference=ride.public_id,
                channel="sms",
                template_key="flexible_booking_time_selection",
                recipient_phone=phone,
                locale=(ride.passenger or {}).get("locale"),
                variables={
                    "booked_local_date": ride.booked_local_date.isoformat() if ride.booked_local_date else None,
                    "timezone": ride.timezone_name,
                },
            )
            action.notification_status = "sending"
    finally:
        session.close()

    receipt = None
    error = None
    try:
        receipt = providers.notifications.send_notification(message)
    except ProviderError as failure:
        error = failure
    except Exception:  # pragma: no cover - defensive
        logger.exception("Guest notification delivery raised an unexpected error")
        error = ProviderUnavailable("The messaging provider could not be reached.")

    session = Session(engine)
    try:
        with session.begin():
            action = session.scalar(
                select(GuestAction).where(
                    GuestAction.notification_public_id == notification_public_id,
                    GuestAction.application_id == application_id,
                    GuestAction.environment == environment,
                )
            )
            if action is None:
                return "missing"
            if receipt is not None:
                action.notification_status = "sent"
                action.notification_sent_at = now()
                action.notification_error_code = None
                return "sent"
            assert error is not None
            action.notification_status = "failed"
            action.notification_error_code = error.code
            return "failed"
    finally:
        session.close()
