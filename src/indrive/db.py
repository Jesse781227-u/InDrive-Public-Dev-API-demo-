from __future__ import annotations

import uuid
from datetime import date, datetime, time, timezone
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    LargeBinary,
    Numeric,
    String,
    Text,
    Time,
    text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApiCredential(Base):
    __tablename__ = "api_credentials"
    __table_args__ = (
        UniqueConstraint("environment", "public_id", name="uq_credential_env_public"),
        UniqueConstraint("id", "application_id", "environment", name="uq_credential_tenant"),
        ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("applications.id"), nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    secret_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApplicationEnvironment(Base):
    __tablename__ = "application_environments"
    __table_args__ = (
        CheckConstraint("environment IN ('test', 'live')", name="ck_app_env_environment"),
    )

    application_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("applications.id", ondelete="RESTRICT"), primary_key=True
    )
    environment: Mapped[str] = mapped_column(String(8), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ApplicationScope(Base):
    __tablename__ = "application_scopes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="CASCADE",
        ),
    )

    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    environment: Mapped[str] = mapped_column(String(8), primary_key=True)
    scope: Mapped[str] = mapped_column(String(80), primary_key=True)


class CredentialScope(Base):
    __tablename__ = "credential_scopes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["credential_id", "application_id", "environment"],
            ["api_credentials.id", "api_credentials.application_id", "api_credentials.environment"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["application_id", "environment", "scope"],
            ["application_scopes.application_id", "application_scopes.environment", "application_scopes.scope"],
            ondelete="RESTRICT",
        ),
    )

    credential_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    scope: Mapped[str] = mapped_column(String(80), primary_key=True)


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("environment", "public_id", name="uq_product_env_public"),
        UniqueConstraint("id", "environment", name="uq_product_environment_id"),
        CheckConstraint("service_type IN ('ride', 'delivery')", name="ck_product_service_type"),
        CheckConstraint("environment IN ('test', 'live')", name="ck_product_environment"),
        Index("ix_products_env_type_active", "environment", "service_type", "active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    service_type: Mapped[str] = mapped_column(String(16), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    timezone_name: Mapped[str] = mapped_column(String(80), nullable=False)
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class RideEstimate(Base):
    __tablename__ = "ride_estimates"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_ride_estimate_public"),
        UniqueConstraint("id", "application_id", "environment", name="uq_ride_estimate_tenant"),
        ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["product_id", "environment"],
            ["products.id", "products.environment"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "booking_mode IN ('on_demand', 'scheduled', 'flexible_date')",
            name="ck_ride_estimate_mode",
        ),
        CheckConstraint("recommended_fare_minor > 0", name="ck_ride_estimate_fare"),
        Index("ix_ride_estimates_tenant_created", "application_id", "environment", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("applications.id"), nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("products.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="available", nullable=False)
    booking_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    pickup_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    booked_local_date: Mapped[date | None] = mapped_column(Date)
    timezone_name: Mapped[str | None] = mapped_column(String(80))
    selected_local_time: Mapped[time | None] = mapped_column(Time)
    selected_utc_offset_seconds: Mapped[int | None] = mapped_column(Integer)
    pickup: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    dropoff: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    stops: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    distance_meters: Mapped[int | None] = mapped_column(Integer)
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    recommended_fare_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    fare_source: Mapped[str] = mapped_column(String(32), nullable=False, default="local_fare_table")
    fare_source_version: Mapped[str | None] = mapped_column(String(80))
    routing_source: Mapped[str] = mapped_column(String(32), nullable=False, default="unconfigured")
    routing_source_version: Mapped[str | None] = mapped_column(String(80))
    policy_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeliveryQuote(Base):
    __tablename__ = "delivery_quotes"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_delivery_quote_public"),
        UniqueConstraint("id", "application_id", "environment", name="uq_delivery_quote_tenant"),
        ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["product_id", "environment"],
            ["products.id", "products.environment"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("recommended_fare_minor > 0", name="ck_delivery_quote_fare"),
        Index("ix_delivery_quotes_tenant_created", "application_id", "environment", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("applications.id"), nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("products.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="available", nullable=False)
    pickup: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    dropoff: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    stops: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    package: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    distance_meters: Mapped[int | None] = mapped_column(Integer)
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    recommended_fare_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    fare_source: Mapped[str] = mapped_column(String(32), nullable=False, default="local_fare_table")
    fare_source_version: Mapped[str | None] = mapped_column(String(80))
    routing_source: Mapped[str] = mapped_column(String(32), nullable=False, default="unconfigured")
    routing_source_version: Mapped[str | None] = mapped_column(String(80))
    policy_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Ride(Base):
    __tablename__ = "rides"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_ride_public"),
        UniqueConstraint("estimate_id", name="uq_ride_estimate"),
        UniqueConstraint("id", "application_id", "environment", name="uq_ride_tenant"),
        ForeignKeyConstraint(
            ["estimate_id", "application_id", "environment"],
            ["ride_estimates.id", "ride_estimates.application_id", "ride_estimates.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["product_id", "environment"],
            ["products.id", "products.environment"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "booking_mode IN ('on_demand', 'scheduled', 'flexible_date')",
            name="ck_ride_mode",
        ),
        CheckConstraint(
            "(booking_mode = 'on_demand' AND status IN "
            "('REQUESTED', 'OFFERED', 'COUNTERED', 'SEARCHING', 'DRIVER_ASSIGNED', "
            "'DRIVER_ARRIVING', 'DRIVER_ARRIVED', 'TRIP_STARTED', 'COMPLETED', 'CANCELLED', "
            "'NO_DRIVERS_AVAILABLE', 'FAILED')) OR "
            "(booking_mode = 'scheduled' AND status IN "
            "('SCHEDULED', 'DISPATCH_WINDOW_OPEN', 'OFFERED', 'COUNTERED', 'SEARCHING', "
            "'DRIVER_ASSIGNED', 'DRIVER_ARRIVING', 'DRIVER_ARRIVED', 'TRIP_STARTED', "
            "'COMPLETED', 'CANCELLED', 'NO_DRIVERS_AVAILABLE', 'FAILED')) OR "
            "(booking_mode = 'flexible_date' AND status IN "
            "('FLEXIBLE_BOOKING_OPEN', 'FLEXIBLE_TIME_SELECTED', 'SCHEDULED', "
            "'DISPATCH_WINDOW_OPEN', 'OFFERED', 'COUNTERED', 'SEARCHING', "
            "'DRIVER_ASSIGNED', 'DRIVER_ARRIVING', 'DRIVER_ARRIVED', 'TRIP_STARTED', "
            "'COMPLETED', 'CANCELLED', 'EXPIRED', 'NO_DRIVERS_AVAILABLE', 'FAILED'))",
            name="ck_ride_mode_status",
        ),
        CheckConstraint("recommended_fare_minor > 0", name="ck_ride_fare"),
        CheckConstraint("offered_fare_minor >= recommended_fare_minor", name="ck_ride_offered_fare"),
        Index("ix_rides_tenant_created", "application_id", "environment", "created_at"),
        Index("ix_rides_tenant_status", "application_id", "environment", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("applications.id"), nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    estimate_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ride_estimates.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("products.id"), nullable=False)
    booking_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    event_sequence: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    schedule_generation: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), nullable=False
    )
    requester: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    passenger: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    passenger_phone_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    pickup: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    dropoff: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    stops: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    driver_note: Mapped[str | None] = mapped_column(Text)
    expense_note: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict, nullable=False)
    pickup_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    booked_local_date: Mapped[date | None] = mapped_column(Date)
    timezone_name: Mapped[str | None] = mapped_column(String(80))
    booking_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recommended_fare_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    offered_fare_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    agreed_fare_minor: Mapped[int | None] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    fare_source: Mapped[str] = mapped_column(String(32), nullable=False, default="local_fare_table")
    fare_source_version: Mapped[str | None] = mapped_column(String(80))
    routing_source: Mapped[str] = mapped_column(String(32), nullable=False, default="unconfigured")
    routing_source_version: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    status_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Downstream booking reconciliation. "local" means no downstream system owns
    # the booking and the local record is authoritative. "pending" means the
    # booking was accepted locally and still has to be submitted downstream.
    # "uncertain" means the submission may or may not have been committed and
    # must be reconciled before another booking is attempted.
    dispatch_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="sandbox", server_default=text("'sandbox'")
    )
    dispatch_state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="local", server_default=text("'local'")
    )
    dispatch_order_id: Mapped[str | None] = mapped_column(String(128))
    dispatch_error_code: Mapped[str | None] = mapped_column(String(80))
    dispatch_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatch_attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    dispatch_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Driver(Base):
    __tablename__ = "drivers"
    __table_args__ = (
        UniqueConstraint("id", "application_id", "environment"),
        ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "source IN ('operator_provided', 'simulation', 'test_fixture')",
            name="ck_driver_source",
        ),
        Index("ix_drivers_tenant", "application_id", "environment"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    vehicle_summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    source: Mapped[str] = mapped_column(
        String(24), nullable=False, default="operator_provided", server_default=text("'operator_provided'")
    )
    is_test_fixture: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)


class RideOffer(Base):
    """A driver's response to a rider's fare offer.

    inDrive's fare model is peer to peer: the rider proposes a fare and
    drivers accept it, counter it, or decline. A counter-offer is a distinct
    priced response from a distinct driver, so it is a first-class record
    rather than a field on the ride.
    """

    __tablename__ = "ride_offers"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_ride_offer_public"),
        UniqueConstraint("ride_id", "external_offer_id", name="uq_ride_offer_external"),
        UniqueConstraint("id", "application_id", "environment", name="uq_ride_offer_tenant"),
        ForeignKeyConstraint(
            ["ride_id", "application_id", "environment"],
            ["rides.id", "rides.application_id", "rides.environment"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'declined', 'expired')",
            name="ck_ride_offer_status",
        ),
        CheckConstraint("offered_fare_minor > 0", name="ck_ride_offer_fare"),
        Index("ix_ride_offers_ride", "ride_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ride_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    external_offer_id: Mapped[str] = mapped_column(String(128), nullable=False)
    driver_label: Mapped[str] = mapped_column(String(80), nullable=False)
    driver_rating: Mapped[float | None] = mapped_column(Numeric(3, 2))
    vehicle_summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    offered_fare_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    arrival_estimate_seconds: Mapped[int | None] = mapped_column(Integer)
    distance_meters: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="indrive")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class RideDriverAssignment(Base):
    __tablename__ = "ride_driver_assignments"
    __table_args__ = (
        UniqueConstraint("ride_id", name="uq_ride_driver_assignment"),
        UniqueConstraint("id", "application_id", "environment", name="uq_ride_driver_assignment_tenant"),
        UniqueConstraint("id", "ride_id", "application_id", "environment", name="uq_ride_driver_assignment_ride_tenant"),
        ForeignKeyConstraint(
            ["ride_id", "application_id", "environment"],
            ["rides.id", "rides.application_id", "rides.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["driver_id", "application_id", "environment"],
            ["drivers.id", "drivers.application_id", "drivers.environment"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ride_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    driver_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DriverDeviceCredential(Base):
    __tablename__ = "driver_device_credentials"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_driver_device_credential_public"),
        UniqueConstraint("assignment_id", name="uq_driver_device_credential_assignment"),
        UniqueConstraint("id", "application_id", "environment", name="uq_driver_device_credential_tenant"),
        UniqueConstraint("id", "assignment_id", "application_id", "environment", name="uq_driver_device_credential_assignment_tenant"),
        ForeignKeyConstraint(
            ["assignment_id", "application_id", "environment"],
            ["ride_driver_assignments.id", "ride_driver_assignments.application_id", "ride_driver_assignments.environment"],
            ondelete="RESTRICT",
        ),
        Index("ix_driver_device_credentials_tenant", "application_id", "environment"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    assignment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    device_name: Mapped[str] = mapped_column(String(80), nullable=False)
    secret_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class RideLocationUpdate(Base):
    __tablename__ = "ride_location_updates"
    __table_args__ = (
        UniqueConstraint("device_credential_id", "update_id", name="uq_ride_location_device_update"),
        ForeignKeyConstraint(
            ["ride_id", "application_id", "environment"],
            ["rides.id", "rides.application_id", "rides.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["assignment_id", "ride_id", "application_id", "environment"],
            ["ride_driver_assignments.id", "ride_driver_assignments.ride_id", "ride_driver_assignments.application_id", "ride_driver_assignments.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["device_credential_id", "assignment_id", "application_id", "environment"],
            ["driver_device_credentials.id", "driver_device_credentials.assignment_id", "driver_device_credentials.application_id", "driver_device_credentials.environment"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("latitude >= -90 AND latitude <= 90", name="ck_ride_location_update_latitude"),
        CheckConstraint("longitude >= -180 AND longitude <= 180", name="ck_ride_location_update_longitude"),
        CheckConstraint("accuracy_meters > 0 AND accuracy_meters <= 500", name="ck_ride_location_update_accuracy"),
        CheckConstraint("source = 'driver_device_reported'", name="ck_ride_location_update_source"),
        Index(
            "ix_ride_location_updates_latest",
            "ride_id",
            "application_id",
            "environment",
            "observed_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    update_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    ride_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    assignment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    device_credential_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    latitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    longitude: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    accuracy_meters: Mapped[float] = mapped_column(Numeric(7, 2), nullable=False)
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="driver_device_reported", server_default=text("'driver_device_reported'")
    )
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class RideDriverStatusUpdate(Base):
    __tablename__ = "ride_driver_status_updates"
    __table_args__ = (
        UniqueConstraint("device_credential_id", "update_id", name="uq_driver_status_update_retry"),
        ForeignKeyConstraint(
            ["ride_id", "application_id", "environment"],
            ["rides.id", "rides.application_id", "rides.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["device_credential_id", "assignment_id", "application_id", "environment"],
            ["driver_device_credentials.id", "driver_device_credentials.assignment_id", "driver_device_credentials.application_id", "driver_device_credentials.environment"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    update_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    ride_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    assignment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    device_credential_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    target_status: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Delivery(Base):
    __tablename__ = "deliveries"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_delivery_public"),
        UniqueConstraint("quote_id", name="uq_delivery_quote"),
        UniqueConstraint("id", "application_id", "environment", name="uq_delivery_tenant"),
        ForeignKeyConstraint(
            ["quote_id", "application_id", "environment"],
            ["delivery_quotes.id", "delivery_quotes.application_id", "delivery_quotes.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["product_id", "environment"],
            ["products.id", "products.environment"],
            ondelete="RESTRICT",
        ),
        Index("ix_deliveries_tenant_created", "application_id", "environment", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("applications.id"), nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    quote_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("delivery_quotes.id"), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("products.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="REQUESTED", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    event_sequence: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    requester: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    sender: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    sender_phone_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    recipient: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    recipient_phone_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    pickup: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    dropoff: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    stops: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    package: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    pickup_note: Mapped[str | None] = mapped_column(Text)
    dropoff_note: Mapped[str | None] = mapped_column(Text)
    recommended_fare_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    offered_fare_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    agreed_fare_minor: Mapped[int | None] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    fare_source: Mapped[str] = mapped_column(String(32), nullable=False, default="local_fare_table")
    fare_source_version: Mapped[str | None] = mapped_column(String(80))
    routing_source: Mapped[str] = mapped_column(String(32), nullable=False, default="unconfigured")
    routing_source_version: Mapped[str | None] = mapped_column(String(80))
    dispatch_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="simulated", server_default=text("'simulated'")
    )
    dispatch_state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default=text("'pending'")
    )
    dispatch_order_id: Mapped[str | None] = mapped_column(String(128))
    dispatch_error_code: Mapped[str | None] = mapped_column(String(80))
    dispatch_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    status_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeliveryCourier(Base):
    """A courier who can take a delivery.

    The requester chooses among the couriers who respond, by price, rating,
    and arrival time - the same way they choose a driver.
    """

    __tablename__ = "delivery_couriers"
    __table_args__ = (
        UniqueConstraint("id", "application_id", "environment", name="uq_delivery_courier_tenant"),
        CheckConstraint(
            "source IN ('operator_provided', 'simulation', 'test_fixture')",
            name="ck_delivery_courier_source",
        ),
        Index("ix_delivery_couriers_tenant", "application_id", "environment"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    rating: Mapped[float | None] = mapped_column(Numeric(3, 2))
    vehicle_summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    source: Mapped[str] = mapped_column(
        String(24), nullable=False, default="simulation", server_default=text("'simulation'")
    )


class DeliveryOffer(Base):
    """A courier's response to a delivery's fare offer.

    A courier accepts the offered price or proposes a different one. The
    response that is accepted is the one whose price becomes the agreed fare.
    """

    __tablename__ = "delivery_offers"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_delivery_offer_public"),
        UniqueConstraint("delivery_id", "external_offer_id", name="uq_delivery_offer_external"),
        UniqueConstraint("id", "application_id", "environment", name="uq_delivery_offer_tenant"),
        ForeignKeyConstraint(
            ["delivery_id", "application_id", "environment"],
            ["deliveries.id", "deliveries.application_id", "deliveries.environment"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'declined', 'expired')",
            name="ck_delivery_offer_status",
        ),
        CheckConstraint("offered_fare_minor > 0", name="ck_delivery_offer_fare"),
        Index("ix_delivery_offers_delivery", "delivery_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    delivery_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    external_offer_id: Mapped[str] = mapped_column(String(128), nullable=False)
    courier_label: Mapped[str] = mapped_column(String(80), nullable=False)
    courier_rating: Mapped[float | None] = mapped_column(Numeric(3, 2))
    vehicle_summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    offered_fare_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    arrival_estimate_seconds: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="simulated")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class DeliveryCourierAssignment(Base):
    """The courier carrying a delivery.

    A courier may carry more than one delivery, so the assignment is unique
    per delivery rather than per courier.
    """

    __tablename__ = "delivery_courier_assignments"
    __table_args__ = (
        UniqueConstraint("delivery_id", name="uq_delivery_courier_assignment"),
        ForeignKeyConstraint(
            ["delivery_id", "application_id", "environment"],
            ["deliveries.id", "deliveries.application_id", "deliveries.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["courier_id", "application_id", "environment"],
            ["delivery_couriers.id", "delivery_couriers.application_id", "delivery_couriers.environment"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    delivery_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    courier_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GuestAction(Base):
    __tablename__ = "guest_actions"
    __table_args__ = (
        UniqueConstraint("notification_public_id", name="uq_guest_notification_public"),
        UniqueConstraint("token_hash", name="uq_guest_token_hash"),
        ForeignKeyConstraint(
            ["ride_id", "application_id", "environment"],
            ["rides.id", "rides.application_id", "rides.environment"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ride_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("rides.id", ondelete="RESTRICT"), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    notification_public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    token_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_generation: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), nullable=False
    )
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notification_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="not_sent", server_default=text("'not_sent'")
    )
    notification_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notification_error_code: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RideTransition(Base):
    __tablename__ = "ride_transitions"
    __table_args__ = (UniqueConstraint("ride_id", "sequence", name="uq_ride_transition_sequence"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    ride_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("rides.id", ondelete="RESTRICT"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DeliveryTransition(Base):
    __tablename__ = "delivery_transitions"
    __table_args__ = (
        UniqueConstraint("delivery_id", "sequence", name="uq_delivery_transition_sequence"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    delivery_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("deliveries.id", ondelete="RESTRICT"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("resource_type", "resource_id", "sequence", name="uq_event_resource_sequence"),
        ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
        Index("ix_events_tenant_created", "application_id", "environment", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(16), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    api_version: Mapped[str] = mapped_column(String(8), nullable=False, default="v1")
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    body_bytes: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutboxJob(Base):
    __tablename__ = "outbox_jobs"
    __table_args__ = (
        Index("ix_outbox_ready", "status", "run_at"),
        UniqueConstraint("dedupe_key", name="uq_outbox_dedupe"),
        ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(180), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint(
            "application_id",
            "environment",
            "route",
            "key",
            name="uq_idempotency_tenant_route_key",
        ),
        ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
        Index("ix_idempotency_expiry", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    route: Mapped[str] = mapped_column(String(120), nullable=False)
    key: Mapped[str] = mapped_column(String(200), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    response_secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RequestObservation(Base):
    __tablename__ = "request_observations"
    __table_args__ = (
        Index("ix_request_observations_time", "occurred_at"),
        Index("ix_request_observations_dimensions", "environment", "source", "occurred_at"),
        Index("ix_request_observations_application_time", "application_id", "occurred_at"),
        CheckConstraint("environment IN ('test', 'live')", name="ck_request_observation_environment"),
        CheckConstraint("source IN ('application', 'driver_device', 'public', 'unknown')", name="ck_request_observation_source"),
        CheckConstraint("status_code BETWEEN 100 AND 599", name="ck_request_observation_status"),
        CheckConstraint("latency_ms >= 0", name="ck_request_observation_latency"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("applications.id", ondelete="SET NULL"))
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False)
    route: Mapped[str] = mapped_column(String(120), nullable=False)
    method: Mapped[str] = mapped_column(String(8), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    latency_ms: Mapped[float] = mapped_column(Numeric(12, 3), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class DeveloperSignupIdempotency(Base):
    """Encrypted response for retry-safe public sandbox registration."""

    __tablename__ = "developer_signup_idempotency"
    __table_args__ = (
        UniqueConstraint("source_digest", "key_digest", name="uq_developer_signup_source_key"),
        Index("ix_developer_signup_expiry", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    key_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WebhookEndpoint(Base):
    __tablename__ = "webhook_endpoints"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_webhook_endpoint_public"),
        UniqueConstraint("id", "application_id", "environment", name="uq_webhook_endpoint_tenant"),
        ForeignKeyConstraint(
            ["application_id", "environment"],
            ["application_environments.application_id", "application_environments.environment"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("environment IN ('test', 'live')", name="ck_webhook_endpoint_environment"),
        Index("ix_webhook_endpoints_tenant", "application_id", "environment"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    url: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str | None] = mapped_column(String(160))
    event_types: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class WebhookSecretVersion(Base):
    __tablename__ = "webhook_secret_versions"
    __table_args__ = (
        UniqueConstraint("endpoint_id", "version", name="uq_webhook_secret_version"),
        UniqueConstraint("id", "application_id", "environment", name="uq_webhook_secret_tenant"),
        ForeignKeyConstraint(
            ["endpoint_id", "application_id", "environment"],
            ["webhook_endpoints.id", "webhook_endpoints.application_id", "webhook_endpoints.environment"],
            ondelete="CASCADE",
        ),
        CheckConstraint("version > 0", name="ck_webhook_secret_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    endpoint_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    secret_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    accept_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_webhook_delivery_public"),
        UniqueConstraint("endpoint_id", "event_id", name="uq_webhook_delivery_endpoint_event"),
        UniqueConstraint("id", "application_id", "environment", name="uq_webhook_delivery_tenant"),
        ForeignKeyConstraint(
            ["endpoint_id", "application_id", "environment"],
            ["webhook_endpoints.id", "webhook_endpoints.application_id", "webhook_endpoints.environment"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "status IN ('pending', 'in_progress', 'succeeded', 'dead_lettered', 'cancelled')",
            name="ck_webhook_delivery_status",
        ),
        Index("ix_webhook_deliveries_due", "status", "next_attempt_at"),
        Index("ix_webhook_deliveries_ordering", "endpoint_id", "resource_id", "sequence"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    endpoint_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    first_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dead_lettered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    secret_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_http_status: Mapped[int | None] = mapped_column(Integer)
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    response_excerpt: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class WebhookDeliveryAttempt(Base):
    __tablename__ = "webhook_delivery_attempts"
    __table_args__ = (
        UniqueConstraint("delivery_id", "attempt_number", name="uq_webhook_attempt_number"),
        ForeignKeyConstraint(
            ["delivery_id"],
            ["webhook_deliveries.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("attempt_number > 0", name="ck_webhook_attempt_number"),
        CheckConstraint(
            "outcome IN ('in_progress', 'succeeded', 'http_error', 'timeout', 'connection_error', 'invalid_response')",
            name="ck_webhook_attempt_outcome",
        ),
        Index("ix_webhook_attempts_delivery", "delivery_id", "attempt_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    delivery_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str] = mapped_column(String(24), nullable=False, default="in_progress")
    http_status: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    response_excerpt: Mapped[str | None] = mapped_column(String(512))
    error_code: Mapped[str | None] = mapped_column(String(80))
    secret_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class SimulationSettings(Base):
    """The simulation's timings, editable at runtime.

    The simulation is a product feature, not only a deployment setting: an
    operator watching a demo needs to slow the negotiation down or speed it
    up without restarting anything.
    """

    __tablename__ = "simulation_settings"
    __table_args__ = (
        CheckConstraint("dispatch_delay_seconds >= 0", name="ck_simulation_dispatch_delay"),
        CheckConstraint("offer_window_seconds >= 0", name="ck_simulation_offer_window"),
        CheckConstraint("progress_delay_seconds >= 0", name="ck_simulation_progress_delay"),
        CheckConstraint("driver_response_count > 0", name="ck_simulation_driver_count"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    dispatch_delay_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    offer_window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    progress_delay_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    driver_response_count: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class RetentionAuditRecord(Base):
    __tablename__ = "retention_audit_records"
    __table_args__ = (
        CheckConstraint(
            "action IN ('purge', 'redact', 'skip')",
            name="ck_retention_audit_action",
        ),
        Index("ix_retention_audit_run", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    policy: Mapped[str] = mapped_column(String(64), nullable=False)
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False)
    affected_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class DispatchCallOutcome(Base):
    """One row per downstream call, for reconciliation and failure metrics."""

    __tablename__ = "dispatch_call_outcomes"
    __table_args__ = (
        UniqueConstraint("idempotency_key", "attempt", name="uq_dispatch_call_idempotency"),
        Index("ix_dispatch_calls_resource", "resource_id", "created_at"),
        Index("ix_dispatch_calls_status", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(64))
    environment: Mapped[str] = mapped_column(String(8), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(80))
    external_booking_id: Mapped[str | None] = mapped_column(String(128))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


def create_schema(engine) -> None:
    Base.metadata.create_all(engine)
