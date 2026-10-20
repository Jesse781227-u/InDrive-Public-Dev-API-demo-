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
from datetime import datetime, timedelta
from typing import Any

from rideops.db import utcnow

#: Simulated drivers. The roster is fixed so that a demo reads consistently;
#: the individual responses still vary by ride, because the pricing is
#: negotiated per ride.
DRIVER_ROSTER: tuple[tuple[str, float, str], ...] = (
    ("Amina", 4.9, "Toyota Corolla"),
    ("Bilal", 4.7, "Hyundai i20"),
    ("Chen Wei", 4.8, "Kia Rio"),
    ("Dilnoza", 5.0, "Toyota Yaris"),
    ("Emeka", 4.6, "Nissan Note"),
    ("Farida", 4.9, "Hyundai Accent"),
)

VEHICLE_CLASSES: tuple[tuple[str, str], ...] = (
    ("standard", "Standard"),
    ("comfort", "Comfort"),
    ("xl", "XL"),
)

#: How far above or below the requester's offer a counter lands, as a
#: fraction. Drivers counter in both directions; that is what makes choosing
#: one a real decision.
COUNTER_SPREAD = (0.88, 1.04, 1.18)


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


def pick_driver(seed: str, index: int) -> SimulatedDriver:
    """Choose a driver for the nth response of a ride."""
    rng = seeded_random(f"{seed}:driver:{index}")
    label, rating, vehicle = DRIVER_ROSTER[rng.randrange(len(DRIVER_ROSTER))]
    vehicle_class = VEHICLE_CLASSES[rng.randrange(len(VEHICLE_CLASSES))][0]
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


def recommended_fare(
    *,
    reference: str,
    base_minor: int,
    currency: str,
) -> int:
    """The platform's recommended minimum bidding fare for a route.

    The recommendation is the price the product would pre-fill, and the
    requester may offer it or more.
    """
    return max(1, int(base_minor))


def negotiation_deadline(now: datetime | None = None, minutes: int = 10) -> datetime:
    """When a ride's offer stops attracting responses."""
    return (now or utcnow()) + timedelta(minutes=minutes)


def progress_schedule(now: datetime | None = None) -> list[tuple[datetime, str]]:
    """The simulated timeline of a ride once a driver is assigned.

    Each step is how long the ride waits before moving on. The steps are
    deliberately short so that a demo shows a completed ride, and long enough
    that the states are visible one at a time.
    """
    start = now or utcnow()
    return [
        (start + timedelta(seconds=8), "DRIVER_ARRIVING"),
        (start + timedelta(seconds=18), "DRIVER_ARRIVED"),
        (start + timedelta(seconds=30), "TRIP_STARTED"),
        (start + timedelta(seconds=45), "COMPLETED"),
    ]


def simulation_directives(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Read the simulation directives a caller attached to a ride.

    The console can ask for a ride whose dispatch never confirms, so the
    recovery path is visible without having to break something.
    """
    if not isinstance(metadata, dict):
        return {}
    directives = metadata.get("simulate")
    return directives if isinstance(directives, dict) else {}


def should_fail_to_confirm(metadata: dict[str, Any] | None) -> bool:
    """Whether this ride's dispatch is simulated as never confirming."""
    return simulation_directives(metadata).get("dispatch") == "unconfirmed"
