import io
def edit(path, pairs):
    p = r"C:\Users\HP\Desktop\Bolt" + "\\" + path.replace("/", "\\")
    with io.open(p, encoding="utf-8") as f:
        t = f.read()
    for old, new in pairs:
        if old not in t:
            print("MISS", path, old[:60].replace("\n", " "))
        t = t.replace(old, new)
    with io.open(p, "w", encoding="utf-8", newline="") as f:
        f.write(t)

edit("tests/test_state_machines.py", [
 ('''        edges = (
            (DeliveryStatus.REQUESTED, DeliveryStatus.SEARCHING),
            (DeliveryStatus.SEARCHING, DeliveryStatus.OFFERED),
            (DeliveryStatus.OFFERED, DeliveryStatus.COUNTERED),
            (DeliveryStatus.OFFERED, DeliveryStatus.COURIER_ASSIGNED),
            (DeliveryStatus.COUNTERED, DeliveryStatus.COURIER_ASSIGNED),
            (DeliveryStatus.COURIER_ASSIGNED, DeliveryStatus.COURIER_ARRIVING_PICKUP),
            (DeliveryStatus.COURIER_ARRIVING_PICKUP, DeliveryStatus.COURIER_ARRIVED_PICKUP),
            (DeliveryStatus.COURIER_ARRIVED_PICKUP, DeliveryStatus.AWAITING_SENDER_HANDOFF),
            (DeliveryStatus.AWAITING_SENDER_HANDOFF, DeliveryStatus.PARCEL_PICKED_UP),
            (DeliveryStatus.PARCEL_PICKED_UP, DeliveryStatus.IN_TRANSIT),
            (DeliveryStatus.IN_TRANSIT, DeliveryStatus.COURIER_ARRIVED_DROPOFF),
            (DeliveryStatus.COURIER_ARRIVED_DROPOFF, DeliveryStatus.AWAITING_RECIPIENT),
            (DeliveryStatus.AWAITING_RECIPIENT, DeliveryStatus.DELIVERED),
        )
        for current, target in edges:
            validate_delivery_transition(current, target, DeliveryActor.LOCAL_WORKER)''',
  '''        edges = (
            (DeliveryStatus.REQUESTED, DeliveryStatus.SEARCHING, DeliveryActor.SIMULATION),
            (DeliveryStatus.SEARCHING, DeliveryStatus.OFFERED, DeliveryActor.SIMULATION),
            (DeliveryStatus.OFFERED, DeliveryStatus.COUNTERED, DeliveryActor.SIMULATION),
            (DeliveryStatus.OFFERED, DeliveryStatus.COURIER_ASSIGNED, DeliveryActor.APP),
            (DeliveryStatus.COUNTERED, DeliveryStatus.COURIER_ASSIGNED, DeliveryActor.APP),
            (DeliveryStatus.COURIER_ASSIGNED, DeliveryStatus.COURIER_ARRIVING_PICKUP, DeliveryActor.SIMULATION),
            (DeliveryStatus.COURIER_ARRIVING_PICKUP, DeliveryStatus.COURIER_ARRIVED_PICKUP, DeliveryActor.SIMULATION),
            (DeliveryStatus.COURIER_ARRIVED_PICKUP, DeliveryStatus.AWAITING_SENDER_HANDOFF, DeliveryActor.SIMULATION),
            (DeliveryStatus.AWAITING_SENDER_HANDOFF, DeliveryStatus.PARCEL_PICKED_UP, DeliveryActor.SIMULATION),
            (DeliveryStatus.PARCEL_PICKED_UP, DeliveryStatus.IN_TRANSIT, DeliveryActor.SIMULATION),
            (DeliveryStatus.IN_TRANSIT, DeliveryStatus.COURIER_ARRIVED_DROPOFF, DeliveryActor.SIMULATION),
            (DeliveryStatus.COURIER_ARRIVED_DROPOFF, DeliveryStatus.AWAITING_RECIPIENT, DeliveryActor.SIMULATION),
            (DeliveryStatus.AWAITING_RECIPIENT, DeliveryStatus.DELIVERED, DeliveryActor.SIMULATION),
        )
        for current, target, actor in edges:
            validate_delivery_transition(current, target, actor)'''),
])

# The document needs the delivery offers route.
edit("scripts/build_openapi.py", [
 ('''        "/events": {''',
  '''        "/deliveries/{delivery_id}/offers": {
            "parameters": [
                {
                    "name": "delivery_id",
                    "in": "path",
                    "required": True,
                    "description": "The delivery's opaque identifier.",
                    "schema": {"type": "string"},
                }
            ],
            "get": op(
                "listDeliveryOffers",
                "List the couriers' responses to the sender's offer.",
                ["deliveries"],
                {**ok(collection("DeliveryOffer")), **error()},
            ),
        },
        "/events": {'''),
 ('''    "SimulationSettings": {''',
  '''    "DeliveryOffer": {
        "type": "object",
        "description": (
            "A courier's response to the sender's offer. A response at the same "
            "price is an acceptance; a different price is a counter-offer."
        ),
        "required": ["id", "courier_label", "offered_fare", "currency", "status"],
        "properties": {
            "id": {"type": "string"},
            "external_offer_id": {"type": "string"},
            "courier_label": {"type": "string"},
            "courier_rating": {"type": ["number", "null"]},
            "vehicle": {"type": "object", "additionalProperties": True},
            "offered_fare": {"type": "integer", "description": "In minor units."},
            "currency": {"type": "string"},
            "arrival_estimate_seconds": {"type": ["integer", "null"]},
            "status": {
                "type": "string",
                "enum": ["pending", "accepted", "declined", "expired"],
            },
            "created_at": {"type": "string", "format": "date-time"},
        },
    },
    "SimulationSettings": {'''),
])
print("ok")
