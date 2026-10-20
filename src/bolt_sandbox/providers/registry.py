"""Selection of the downstream provider adapters for a deployment."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from bolt_sandbox.config import ConfigurationError
from bolt_sandbox.db import Product
from bolt_sandbox.providers.base import (
    BookingReceipt,
    BookingRequest,
    FareEstimate,
    PricingRequest,
    ProviderRejected,
    ProviderUnavailable,
    ProviderUnconfigured,
    RideEstimateResult,
    RouteEstimate,
    ServiceProduct,
)
from bolt_sandbox.providers.bolt import BoltRideProvider
from bolt_sandbox.providers.sandbox import (
    SandboxBookingProvider,
    SandboxCatalogueProvider,
    SandboxNotificationProvider,
    SandboxPricingProvider,
)

__all__ = [
    "BookingReceipt",
    "BookingRequest",
    "FareEstimate",
    "PricingRequest",
    "ProviderBundle",
    "ProviderRejected",
    "ProviderUnavailable",
    "ProviderUnconfigured",
    "RideEstimateResult",
    "RouteEstimate",
    "ServiceProduct",
    "build_providers",
    "service_product_from_row",
]


@dataclass(frozen=True)
class ProviderBundle:
    """The adapters a deployment uses for one environment."""

    name: str
    pricing: Any
    catalogue: Any
    booking: Any
    notifications: Any

    @property
    def booking_is_external(self) -> bool:
        """Whether a downstream system owns the booking record."""
        return bool(getattr(self.booking, "is_external", False))

    @property
    def notifications_are_external(self) -> bool:
        """Whether a downstream system owns passenger messaging."""
        return bool(getattr(self.notifications, "is_external", False))


def build_providers(config: Mapping[str, Any]) -> ProviderBundle:
    """Build the adapter bundle for a deployment.

    The selection is explicit. There is no implicit fallback from a Bolt
    adapter to the local sandbox adapter: a deployment that selects the Bolt
    provider without a complete configuration fails to start.
    """
    name = str(config.get("RIDE_PROVIDER", "sandbox"))
    if name == "sandbox":
        return ProviderBundle(
            name="sandbox",
            pricing=SandboxPricingProvider(),
            catalogue=SandboxCatalogueProvider(),
            booking=SandboxBookingProvider(),
            notifications=SandboxNotificationProvider(),
        )
    if name == "bolt":
        base_url = str(config.get("BOLT_API_BASE_URL", "")).strip()
        token = str(config.get("BOLT_API_TOKEN", "")).strip()
        if not base_url or not token:
            raise ConfigurationError(
                "RIDE_PROVIDER=bolt requires BOLT_API_BASE_URL and BOLT_API_TOKEN."
            )
        provider = BoltRideProvider(
            base_url=base_url,
            token=token,
            timeout_seconds=float(config.get("BOLT_API_TIMEOUT_SECONDS", 5)),
            verify_tls=bool(config.get("BOLT_API_VERIFY_TLS", True)),
        )
        return ProviderBundle(
            name="bolt",
            pricing=provider,
            catalogue=provider,
            booking=provider,
            notifications=provider,
        )
    raise ConfigurationError(
        f"RIDE_PROVIDER must be 'sandbox' or 'bolt', not {name!r}."
    )


def service_product_from_row(product: Product) -> ServiceProduct:
    """Project a locally configured product into the provider contract."""
    capabilities = product.capabilities if isinstance(product.capabilities, dict) else {}
    pricebook = capabilities.get("pricebook")
    source_version = "unversioned"
    if isinstance(pricebook, dict):
        version = pricebook.get("version")
        if isinstance(version, str) and version:
            source_version = version
    if source_version == "unversioned":
        version = capabilities.get("pricebook_version")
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
        availability="unconfigured",
        availability_source="no_dispatch_provider",
        source="operator_configured",
        source_version=source_version,
    )
