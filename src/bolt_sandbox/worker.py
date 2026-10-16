from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from bolt_sandbox.auth import Principal
from bolt_sandbox.db import (
    OutboxJob,
    Ride,
    RideTransition,
)
from bolt_sandbox.repository import emit_event, schedule_job
from bolt_sandbox.ride_states import (
    InvalidRideTransition,
    RideActor,
    RideMode,
    RideStatus,
    validate_ride_transition,
)

logger = logging.getLogger(__name__)
_RETRY_DELAY = timedelta(seconds=5)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _ride_event_snapshot(ride: Ride) -> dict:
    return {
        "id": ride.public_id,
        "service_type": "ride",
        "booking_mode": ride.booking_mode,
        "status": ride.status,
        "pickup_at": _timestamp(ride.pickup_at) if ride.pickup_at else None,
        "booked_local_date": ride.booked_local_date.isoformat() if ride.booked_local_date else None,
        "timezone": ride.timezone_name,
        "environment": ride.environment,
    }


def _transition_ride(
    session: Session,
    ride: Ride,
    target: RideStatus,
    event_type: str,
    actor: RideActor = RideActor.SANDBOX_WORKER,
    *,
    permanent_failure: bool = False,
) -> None:
    current = RideStatus(ride.status)
    validate_ride_transition(
        RideMode(ride.booking_mode),
        current,
        target,
        actor,
        permanent_failure=permanent_failure,
    )
    now = _now()
    ride.status = target.value
    ride.version += 1
    ride.event_sequence += 1
    ride.status_changed_at = now
    ride.updated_at = now
    if target in {
        RideStatus.COMPLETED,
        RideStatus.CANCELLED,
        RideStatus.EXPIRED,
        RideStatus.NO_DRIVERS_AVAILABLE,
        RideStatus.FAILED,
    }:
        ride.terminal_at = now
    session.add(
        RideTransition(
            ride_id=ride.id,
            sequence=ride.event_sequence,
            from_status=current.value,
            to_status=target.value,
            actor=actor.value,
            occurred_at=now,
        )
    )
    principal = Principal(ride.application_id, "", None, ride.environment, frozenset())
    emit_event(
        session,
        principal=principal,
        resource_type="ride",
        resource_id=ride.public_id,
        sequence=ride.event_sequence,
        event_type=event_type,
        data=_ride_event_snapshot(ride),
    )


def _get_ride(session: Session, job: OutboxJob) -> Ride | None:
    public_id = job.payload.get("ride_id")
    if not isinstance(public_id, str):
        job.status = "dead_lettered"
        job.last_error_code = "invalid_job_payload"
        return None
    ride = session.scalar(
        select(Ride)
        .where(
            Ride.public_id == public_id,
            Ride.application_id == job.application_id,
            Ride.environment == job.environment,
        )
        .with_for_update()
    )
    if (
        ride is None
        or ride.version != job.payload.get("expected_version")
        or (
            job.payload.get("expected_generation") is not None
            and ride.schedule_generation != job.payload["expected_generation"]
        )
    ):
        return None
    return ride


def _run_ride_job(session: Session, job: OutboxJob) -> None:
    ride = _get_ride(session, job)
    if ride is None:
        return
    if ride.environment != "test":
        job.status = "dead_lettered"
        job.last_error_code = "environment_not_synthetic"
        return
    mode = RideMode(ride.booking_mode)
    state = RideStatus(ride.status)
    now = _now()
    if job.job_type == "expire_flexible_booking":
        if state != RideStatus.FLEXIBLE_BOOKING_OPEN:
            return
        _transition_ride(session, ride, RideStatus.EXPIRED, "ride.expired", RideActor.SCHEDULER)
        return
    if job.job_type == "schedule_flexible_ride":
        if state != RideStatus.FLEXIBLE_TIME_SELECTED or mode != RideMode.FLEXIBLE_DATE:
            return
        _transition_ride(session, ride, RideStatus.SCHEDULED, "ride.scheduled", RideActor.SCHEDULER)
        return
def process_one(engine) -> bool:
    session = Session(engine)
    try:
        with session.begin():
            now = _now()
            job = session.scalar(
                select(OutboxJob)
                .where(
                    or_(
                        (OutboxJob.status == "pending") & (OutboxJob.run_at <= now),
                        (OutboxJob.status == "leased") & (OutboxJob.lease_expires_at <= now),
                    ),
                )
                .order_by(OutboxJob.run_at, OutboxJob.id)
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if job is None:
                return False
            job.status = "leased"
            job.lease_expires_at = now + timedelta(seconds=30)
            job.attempts += 1
            if job.job_type in {
                "schedule_flexible_ride",
                "expire_flexible_booking",
            }:
                _run_ride_job(session, job)
            elif job.job_type in {
                "begin_on_demand_search",
                "begin_scheduled_search",
                "open_dispatch_window",
                "finish_ride_search",
                "assign_ride_driver",
                "ride_driver_arriving",
                "ride_driver_arrived",
                "ride_trip_started",
                "ride_complete",
            }:
                job.status = "dead_lettered"
                job.last_error_code = "dispatch_provider_unconfigured"
            elif job.job_type in {
                "begin_courier_search",
                "finish_delivery_search",
                "assign_delivery_courier",
                "delivery_courier_arriving_pickup",
                "delivery_courier_arrived_pickup",
                "delivery_sender_handoff",
                "delivery_parcel_picked_up",
                "delivery_in_transit",
                "delivery_courier_arrived_dropoff",
                "delivery_recipient_handoff",
                "delivery_complete",
            }:
                job.status = "dead_lettered"
                job.last_error_code = "courier_dispatch_unconfigured"
            elif job.job_type == "deliver_synthetic_guest_notification":
                job.status = "dead_lettered"
                job.last_error_code = "messaging_provider_unconfigured"
            else:
                job.status = "dead_lettered"
                job.last_error_code = "unknown_job_type"
            if job.status == "leased":
                job.status = "completed"
                job.completed_at = _now()
                job.lease_expires_at = None
        return True
    except SQLAlchemyError:
        logger.exception("Database error while processing an outbox job")
        retry_session = Session(engine)
        try:
            with retry_session.begin():
                job = retry_session.get(OutboxJob, job.id) if "job" in locals() and job is not None else None
                if job is not None and job.status in {"pending", "leased"}:
                    job.status = "pending"
                    job.run_at = _now() + _RETRY_DELAY
                    job.lease_expires_at = None
                    job.last_error_code = "database_retry"
        finally:
            retry_session.close()
        return False
    finally:
        session.close()


def run_worker(engine, *, poll_interval: float = 0.5) -> None:
    while True:
        if not process_one(engine):
            time.sleep(poll_interval)

