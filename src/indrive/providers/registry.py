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

from indrive.db import Product
from indrive.providers.base import ServiceProduct
from indrive.providers.simulation import (
    SimulatedBookingProvider,
    SimulatedCatalogueProvider,
    SimulatedNotificationProvider,
    SimulatedPricingProvider,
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
    from indrive.providers.simulation import fare_table_version

    source_version = fare_table_version(capabilities)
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

