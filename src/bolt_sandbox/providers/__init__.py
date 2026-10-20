"""Downstream service adapters.

The API never calls a downstream system directly. Request handlers resolve a
contract through the pricing/catalogue adapters; the durable worker resolves
the booking contract through the booking adapter. This keeps every downstream
call retry-safe and outside database transactions.
"""

from bolt_sandbox.providers.base import (
    BookingReceipt,
    BookingRequest,
    FareEstimate,
    PricingRequest,
    ProviderError,
    ProviderOutcomeUncertain,
    ProviderRejected,
    ProviderUnavailable,
    ProviderUnconfigured,
    RideEstimateResult,
    RouteEstimate,
    ServiceProduct,
)
from bolt_sandbox.providers.registry import (
    ProviderBundle,
    build_providers,
    service_product_from_row,
)

__all__ = [
    "BookingReceipt",
    "BookingRequest",
    "FareEstimate",
    "PricingRequest",
    "ProviderBundle",
    "ProviderError",
    "ProviderOutcomeUncertain",
    "ProviderRejected",
    "ProviderUnavailable",
    "ProviderUnconfigured",
    "RideEstimateResult",
    "RouteEstimate",
    "ServiceProduct",
    "build_providers",
    "service_product_from_row",
]
