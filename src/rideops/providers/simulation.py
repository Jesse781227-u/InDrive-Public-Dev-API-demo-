"""The local ride simulation.

This product is standalone. Rides, driver responses, and ride progress are
produced here, in this process, by a simulation - not by a ride-hailing
platform, a dispatch engine, or any other outside system. The console shows
every one of them, and the API labels every one of them as simulated.

The simulation is deterministic given a ride's identifier and its inputs, so a
scenario can be reproduced exactly, and so a test can assert on it.

The peer-to-peer fare model is the point. A ride does not get a driver
assigned because a dispatcher found one; it gets one because a driver saw the
requester's offer and either accepted it or proposed a different price, and
the requester chose. The simulation reproduces that:

* the requester proposes a fare;
* the platform publishes a **recommended minimum** for the route, and the
  requester's offer may not be below it;
* simulated drivers respond with **counter-offers** at their own prices;
* the requester accepts one, or makes a new offer, or lets the negotiation
  lapse and a driver accept the original offer;
* only then does the ride move on to a driver and start progressing.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import Any

from rideops.providers.base import (
    BookingReceipt,
    BookingRequest,
    DriverOffer,
    FareEstimate,
    NotificationRequest,
    PricingRequest,
    ProviderOutcomeUncertain,
    ProviderUnconfigured,
    RideEstimateResult,
    RouteEstimate,
    ServiceProduct,
)

#: Simulated drivers. The roster is fixed so that a demo reads consistently;
#: the individual responses still vary by ride, because the pricing is
#: negotiated per ride.
#: The names and the cars are the ones a passenger in Nigeria would meet.
DRIVER_ROSTER: tuple[tuple[str, float, str, str], ...] = (
    ("Chinedu O.", 4.9, "Toyota Corolla", "economy"),
    ("Aisha B.", 4.8, "Kia Rio", "economy"),
    ("Tunde A.", 4.7, "Honda Civic", "economy"),
    ("Ngozi E.", 5.0, "Toyota Camry", "comfort"),
    ("Ibrahim S.", 4.6, "Hyundai Elantra", "economy"),
    ("Funmilayo K.", 4.9, "Lexus RX 350", "comfort"),
)

VEHICLE_CLASSES: tuple[tuple[str, str], ...] = (
    ("economy", "Economy"),
    ("comfort", "Comfort"),
)

#: How far above or below the requester's offer a counter lands, as a
#: fraction. Drivers counter in both directions; that is what makes choosing
#: one a real decision.
COUNTER_SPREAD = (0.88, 1.04, 1.18)


#: Simulated couriers. inDrive's business delivery lets the sender choose a
#: courier by rating, and a courier may carry up to three addresses, so the
#: roster includes vehicles that can do that.
COURIER_ROSTER: tuple[tuple[str, float, str, str], ...] = (
    ("Adeola F.", 4.9, "Bajaj Boxer motorcycle", "motorcycle"),
    ("Musa D.", 4.7, "TVS Apache motorcycle", "motorcycle"),
    ("Chiamaka N.", 4.9, "Toyota Corolla", "car"),
    ("Segun O.", 4.6, "Toyota HiAce van", "van"),
    ("Halima Y.", 5.0, "Honda Accord", "car"),
    ("Emeka U.", 4.8, "Bajaj Boxer motorcycle", "motorcycle"),
)


def generate_courier_responses(
    *,
    seed: str,
    offered_fare_minor: int,
    currency: str,
    recommended_fare_minor: int,
    count: int = 3,
) -> list[SimulatedResponse]:
    """The couriers' responses to a delivery's fare offer.

    The same rules as the ride: a counter is never below the recommended
    minimum, and a courier who would ask for less than the sender offered
    accepts the offer instead.
    """
    rng = seeded_random(f"{seed}:couriers")
    order = _roster_order(f"{seed}:couriers", len(COURIER_ROSTER))
    responses: list[SimulatedResponse] = []
    for index in range(count):
        label, rating, vehicle, vehicle_class = COURIER_ROSTER[order[index % len(order)]]
        spread = COUNTER_SPREAD[rng.randrange(len(COUNTER_SPREAD))]
        asked = int(round(offered_fare_minor * spread))
        if asked <= offered_fare_minor:
            asked = offered_fare_minor
        else:
            asked = max(asked, recommended_fare_minor)
        responses.append(
            SimulatedResponse(
                external_offer_id=f"courier_{index}_{abs(hash((seed, index))) % 10**8:08d}",
                driver_label=label,
                driver_rating=rating,
                vehicle_description=vehicle,
                vehicle_class=vehicle_class,
                offered_fare_minor=asked,
                currency=currency,
                arrival_estimate_seconds=rng.randrange(300, 1800),
                distance_meters=rng.randrange(600, 9000),
            )
        )
    return responses


def recommended_fare_from_capabilities(
    capabilities: dict[str, Any],
    environment: str,
) -> tuple[int, str]:
    """Read the recommended minimum bidding fare out of a product's capabilities.

    Raises :class:`ProviderUnconfigured` with the ``pricing_unconfigured`` code
    when the product has no usable fare table.
    """
    from rideops.providers.base import ProviderUnconfigured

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


FARE_SOURCES = {"local_fare_table", "test_fixture"}


def seeded_random(seed: str) -> random.Random:
    """A random source that is reproducible from a seed string."""
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


@dataclass(frozen=True)
class SimulatedDriver:
    label: str
    rating: float
    vehicle: str
    vehicle_class: str


@dataclass(frozen=True)
class SimulatedResponse:
    """One simulated driver's response to a requester's offer."""

    external_offer_id: str
    driver_label: str
    driver_rating: float
    vehicle_description: str
    vehicle_class: str
    offered_fare_minor: int
    currency: str
    arrival_estimate_seconds: int
    distance_meters: int


def _roster_order(seed: str, size: int) -> list[int]:
    """A reproducible order of a roster for one ride, so that the drivers
    (or couriers) who respond to it are different people."""
    order = list(range(size))
    seeded_random(f"{seed}:roster").shuffle(order)
    return order


def pick_driver(seed: str, index: int) -> SimulatedDriver:
    """Choose a driver for the nth response of a ride. No driver responds
    twice to the same ride while the roster has someone new."""
    order = _roster_order(seed, len(DRIVER_ROSTER))
    label, rating, vehicle, vehicle_class = DRIVER_ROSTER[order[index % len(order)]]
    return SimulatedDriver(
        label=label,
        rating=rating,
        vehicle=vehicle,
        vehicle_class=vehicle_class,
    )


def generate_responses(
    *,
    seed: str,
    offered_fare_minor: int,
    currency: str,
    recommended_fare_minor: int,
    count: int = 3,
) -> list[SimulatedResponse]:
    """Generate the simulated drivers' responses to a requester's offer.

    A counter is never below the recommended minimum, because the platform
    would not publish a driver asking for less than the floor. Some counters
    land below the requester's offer - accepting one saves money - and some
    land above it, which is the trade-off the requester is weighing.
    """
    rng = seeded_random(f"{seed}:responses")
    responses: list[SimulatedResponse] = []
    for index in range(count):
        driver = pick_driver(seed, index)
        spread = COUNTER_SPREAD[rng.randrange(len(COUNTER_SPREAD))]
        asked = int(round(offered_fare_minor * spread))
        if asked <= offered_fare_minor:
            # This driver is happy with what the requester offered, so they
            # accept it rather than countering.
            asked = offered_fare_minor
        else:
            asked = max(asked, recommended_fare_minor)
        responses.append(
            SimulatedResponse(
                external_offer_id=f"sim_{index}_{abs(hash((seed, index))) % 10**8:08d}",
                driver_label=driver.label,
                driver_rating=driver.rating,
                vehicle_description=driver.vehicle,
                vehicle_class=driver.vehicle_class,
                offered_fare_minor=asked,
                currency=currency,
                arrival_estimate_seconds=rng.randrange(180, 900),
                distance_meters=rng.randrange(400, 6000),
            )
        )
    return responses


def simulated_order_id(reference: str) -> str:
    """A reproducible identifier for a simulated order."""
    digest = hashlib.sha256(f"order:{reference}".encode("utf-8")).hexdigest()
    return f"sim_{digest[:16]}"








def simulation_directives(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Read the simulation directives a caller attached to a ride.

    The console can ask for a ride whose dispatch never confirms, so the
    recovery path is visible without having to break something.
    """
    if not isinstance(metadata, dict):
        return {}
    directives = metadata.get("simulate")
    return directives if isinstance(directives, dict) else {}


def should_fail_to_confirm(directives: dict[str, Any] | None) -> bool:
    """Whether the caller asked for a dispatch that never confirms."""
    if not isinstance(directives, dict):
        return False
    return directives.get("dispatch") == "unconfirmed"


class SimulatedPricingProvider:
    """Prices a ride from the product's configured recommended-fare table."""

    name = "simulated"

    def estimate_ride(self, request: PricingRequest) -> RideEstimateResult:
        from rideops.providers.simulation import recommended_fare_from_capabilities

        amount, source = recommended_fare_from_capabilities(
            request.product.capabilities, request.product.environment
        )
        version = fare_table_version(request.product.capabilities)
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
        if should_fail_to_confirm(request.directives):
            # The caller asked for a dispatch that never confirms, so the
            # recovery path can be seen without having to break something.
            raise ProviderOutcomeUncertain("The simulated dispatch did not confirm.")
        from rideops.providers.simulation import (
            generate_responses,
            simulated_order_id,
        )

        responses = generate_responses(
            seed=request.reference,
            offered_fare_minor=request.offered_fare_minor,
            currency=request.currency,
            recommended_fare_minor=request.recommended_fare_minor,
            count=int(request.simulation_settings.get("driver_response_count", 3)),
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


def fare_table_version(capabilities: dict[str, Any]) -> str:
    """The version of the configured fare table, so a fare can name its source."""
    fare_table = capabilities.get("fare_table")
    if isinstance(fare_table, dict):
        version = fare_table.get("version")
        if isinstance(version, str) and version:
            return version
    version = capabilities.get("fare_table_version")
    if isinstance(version, str) and version:
        return version
    return "unversioned"
