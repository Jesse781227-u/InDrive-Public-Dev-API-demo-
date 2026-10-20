"""Local provider used when no downstream Bolt service is connected.

This adapter keeps the repository's operator-configured behaviour: prices come
from the product's configured pricebook, routing and ETA are unavailable, and
availability is reported as unconfigured rather than guessed. It never reports
a downstream booking, because there is no downstream booking system in this
mode.
"""

from __future__ import annotations

from typing import Any

from bolt_sandbox.providers.base import (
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

SOURCES = {"operator_configured", "test_fixture"}


def pricebook_from_capabilities(
    capabilities: dict[str, Any],
    environment: str,
) -> tuple[int, int, str]:
    """Read the operator-configured pricebook out of a product's capabilities.

    Raises :class:`ProviderUnconfigured` with the ``pricing_unconfigured`` code
    when the product has no usable pricebook. The same rule applies whether
    the price comes from the local pricebook or a downstream pricing service.
    """
    pricebook = capabilities.get("pricebook") if isinstance(capabilities, dict) else None
    if not isinstance(pricebook, dict):
        raise ProviderUnconfigured(
            "No operator-configured pricebook is available for this product.",
            code="pricing_unconfigured",
        )
    minimum = pricebook.get("minimum_minor")
    maximum = pricebook.get("maximum_minor")
    source = pricebook.get("source")
    if (
        isinstance(minimum, bool)
        or not isinstance(minimum, int)
        or isinstance(maximum, bool)
        or not isinstance(maximum, int)
        or minimum < 0
        or maximum < minimum
        or source not in SOURCES
    ):
        raise ProviderUnconfigured(
            "The product pricebook configuration is invalid.",
            code="pricing_unconfigured",
        )
    if source == "test_fixture" and environment != "test":
        raise ProviderUnconfigured(
            "The product pricebook configuration is invalid.",
            code="pricing_unconfigured",
        )
    return minimum, maximum, source


class SandboxPricingProvider:
    """Prices a ride from the product's operator-configured pricebook."""

    name = "sandbox"

    def estimate_ride(self, request: PricingRequest) -> RideEstimateResult:
        product = request.product
        minimum, maximum, source = pricebook_from_capabilities(
            product.capabilities, product.environment
        )
        return RideEstimateResult(
            fare=_fare(minimum, maximum, product.currency, source, _pricebook_version(product)),
            route=RouteEstimate(source="unconfigured"),
            availability="unconfigured",
            availability_source="no_dispatch_provider",
            source_version=_pricebook_version(product),
        )


class SandboxCatalogueProvider:
    """The local product table is the catalogue while no catalogue is connected."""

    name = "sandbox"

    def list_ride_products(self, environment: str) -> list[ServiceProduct]:
        return []


class SandboxBookingProvider:
    """Records that no downstream booking system owns the booking."""

    name = "sandbox"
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


class SandboxNotificationProvider:
    """No messaging route is connected in the local environment."""

    name = "sandbox"
    is_external = False

    def send_notification(self, request: NotificationRequest) -> NotificationReceipt:
        raise ProviderUnconfigured(
            "No messaging provider is connected; no message is sent.",
            code="messaging_provider_unconfigured",
        )


def _fare(minimum: int, maximum: int, currency: str, source: str, version: str) -> FareEstimate:
    return FareEstimate(
        minimum_minor=minimum,
        maximum_minor=maximum,
        currency=currency,
        source=source,
        source_version=version,
    )


def _pricebook_version(product: ServiceProduct) -> str:
    """The version of the configured pricebook, so a price can name its source."""
    capabilities = product.capabilities if isinstance(product.capabilities, dict) else {}
    pricebook = capabilities.get("pricebook")
    if isinstance(pricebook, dict):
        version = pricebook.get("version")
        if isinstance(version, str) and version:
            return version
    version = capabilities.get("pricebook_version")
    if isinstance(version, str) and version:
        return version
    return "unversioned"
