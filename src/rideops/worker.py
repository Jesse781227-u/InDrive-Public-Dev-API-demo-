"""The durable worker.

The worker claims one unit of work at a time. Work is claimed in a short
transaction, executed outside any transaction that holds a row lock, and
recorded in a further short transaction. A worker that dies mid-job releases
its lease after the lease expires and the job is retried, so work is neither
lost nor duplicated.

Job types:

``schedule_flexible_ride`` / ``expire_flexible_booking``
    Commit a guest's selected time, or expire a flexible booking that was
    never answered.

``submit_ride_booking``
    Submit a ride booking to the owning downstream system.

``reconcile_ride_booking``
    Read a booking back from the downstream system and reconcile the local
    ride, including resolving an uncertain submission outcome.

``deliver_webhook``
    Deliver one queued event to a webhook endpoint.

``run_retention``
    Apply the retention and deletion policies.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from rideops.dispatch import (
    DISPATCH_FAILED,
    DISPATCH_UNCONFIRMED,
    advance_ride,
    close_negotiation,
    dispatch_ride,
    notify_guest,
    simulation_settings,
)
from rideops.db import (
    Delivery,
    Event,
    GuestAction,
    OutboxJob,
    RequestObservation,
    Ride,
)
from rideops.providers.registry import ProviderBundle
from rideops.ride_states import RideActor, RideMode, RideStatus
from rideops.ride_transitions import ride_principal as _ride_principal
from rideops.ride_transitions import transition_ride
from rideops.repository import schedule_job
from rideops.retention import RetentionResult, run_retention
from rideops.webhook_service import (
    claim_due_delivery,
    complete_attempt,
    prepare_attempt,
    perform_attempt,
    release_expired_leases,
)

logger = logging.getLogger(__name__)
_RETRY_DELAY = timedelta(seconds=5)
_LEASE_SECONDS = 30

_DEAD_LETTER_CODES = {
    "begin_on_demand_search": "dispatch_provider_unconfigured",
    "begin_scheduled_search": "dispatch_provider_unconfigured",
    "open_dispatch_window": "dispatch_provider_unconfigured",
    "finish_ride_search": "dispatch_provider_unconfigured",
    "assign_ride_driver": "dispatch_provider_unconfigured",
    "ride_driver_arriving": "dispatch_provider_unconfigured",
    "ride_driver_arrived": "dispatch_provider_unconfigured",
    "ride_trip_started": "dispatch_provider_unconfigured",
    "ride_complete": "dispatch_provider_unconfigured",
    "begin_courier_search": "courier_dispatch_unconfigured",
    "finish_delivery_search": "courier_dispatch_unconfigured",
    "assign_delivery_courier": "courier_dispatch_unconfigured",
    "delivery_courier_arriving_pickup": "courier_dispatch_unconfigured",
    "delivery_courier_arrived_pickup": "courier_dispatch_unconfigured",
    "delivery_sender_handoff": "courier_dispatch_unconfigured",
    "delivery_parcel_picked_up": "courier_dispatch_unconfigured",
    "delivery_in_transit": "courier_dispatch_unconfigured",
    "delivery_courier_arrived_dropoff": "courier_dispatch_unconfigured",
    "delivery_recipient_handoff": "courier_dispatch_unconfigured",
    "delivery_complete": "courier_dispatch_unconfigured",
    "deliver_synthetic_guest_notification": "messaging_provider_unconfigured",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ClaimedJob:
    id: Any
    job_type: str
    payload: dict[str, Any]
    application_id: Any
    environment: str
    attempts: int


def process_one(engine, providers: ProviderBundle | None = None) -> bool:
    """Claim and execute one unit of durable work.

    Returns ``True`` when work was found, regardless of whether that work
    succeeded; failures are recorded on the job and retried.
    """
    providers = _resolve_providers(providers)
    claimed = _claim_job(engine)
    if claimed is not None:
        _execute_job(engine, providers, claimed)
        return True
    return _process_webhook_delivery(engine)


def _resolve_providers(providers: ProviderBundle | None) -> ProviderBundle | None:
    """Use the explicitly supplied adapters, or the ones this deployment uses.

    The worker must not depend on being called from a request: it runs in its
    own process, and it is called directly by tests. When there is no
    application context the adapters are built from the configuration.
    """
    if providers is not None:
        return providers
    from flask import current_app, has_app_context

    if has_app_context():
        return current_app.extensions.get("providers")
    from rideops.config import current_config
    from rideops.providers import build_providers

    return build_providers(current_config())


def _claim_job(engine) -> ClaimedJob | None:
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
                return None
            job.status = "leased"
            job.lease_expires_at = now + timedelta(seconds=_LEASE_SECONDS)
            job.attempts += 1
            return ClaimedJob(
                id=job.id,
                job_type=job.job_type,
                payload=dict(job.payload or {}),
                application_id=job.application_id,
                environment=job.environment,
                attempts=job.attempts,
            )
    finally:
        session.close()


def _execute_job(engine, providers: ProviderBundle | None, job: ClaimedJob) -> None:
    try:
        if job.job_type in {"schedule_flexible_ride", "expire_flexible_booking"}:
            _run_ride_job(engine, job)
        elif job.job_type == "simulate_ride_dispatch":
            _run_dispatch(engine, providers, job)
        elif job.job_type == "simulate_ride_negotiation_end":
            _run_negotiation_end(engine, providers, job)
        elif job.job_type == "simulate_ride_progress":
            _run_ride_progress(engine, job)
        elif job.job_type == "simulate_guest_notification":
            _run_guest_notification(engine, providers, job)
        elif job.job_type == "simulate_delivery_dispatch":
            _run_delivery_dispatch(engine, job)
        elif job.job_type == "simulate_delivery_negotiation_end":
            _run_delivery_negotiation_end(engine, job)
        elif job.job_type == "simulate_delivery_progress":
            _run_delivery_progress(engine, job)
        elif job.job_type == "run_retention":
            _run_retention(engine, job)
        elif job.job_type in _DEAD_LETTER_CODES:
            _dead_letter(engine, job, _DEAD_LETTER_CODES[job.job_type])
        else:
            _dead_letter(engine, job, "unknown_job_type")
    except SQLAlchemyError:
        logger.exception("Database error while processing an outbox job")
        _retry_job(engine, job, "database_retry")
    except Exception:
        logger.exception("Unexpected error while processing an outbox job")
        _retry_job(engine, job, "job_error")


def _dead_letter(engine, job: ClaimedJob, code: str) -> None:
    session = Session(engine)
    try:
        with session.begin():
            row = session.get(OutboxJob, job.id)
            if row is None:
                return
            row.status = "dead_lettered"
            row.last_error_code = code
            row.lease_expires_at = None
            row.completed_at = _now()
    finally:
        session.close()


def _retry_job(engine, job: ClaimedJob, code: str) -> None:
    session = Session(engine)
    try:
        with session.begin():
            row = session.get(OutboxJob, job.id)
            if row is None:
                return
            if row.status in {"pending", "leased"}:
                row.status = "pending"
                row.run_at = _now() + _RETRY_DELAY
                row.lease_expires_at = None
                row.last_error_code = code
    finally:
        session.close()


def _complete_job(engine, job: ClaimedJob) -> None:
    session = Session(engine)
    try:
        with session.begin():
            row = session.get(OutboxJob, job.id)
            if row is None:
                return
            row.status = "completed"
            row.completed_at = _now()
            row.lease_expires_at = None
    finally:
        session.close()


def _get_ride(session: Session, job: ClaimedJob) -> Ride | None:
    public_id = job.payload.get("ride_id")
    if not isinstance(public_id, str):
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


def _run_ride_job(engine, job: ClaimedJob) -> None:
    session = Session(engine)
    try:
        with session.begin():
            ride = _get_ride(session, job)
            if ride is None:
                row = session.get(OutboxJob, job.id)
                if row is not None:
                    row.status = "completed"
                    row.completed_at = _now()
                    row.lease_expires_at = None
                return
            mode = RideMode(ride.booking_mode)
            state = RideStatus(ride.status)
            if job.job_type == "expire_flexible_booking":
                if state == RideStatus.FLEXIBLE_BOOKING_OPEN:
                    transition_ride(
                        session,
                        ride,
                        RideStatus.EXPIRED,
                        "ride.expired",
                        RideActor.SCHEDULER,
                    )
            elif job.job_type == "schedule_flexible_ride":
                if state == RideStatus.FLEXIBLE_TIME_SELECTED and mode == RideMode.FLEXIBLE_DATE:
                    transition_ride(
                        session,
                        ride,
                        RideStatus.SCHEDULED,
                        "ride.scheduled",
                        RideActor.SCHEDULER,
                    )
                    # The pickup time is now known, so the ride can be
                    # dispatched and its offer put live.
                    if ride.dispatch_state == "pending":
                        schedule_job(
                            session,
                            principal=_ride_principal(ride),
                            job_type="simulate_ride_dispatch",
                            payload={
                                "ride_id": ride.public_id,
                                "expected_version": ride.version,
                            },
                            dedupe_key=f"ride:{ride.public_id}:dispatch",
                            run_at=_now()
                            + timedelta(
                                seconds=int(
                                    _worker_config(engine).get("SIMULATION_DISPATCH_DELAY_SECONDS", 6)
                                )
                            ),
                        )
            row = session.get(OutboxJob, job.id)
            if row is not None:
                row.status = "completed"
                row.completed_at = _now()
                row.lease_expires_at = None
    finally:
        session.close()


def _run_dispatch(engine, providers: ProviderBundle | None, job: ClaimedJob) -> None:
    """Put the requester's offer live and collect the simulated responses."""
    if providers is None:
        _dead_letter(engine, job, "simulation_unavailable")
        return
    ride_public_id = job.payload.get("ride_id")
    if not isinstance(ride_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    outcome = dispatch_ride(
        engine,
        providers,
        ride_public_id=ride_public_id,
        application_id=job.application_id,
        environment=job.environment,
    )
    if outcome.state in {DISPATCH_FAILED, DISPATCH_UNCONFIRMED}:
        _complete_job(engine, job)
        return
    if outcome.state in {"responded", "assigned"}:
        _schedule_negotiation_end(engine, job, ride_public_id)
        _complete_job(engine, job)
        return
    _complete_job(engine, job)


def _schedule_negotiation_end(engine, job: ClaimedJob, ride_public_id: str) -> None:
    """Queue the moment the offer stops attracting responses."""
    session = Session(engine)
    try:
        with session.begin():
            ride = session.scalar(
                select(Ride).where(
                    Ride.public_id == ride_public_id,
                    Ride.application_id == job.application_id,
                    Ride.environment == job.environment,
                )
            )
            if ride is None:
                return
            window = simulation_settings(session, _worker_config(engine))["offer_window_seconds"]
            schedule_job(
                session,
                principal=_ride_principal(ride),
                job_type="simulate_ride_negotiation_end",
                payload={"ride_id": ride.public_id},
                dedupe_key=f"ride:{ride.public_id}:negotiation-end",
                run_at=_now() + timedelta(seconds=window),
            )
    finally:
        session.close()


def _run_negotiation_end(engine, providers: ProviderBundle | None, job: ClaimedJob) -> None:
    """Close the negotiation: a simulated driver accepts the offered fare."""
    ride_public_id = job.payload.get("ride_id")
    if not isinstance(ride_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    outcome = close_negotiation(
        engine,
        providers,
        ride_public_id=ride_public_id,
        application_id=job.application_id,
        environment=job.environment,
    )
    if outcome.state == "assigned":
        _schedule_progress(engine, job, ride_public_id)
    _complete_job(engine, job)


def _schedule_progress(engine, job: ClaimedJob, ride_public_id: str) -> None:
    """Queue the next step of the ride's simulated progress."""
    session = Session(engine)
    try:
        with session.begin():
            ride = session.scalar(
                select(Ride).where(
                    Ride.public_id == ride_public_id,
                    Ride.application_id == job.application_id,
                    Ride.environment == job.environment,
                )
            )
            if ride is None:
                return
            delay = simulation_settings(session, _worker_config(engine))["progress_delay_seconds"]
            schedule_job(
                session,
                principal=_ride_principal(ride),
                job_type="simulate_ride_progress",
                payload={"ride_id": ride.public_id},
                dedupe_key=f"ride:{ride.public_id}:progress:{ride.event_sequence}",
                run_at=_now() + timedelta(seconds=delay),
            )
    finally:
        session.close()


def _run_ride_progress(engine, job: ClaimedJob) -> None:
    """Move a ride one step further along its simulated progress."""
    ride_public_id = job.payload.get("ride_id")
    if not isinstance(ride_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    result = advance_ride(
        engine,
        ride_public_id=ride_public_id,
        application_id=job.application_id,
        environment=job.environment,
    )
    if result in {"driver_arriving", "driver_arrived", "trip_started"}:
        _schedule_progress(engine, job, ride_public_id)
    _complete_job(engine, job)


def _run_guest_notification(engine, providers: ProviderBundle | None, job: ClaimedJob) -> None:
    """Simulate the guest's time-selection invitation."""
    ride_public_id = job.payload.get("ride_id")
    notification_public_id = job.payload.get("notification_id")
    if not isinstance(ride_public_id, str) or not isinstance(notification_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    outcome = notify_guest(
        engine,
        providers,
        ride_public_id=ride_public_id,
        notification_public_id=notification_public_id,
        application_id=job.application_id,
        environment=job.environment,
    )
    if outcome in {"simulated", "missing"}:
        _complete_job(engine, job)
        return
    _retry_job(engine, job, "notification_delivery_failed")


def _run_delivery_dispatch(engine, job: ClaimedJob) -> None:
    """Put the sender's offer live and collect the couriers' responses."""
    from rideops.delivery_dispatch import dispatch_delivery

    delivery_public_id = job.payload.get("delivery_id")
    if not isinstance(delivery_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    session = Session(engine)
    try:
        with session.begin():
            outcome = dispatch_delivery(
                session,
                delivery_public_id=delivery_public_id,
                application_id=job.application_id,
                environment=job.environment,
            )
    finally:
        session.close()
    if outcome.state == "missing":
        _dead_letter(engine, job, "invalid_job_payload")
        return
    _schedule_delivery_negotiation_end(engine, job, delivery_public_id)
    _complete_job(engine, job)


def _schedule_delivery_negotiation_end(engine, job: ClaimedJob, delivery_public_id: str) -> None:
    """Queue the moment the offer stops attracting responses."""
    session = Session(engine)
    try:
        with session.begin():
            delivery = session.scalar(
                select(Delivery).where(
                    Delivery.public_id == delivery_public_id,
                    Delivery.application_id == job.application_id,
                    Delivery.environment == job.environment,
                )
            )
            if delivery is None:
                return
            window = int(_worker_config(engine).get("SIMULATION_OFFER_WINDOW_SECONDS", 120))
            schedule_job(
                session,
                principal=_ride_principal(delivery),
                job_type="simulate_delivery_negotiation_end",
                payload={"delivery_id": delivery.public_id},
                dedupe_key=f"delivery:{delivery.public_id}:negotiation-end",
                run_at=_now() + timedelta(seconds=window),
            )
    finally:
        session.close()


def _run_delivery_negotiation_end(engine, job: ClaimedJob) -> None:
    """The offer window closes and a courier takes the offered price."""
    from rideops.delivery_dispatch import close_negotiation

    delivery_public_id = job.payload.get("delivery_id")
    if not isinstance(delivery_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    session = Session(engine)
    try:
        with session.begin():
            outcome = close_negotiation(
                session,
                delivery_public_id=delivery_public_id,
                application_id=job.application_id,
                environment=job.environment,
            )
    finally:
        session.close()
    if outcome.state == "assigned":
        _schedule_delivery_progress(engine, job, delivery_public_id)
    _complete_job(engine, job)


def _schedule_delivery_progress(engine, job: ClaimedJob, delivery_public_id: str) -> None:
    """Queue the next step of the delivery's journey."""
    session = Session(engine)
    try:
        with session.begin():
            delivery = session.scalar(
                select(Delivery).where(
                    Delivery.public_id == delivery_public_id,
                    Delivery.application_id == job.application_id,
                    Delivery.environment == job.environment,
                )
            )
            if delivery is None:
                return
            delay = int(_worker_config(engine).get("SIMULATION_PROGRESS_DELAY_SECONDS", 8))
            schedule_job(
                session,
                principal=_ride_principal(delivery),
                job_type="simulate_delivery_progress",
                payload={"delivery_id": delivery.public_id, "generation": delivery.event_sequence},
                dedupe_key=f"delivery:{delivery.public_id}:progress:{delivery.event_sequence}",
                run_at=_now() + timedelta(seconds=delay),
            )
    finally:
        session.close()


def _run_delivery_progress(engine, job: ClaimedJob) -> None:
    """Move a delivery one step further along its journey."""
    from rideops.delivery_dispatch import advance_delivery

    delivery_public_id = job.payload.get("delivery_id")
    if not isinstance(delivery_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    session = Session(engine)
    try:
        with session.begin():
            result = advance_delivery(
                session,
                delivery_public_id=delivery_public_id,
                application_id=job.application_id,
                environment=job.environment,
            )
    finally:
        session.close()
    # Every step but the last schedules the next one, so the journey runs to
    # the recipient rather than stalling half way.
    if result not in {"delivered", "idle", "missing"}:
        _schedule_delivery_progress(engine, job, delivery_public_id)
    _complete_job(engine, job)


def _run_retention(engine, job: ClaimedJob) -> None:
    config = _worker_config(engine)
    session = Session(engine)
    try:
        with session.begin():
            run_retention(session, config, environment=job.environment)
    finally:
        session.close()
    _complete_job(engine, job)


def run_retention_for_all_environments(engine) -> list[RetentionResult]:
    """Apply the retention policies to every environment present in the database."""
    config = _worker_config(engine)
    session = Session(engine)
    try:
        environments: set[str] = set()
        for model in (Ride, Event, GuestAction, RequestObservation):
            environments.update(
                session.scalars(select(model.environment).distinct()).all()
            )
        session.rollback()
    finally:
        session.close()
    results: list[RetentionResult] = []
    for environment in sorted(environments):
        session = Session(engine)
        try:
            with session.begin():
                results.extend(run_retention(session, config, environment=environment))
        finally:
            session.close()
    return results


def _worker_config(engine) -> dict[str, Any]:
    """The configuration the worker was started with."""
    from rideops.config import current_config

    return current_config()


def _process_webhook_delivery(engine) -> bool:
    """Claim, perform, and record one webhook delivery."""
    session = Session(engine)
    plan = None
    try:
        with session.begin():
            release_expired_leases(session)
            delivery = claim_due_delivery(session)
            if delivery is None:
                return False
            plan = prepare_attempt(session, delivery)
    finally:
        session.close()
    if plan is None:
        return True

    result = perform_attempt(plan)

    session = Session(engine)
    try:
        with session.begin():
            complete_attempt(session, plan, result)
    finally:
        session.close()
    return True


def run_worker(
    engine,
    *,
    poll_interval: float = 0.5,
    providers: ProviderBundle | None = None,
    retention_interval: float = 3600.0,
) -> None:
    """Run the durable worker until interrupted.

    The worker needs an application context: the configuration that governs
    retries, retention windows, and signing keys is read from it.
    """
    from flask import has_app_context

    if not has_app_context():
        raise RuntimeError("The durable worker requires an application context.")
    last_retention = time.monotonic()
    while True:
        if not process_one(engine, providers):
            time.sleep(poll_interval)
        if retention_interval and (time.monotonic() - last_retention) >= retention_interval:
            try:
                run_retention_for_all_environments(engine)
            except Exception:  # pragma: no cover - retention must not stop the worker
                logger.exception("Retention run failed")
            last_retention = time.monotonic()
