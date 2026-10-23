import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\providers\simulation.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()

addition = '''

#: Simulated couriers. inDrive's business delivery lets the sender choose a
#: courier by rating, and a courier may carry up to three addresses, so the
#: roster includes vehicles that can do that.
COURIER_ROSTER: tuple[tuple[str, float, str, str], ...] = (
    ("Adeola", 4.9, "Bicycle", "bicycle"),
    ("Bao", 4.7, "Motorcycle", "motorcycle"),
    ("Camila", 4.9, "Car", "car"),
    ("Dmitri", 4.6, "Van", "van"),
    ("Esi", 5.0, "Car", "car"),
    ("Farhan", 4.8, "Van", "van"),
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
    responses: list[SimulatedResponse] = []
    for index in range(count):
        label, rating, vehicle, vehicle_class = COURIER_ROSTER[
            rng.randrange(len(COURIER_ROSTER))
        ]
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
'''

marker = "\n\ndef recommended_fare_from_capabilities("
assert marker in t
t = t.replace(marker, addition + marker, 1)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
