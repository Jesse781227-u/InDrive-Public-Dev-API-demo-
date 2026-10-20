"""The provider seam.

A provider is the thing that answers a contract: what a ride costs, which
products exist, what happens to a booking once it is submitted, and how a
message reaches a passenger.

This product is standalone, so there is exactly one implementation of the
seam: the local simulation in [`simulation`](simulation.md). The seam is kept
because it is where a real integration would go, and because it keeps the
request handlers free of any knowledge about how a contract is answered.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rideops.db import Product
from rideops.providers.base import (
    BookingReceipt,
    BookingRequest,
    DriverOffer,
    FareEstimate,
    NotificationRequest,
    PricingRequest,
    ProviderUnconfigured,
    RideEstimateResult,
    RouteEstimate,
    ServiceProduct,
)


@dataclass(frozen=True)
class ProviderBundle:
    """The adapters a deployment uses."""

    name: str
    pricing: Any
    catalogue: Any
    booking: Any
    notifications: Any

    @property
    def booking_is_external(self) -> bool:
        """Whether a system outside this process owns the booking."""
        return bool(getattr(self.booking, "is_external", False))

    @property
    def notifications_are_external(self) -> bool:
        """Whether a system outside this process owns passenger messaging."""
        return bool(getattr(self.notifications, "is_external", False))


class SimulatedPricingProvider:
    """Prices a ride from the product's configured recommended-fare table."""

    name = "simulated"

    def estimate_ride(self, request: PricingRequest) -> RideEstimateResult:
        from rideops.providers.simulation import recommended_fare_from_capabilities

        amount, source = recommended_fare_from_capabilities(
            request.product.capabilities, request.product.environment
        )
        version = _fare_table_version(request.product)
        return RideEstimateResult(
            fare=FareEstimate(
                recommended_minor=amount,
                currency=request.product.currency,
                source=source,
                source_version=version,
            ),
            route=RouteEstimate(source="unconfigured"),
            availability="available",
            availability_source="local_simulation",
            source_version=version,
        )


class SimulatedCatalogueProvider:
    """The local product table is the catalogue."""

    name = "simulated"

    def list_ride_products(self, environment: str) -> list[ServiceProduct]:
        return []


class SimulatedBookingProvider:
    """Simulates the order system that receives a submitted ride.

    There is no order system outside this process. What the simulation
    provides is the *behaviour* the rest of the product is built against: a
    dispatch that produces driver responses, a counter-offer at a driver's own
    price, and - when a caller asks for it - a dispatch that never confirms so
    the recovery path can be seen.
    """

    name = "simulated"
    is_external = False

    def submit_booking(self, request: BookingRequest) -> BookingReceipt:
        from rideops.providers.simulation import (
            generate_responses,
            simulated_order_id,
        )

        responses = generate_responses(
            seed=request.reference,
            offered_fare_minor=request.offered_fare_minor,
            currency=request.currency,
            recommended_fare_minor=request.recommended_fare_minor,
        )
        offers = [
            DriverOffer(
                external_offer_id=response.external_offer_id,
                driver_label=response.driver_label,
                offered_fare_minor=response.offered_fare_minor,
                currency=response.currency,
                driver_rating=response.driver_rating,
                vehicle_summary={
                    "description": response.vehicle_description,
                    "vehicle_class": response.vehicle_class,
                },
                arrival_estimate_seconds=response.arrival_estimate_seconds,
                distance_meters=response.distance_meters,
            )
            for response in responses
        ]
        return BookingReceipt(
            external_booking_id=simulated_order_id(request.reference),
            status="offered",
            source="local_simulation",
            source_version="simulated",
            provider_status="countered",
            offers=offers,
        )

    def fetch_booking(self, reference: str) -> BookingReceipt | None:
        return None

    def cancel_booking(self, reference: str, idempotency_key: str) -> BookingReceipt:
        raise ProviderUnconfigured(
            "There is no order system outside this process to cancel.",
            code="dispatch_mode_unconfigured",
        )

    def reschedule_booking(self, reference: str, pickup_at, idempotency_key: str) -> BookingReceipt:
        raise ProviderUnconfigured(
            "There is no order system outside this process to reschedule.",
            code="dispatch_mode_unconfigured",
        )


class SimulatedNotificationProvider:
    """Passenger messaging is simulated; no message leaves the process."""

    name = "simulated"
    is_external = False

    def send_notification(self, request: NotificationRequest) -> Any:
        from rideops.providers.base import NotificationReceipt

        return NotificationReceipt(
            external_message_id=f"sim_msg_{abs(hash(request.reference)) % 10**8:08d}",
            status="simulated",
            source="local_simulation",
            source_version="simulated",
        )


def build_providers(config: Any) -> ProviderBundle:
    """Build the adapter bundle for a deployment."""
    return ProviderBundle(
        name="simulated",
        pricing=SimulatedPricingProvider(),
        catalogue=SimulatedCatalogueProvider(),
        booking=SimulatedBookingProvider(),
        notifications=SimulatedNotificationProvider(),
    )


def service_product_from_row(product: Product) -> ServiceProduct:
    """Project a locally configured product into the provider contract."""
    capabilities = product.capabilities if isinstance(product.capabilities, dict) else {}
    fare_table = capabilities.get("fare_table")
    source_version = "unversioned"
    if isinstance(fare_table, dict):
        version = fare_table.get("version")
        if isinstance(version, str) and version:
            source_version = version
    if source_version == "unversioned":
        version = capabilities.get("fare_table_version")
        if isinstance(version, str) and version:
            source_version = version
    return ServiceProduct(
        external_id=product.public_id,
        display_name=product.display_name,
        service_type=product.service_type,
        currency=product.currency,
        timezone_name=product.timezone_name,
        environment=product.environment,
        capabilities=capabilities,
        availability="available",
        availability_source="local_simulation",
        source="operator_configured",
        source_version=source_version,
    )


def _fare_table_version(product: ServiceProduct) -> str:
    capabilities = product.capabilities if isinstance(product.capabilities, dict) else {}
    fare_table = capabilities.get("fare_table")
    if isinstance(fare_table, dict):
        version = fare_table.get("version")
        if isinstance(version, str) and version:
            return version
    version = capabilities.get("fare_table_version")
    if isinstance(version, str) and version:
        return version
    return "unversioned"
