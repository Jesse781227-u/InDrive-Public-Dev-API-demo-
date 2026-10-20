"""Local provider used when no downstream inDrive service is connected.

This adapter keeps the repository's local behaviour: the recommended minimum
bidding fare comes from a configured fare table, routing and ETA are
unavailable, and availability is reported as unconfigured rather than
guessed. It never reports a downstream booking, because there is no downstream
booking system in this mode.
"""

from __future__ import annotations

from typing import Any

from indrive_ops.providers.base import (
    BookingReceipt,
    BookingRequest,
    FareEstimate,
    NotificationReceipt,
    NotificationRequest,
    PricingRequest,
    ProviderUnconfigured,
    RideEstimateResult,
    RouteEstimate,
    ServiceProduct,
)

FARE_SOURCES = {"local_fare_table", "test_fixture"}


def recommended_fare_from_capabilities(
    capabilities: dict[str, Any],
    environment: str,
) -> tuple[int, str]:
    """Read the recommended minimum bidding fare out of a product's capabilities.

    Raises :class:`ProviderUnconfigured` with the ``pricing_unconfigured`` code
    when the product has no usable fare table. The same rule applies whether
    the fare comes from the local table or a downstream fare service.
    """
    fare_table = capabilities.get("fare_table") if isinstance(capabilities, dict) else None
    if not isinstance(fare_table, dict):
        raise ProviderUnconfigured(
            "No recommended fare is available for this product.",
            code="pricing_unconfigured",
        )
    amount = fare_table.get("recommended_minor")
    source = fare_table.get("source")
    if (
        isinstance(amount, bool)
        or not isinstance(amount, int)
        or amount <= 0
        or source not in FARE_SOURCES
    ):
        raise ProviderUnconfigured(
            "The product fare table configuration is invalid.",
            code="pricing_unconfigured",
        )
    if source == "test_fixture" and environment != "test":
        raise ProviderUnconfigured(
            "The product fare table configuration is invalid.",
            code="pricing_unconfigured",
        )
    return amount, source


class LocalPricingProvider:
    """Prices a ride from the product's configured recommended fare."""

    name = "local"

    def estimate_ride(self, request: PricingRequest) -> RideEstimateResult:
        product = request.product
        amount, source = recommended_fare_from_capabilities(
            product.capabilities, product.environment
        )
        return RideEstimateResult(
            fare=FareEstimate(
                recommended_minor=amount,
                currency=product.currency,
                source=source,
                source_version=_fare_table_version(product),
            ),
            route=RouteEstimate(source="unconfigured"),
            availability="unconfigured",
            availability_source="no_dispatch_provider",
            source_version=_fare_table_version(product),
        )


class LocalCatalogueProvider:
    """The local product table is the catalogue while no catalogue is connected."""

    name = "local"

    def list_ride_products(self, environment: str) -> list[ServiceProduct]:
        return []


class LocalBookingProvider:
    """Records that no downstream booking system owns the booking."""

    name = "local"
    is_external = False

    def submit_booking(self, request: BookingRequest) -> BookingReceipt:
        raise ProviderUnconfigured(
            "No downstream booking system is connected; the local record is authoritative.",
            code="booking_provider_unconfigured",
        )

    def fetch_booking(self, reference: str) -> BookingReceipt | None:
        return None

    def cancel_booking(self, reference: str, idempotency_key: str) -> BookingReceipt:
        raise ProviderUnconfigured(
            "No downstream booking system is connected; the local record is authoritative.",
            code="booking_provider_unconfigured",
        )

    def reschedule_booking(
        self,
        reference: str,
        pickup_at,
        idempotency_key: str,
    ) -> BookingReceipt:
        raise ProviderUnconfigured(
            "No downstream booking system is connected; the local record is authoritative.",
            code="booking_provider_unconfigured",
        )


class LocalNotificationProvider:
    """No messaging route is connected in the local environment."""

    name = "local"
    is_external = False

    def send_notification(self, request: NotificationRequest) -> NotificationReceipt:
        raise ProviderUnconfigured(
            "No messaging provider is connected; no message is sent.",
            code="messaging_provider_unconfigured",
        )


def _fare_table_version(product: ServiceProduct) -> str:
    """The version of the configured fare table, so a fare can name its source."""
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
