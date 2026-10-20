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

from bolt_sandbox.booking_sync import (
    change_booking,
    deliver_guest_notification,
    reconcile_booking,
    schedule_reconciliation,
    submit_booking_phased,
)
from bolt_sandbox.db import Event, GuestAction, OutboxJob, RequestObservation, Ride
from bolt_sandbox.providers.registry import ProviderBundle
from bolt_sandbox.ride_states import RideActor, RideMode, RideStatus
from bolt_sandbox.ride_transitions import ride_principal as _ride_principal
from bolt_sandbox.ride_transitions import transition_ride
from bolt_sandbox.repository import schedule_job
from bolt_sandbox.retention import RetentionResult, run_retention
from bolt_sandbox.webhook_service import (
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
    """Use the explicitly supplied adapters, or the ones this deployment uses."""
    if providers is not None:
        return providers
    from flask import current_app, has_app_context

    if has_app_context():
        return current_app.extensions.get("providers")
    return None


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
        if job.job_type == "schedule_flexible_ride":
            _run_ride_job(engine, job)
        elif job.job_type == "expire_flexible_booking":
            _run_ride_job(engine, job)
        elif job.job_type == "submit_ride_booking":
            _run_submit_booking(engine, providers, job)
        elif job.job_type == "reconcile_ride_booking":
            _run_reconcile_booking(engine, providers, job)
        elif job.job_type == "deliver_guest_notification":
            _run_guest_notification(engine, providers, job)
        elif job.job_type in {"cancel_ride_booking", "reschedule_ride_booking"}:
            _run_booking_change(engine, providers, job)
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
                    # The pickup time is now known, so the booking can be
                    # submitted to the owning downstream system.
                    if ride.booking_state == "pending":
                        schedule_job(
                            session,
                            principal=_ride_principal(ride),
                            job_type="submit_ride_booking",
                            payload={
                                "ride_id": ride.public_id,
                                "expected_version": ride.version,
                            },
                            dedupe_key=f"ride:{ride.public_id}:booking-submit",
                        )
            row = session.get(OutboxJob, job.id)
            if row is not None:
                row.status = "completed"
                row.completed_at = _now()
                row.lease_expires_at = None
    finally:
        session.close()


def _run_submit_booking(engine, providers: ProviderBundle | None, job: ClaimedJob) -> None:
    if providers is None or not providers.booking_is_external:
        _dead_letter(engine, job, "booking_provider_unconfigured")
        return
    ride_public_id = job.payload.get("ride_id")
    if not isinstance(ride_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    outcome = submit_booking_phased(
        engine,
        providers,
        ride_public_id=ride_public_id,
        application_id=job.application_id,
        environment=job.environment,
    )
    if outcome.state in {"submitted", "reconciled"}:
        _schedule_next_reconciliation(engine, providers, job, ride_public_id)
        _complete_job(engine, job)
        return
    if outcome.state == "uncertain":
        # Do not retry the submission: the outcome may already exist
        # downstream. Reconcile instead.
        _schedule_next_reconciliation(engine, providers, job, ride_public_id)
        _complete_job(engine, job)
        return
    _retry_job(engine, job, outcome.error_code or "booking_submission_failed")


def _run_reconcile_booking(engine, providers: ProviderBundle | None, job: ClaimedJob) -> None:
    if providers is None or not providers.booking_is_external:
        _dead_letter(engine, job, "booking_provider_unconfigured")
        return
    ride_public_id = job.payload.get("ride_id")
    if not isinstance(ride_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    outcome = reconcile_booking(
        engine,
        providers,
        ride_public_id=ride_public_id,
        application_id=job.application_id,
        environment=job.environment,
    )
    if outcome.state in {"reconciled", "failed"}:
        _complete_job(engine, job)
        return
    _retry_job(engine, job, outcome.error_code or "booking_reconcile_failed")


def _schedule_next_reconciliation(
    engine,
    providers: ProviderBundle,
    job: ClaimedJob,
    ride_public_id: str,
) -> None:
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
            schedule_reconciliation(
                session,
                application_id=ride.application_id,
                environment=ride.environment,
                ride_public_id=ride.public_id,
                run_at=_now() + timedelta(seconds=30),
                generation=ride.schedule_generation,
            )
    finally:
        session.close()


def _run_booking_change(engine, providers: ProviderBundle | None, job: ClaimedJob) -> None:
    if providers is None or not providers.booking_is_external:
        _dead_letter(engine, job, "booking_provider_unconfigured")
        return
    ride_public_id = job.payload.get("ride_id")
    if not isinstance(ride_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    change = "cancel" if job.job_type == "cancel_ride_booking" else "reschedule"
    pickup_at = None
    if change == "reschedule":
        raw = job.payload.get("pickup_at")
        if not isinstance(raw, str):
            _dead_letter(engine, job, "invalid_job_payload")
            return
        pickup_at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    outcome = change_booking(
        engine,
        providers,
        ride_public_id=ride_public_id,
        application_id=job.application_id,
        environment=job.environment,
        change=change,
        pickup_at=pickup_at,
    )
    if outcome in {"succeeded", "missing"}:
        _complete_job(engine, job)
        return
    _retry_job(engine, job, outcome if outcome != "failed" else "booking_change_failed")


def _run_guest_notification(engine, providers: ProviderBundle | None, job: ClaimedJob) -> None:
    if providers is None or not providers.notifications_are_external:
        _dead_letter(engine, job, "messaging_provider_unconfigured")
        return
    ride_public_id = job.payload.get("ride_id")
    notification_public_id = job.payload.get("notification_id")
    if not isinstance(ride_public_id, str) or not isinstance(notification_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    outcome = deliver_guest_notification(
        engine,
        providers,
        ride_public_id=ride_public_id,
        notification_public_id=notification_public_id,
        application_id=job.application_id,
        environment=job.environment,
    )
    if outcome in {"sent", "missing"}:
        _complete_job(engine, job)
        return
    _retry_job(engine, job, "notification_delivery_failed")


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
    from flask import current_app, has_app_context

    if has_app_context():
        return dict(current_app.config)
    return {}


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
