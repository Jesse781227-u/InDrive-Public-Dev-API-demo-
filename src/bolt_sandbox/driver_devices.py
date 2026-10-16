from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from bolt_sandbox.auth import Principal, credential_digest
from bolt_sandbox.db import (
    Driver,
    DriverDeviceCredential,
    Ride,
    RideDriverAssignment,
    RideTransition,
)
from bolt_sandbox.repository import emit_event
from bolt_sandbox.ride_states import RideActor, RideMode, RideStatus, validate_ride_transition


def enroll_device_for_ride(
    session: Session,
    *,
    ride_public_id: str,
    display_name: str,
    vehicle_description: str,
    device_name: str,
    expires_in_hours: int,
    pepper: str,
) -> str:
    ride = session.scalar(
        select(Ride)
        .where(Ride.public_id == ride_public_id)
        .with_for_update()
    )
    if ride is None:
        raise ValueError("Ride was not found.")
    current = RideStatus(ride.status)
    if current not in {RideStatus.SEARCHING, RideStatus.REQUESTED, RideStatus.SCHEDULED}:
        raise ValueError("A driver device can only be assigned to a pending or searching ride.")
    if session.scalar(
        select(RideDriverAssignment.id).where(RideDriverAssignment.ride_id == ride.id)
    ) is not None:
        raise ValueError("The ride already has an assigned driver.")
    if current != RideStatus.SEARCHING:
        try:
            validate_ride_transition(
                RideMode(ride.booking_mode),
                current,
                RideStatus.SEARCHING,
                RideActor.OPERATOR,
            )
        except ValueError as error:
            raise ValueError("An operator cannot start dispatch from this ride state.") from error
        now = datetime.now(timezone.utc)
        ride.status = RideStatus.SEARCHING.value
        ride.version += 1
        ride.event_sequence += 1
        ride.status_changed_at = now
        ride.updated_at = now
        session.add(
            RideTransition(
                ride_id=ride.id,
                sequence=ride.event_sequence,
                from_status=current.value,
                to_status=ride.status,
                actor=RideActor.OPERATOR.value,
                occurred_at=now,
            )
        )
        emit_event(
            session,
            principal=_ride_principal(ride),
            resource_type="ride",
            resource_id=ride.public_id,
            sequence=ride.event_sequence,
            event_type="ride.searching",
            data={
                "id": ride.public_id,
                "service_type": "ride",
                "status": ride.status,
                "environment": ride.environment,
            },
        )
    validate_ride_transition(
        RideMode(ride.booking_mode),
        RideStatus.SEARCHING,
        RideStatus.DRIVER_ASSIGNED,
        RideActor.OPERATOR,
    )

    driver = Driver(
        application_id=ride.application_id,
        environment=ride.environment,
        display_name=display_name,
        vehicle_summary={"description": vehicle_description} if vehicle_description else {},
        source="operator_provided",
    )
    session.add(driver)
    session.flush()
    assignment = RideDriverAssignment(
        ride_id=ride.id,
        driver_id=driver.id,
        application_id=ride.application_id,
        environment=ride.environment,
    )
    session.add(assignment)
    session.flush()

    public_id = secrets.token_urlsafe(12)
    secret = secrets.token_urlsafe(36)
    now = datetime.now(timezone.utc)
    credential = DriverDeviceCredential(
        public_id=public_id,
        assignment_id=assignment.id,
        application_id=ride.application_id,
        environment=ride.environment,
        device_name=device_name,
        secret_hash=credential_digest(secret, pepper),
        expires_at=now + timedelta(hours=expires_in_hours),
    )
    session.add(credential)
    current = RideStatus(ride.status)
    validate_ride_transition(
        RideMode(ride.booking_mode),
        current,
        RideStatus.DRIVER_ASSIGNED,
        RideActor.OPERATOR,
    )
    ride.status = RideStatus.DRIVER_ASSIGNED.value
    ride.version += 1
    ride.event_sequence += 1
    ride.status_changed_at = now
    ride.updated_at = now
    session.add(
        RideTransition(
            ride_id=ride.id,
            sequence=ride.event_sequence,
            from_status=current.value,
            to_status=ride.status,
            actor=RideActor.OPERATOR.value,
            occurred_at=now,
        )
    )
    emit_event(
        session,
        principal=_ride_principal(ride),
        resource_type="ride",
        resource_id=ride.public_id,
        sequence=ride.event_sequence,
        event_type="ride.driver_assigned",
        data={
            "id": ride.public_id,
            "service_type": "ride",
            "status": ride.status,
            "environment": ride.environment,
        },
    )
    return f"dd_{ride.environment}_{public_id}.{secret}"


def _ride_principal(ride: Ride):
    return Principal(ride.application_id, "", None, ride.environment, frozenset())
