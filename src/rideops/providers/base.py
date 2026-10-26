"""Contracts for the downstream services this API depends on.

Every downstream system is reached through a provider adapter. The API never
calls inDrive directly from a request handler: request handlers resolve a
*contract*, and the worker resolves the contract through an adapter.

The contracts below are the seam that the approved inDrive integration will
occupy. The field names are this repository's own proposal; they are not an
approved inDrive API contract and must be replaced with the field-level contract
agreed in `docs/indrive-integration-contract.md` before any live traffic is
served.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from rideops.errors import ApiError

PROVIDER_CONTRACT_VERSION = "0.1-draft"


class ProviderError(Exception):
    """Base class for downstream failures with an explicit caller-facing code."""

    code = "provider_error"
    status = 503
    retryable = False
    uncertain = False

    def __init__(self, message: str, *, code: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status

    def to_api_error(self) -> ApiError:
        return ApiError(self.status, self.code, str(self))


class ProviderUnconfigured(ProviderError):
    """No downstream system is configured for this operation."""

    code = "provider_unconfigured"
    status = 503


class ProviderUnavailable(ProviderError):
    """The downstream system could not be reached or refused the request."""

    code = "provider_unavailable"
    status = 503
    retryable = True


class ProviderRejected(ProviderError):
    """The downstream system understood the request and refused it."""

    code = "provider_rejected"
    status = 422
    retryable = False


class ProviderOutcomeUncertain(ProviderError):
    """The request may or may not have been processed downstream.

    The caller must reconcile with the downstream system before creating
    another booking. Retrying blindly risks a duplicate ride.
    """

    code = "provider_outcome_uncertain"
    status = 503
    retryable = True
    uncertain = True


@dataclass(frozen=True)
class ServiceProduct:
    """A ride product that the downstream catalogue actually offers."""

    external_id: str
    display_name: str
    service_type: str
    currency: str
    timezone_name: str
    environment: str = "test"
    capabilities: dict[str, Any] = field(default_factory=dict)
    availability: str = "unavailable"
    availability_source: str = "unconfigured"
    source: str = "unconfigured"
    source_version: str = "unknown"


@dataclass(frozen=True)
class FareEstimate:
    """The recommended minimum bidding fare for a route.

    inDrive's fare model is peer to peer: the platform publishes a recommended
    minimum fare and the passenger proposes what to pay. There is no fixed price
    and therefore no price range - the passenger may offer the recommended
    amount or more.
    """

    recommended_minor: int
    currency: str
    source: str
    source_version: str


@dataclass(frozen=True)
class DriverOffer:
    """A driver's response to a passenger's fare offer.

    A driver may accept the passenger's fare, propose a different one, or
    decline. A proposal is a distinct priced response from a distinct driver,
    so it is carried as its own record.
    """

    external_offer_id: str
    driver_label: str
    offered_fare_minor: int
    currency: str
    driver_rating: float | None = None
    vehicle_summary: dict[str, Any] = field(default_factory=dict)
    arrival_estimate_seconds: int | None = None
    distance_meters: int | None = None


@dataclass(frozen=True)
class RouteEstimate:
    distance_meters: int | None = None
    duration_seconds: int | None = None
    source: str = "unconfigured"
    source_version: str = "unknown"


@dataclass(frozen=True)
class RideEstimateResult:
    """The result of asking the pricing source for a ride estimate."""

    fare: FareEstimate
    route: RouteEstimate
    availability: str
    availability_source: str
    source_version: str = "unknown"


@dataclass(frozen=True)
class BookingRequest:
    """A ride booking submitted to the owning booking system."""

    reference: str
    idempotency_key: str
    product_external_id: str
    booking_mode: str
    offered_fare_minor: int
    recommended_fare_minor: int
    currency: str
    pickup: dict[str, Any]
    dropoff: dict[str, Any]
    stops: list[dict[str, Any]]
    pickup_at: datetime | None
    booked_local_date: str | None
    timezone_name: str | None
    requester: dict[str, Any]
    passenger: dict[str, Any]
    driver_note: str | None = None
    expense_note: str | None = None
    directives: dict[str, Any] = field(default_factory=dict)
    simulation_settings: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class BookingReceipt:
    """The downstream system's answer to a booking submission."""

    external_booking_id: str
    status: str
    source: str
    source_version: str = "unknown"
    provider_status: str = ""
    driver: dict[str, Any] | None = None
    received_at: datetime | None = None
    offers: list[DriverOffer] = field(default_factory=list)
    agreed_fare_minor: int | None = None


@runtime_checkable
class RideCatalogueProvider(Protocol):
    def list_ride_products(self, environment: str) -> list[ServiceProduct]: ...


@runtime_checkable
class RidePricingProvider(Protocol):
    def estimate_ride(self, request: "PricingRequest") -> RideEstimateResult: ...


@runtime_checkable
class RideBookingProvider(Protocol):
    def submit_booking(self, request: BookingRequest) -> BookingReceipt: ...

    def fetch_booking(self, reference: str) -> BookingReceipt | None: ...

    def cancel_booking(self, reference: str, idempotency_key: str) -> BookingReceipt: ...

    def reschedule_booking(
        self,
        reference: str,
        pickup_at: datetime,
        idempotency_key: str,
    ) -> BookingReceipt: ...


@dataclass(frozen=True)
class NotificationRequest:
    """A message to a passenger or guest about a booking."""

    reference: str
    channel: str
    template_key: str
    recipient_phone: str
    locale: str | None = None
    variables: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NotificationReceipt:
    external_message_id: str
    status: str
    source: str
    source_version: str = "unknown"


@runtime_checkable
class NotificationProvider(Protocol):
    def send_notification(self, request: NotificationRequest) -> NotificationReceipt: ...


@dataclass(frozen=True)
class PricingRequest:
    product: ServiceProduct
    booking_mode: str
    pickup: dict[str, Any]
    dropoff: dict[str, Any]
    stops: list[dict[str, Any]]
    pickup_at: datetime | None
    booked_local_date: str | None
    timezone_name: str | None
