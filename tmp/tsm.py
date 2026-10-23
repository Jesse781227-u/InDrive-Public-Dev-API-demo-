import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_state_machines.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''        edges = (
            (DeliveryStatus.REQUESTED, DeliveryStatus.SEARCHING),
            (DeliveryStatus.SEARCHING, DeliveryStatus.COURIER_ASSIGNED),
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
            validate_delivery_transition(current, target, DeliveryActor.LOCAL_WORKER)'''
new = '''        edges = (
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
            validate_delivery_transition(current, target, DeliveryActor.LOCAL_WORKER)

    def test_the_requester_chooses_the_courier(self):
        validate_delivery_transition(
            DeliveryStatus.COUNTERED,
            DeliveryStatus.COURIER_ASSIGNED,
            DeliveryActor.APP,
        )
        validate_delivery_transition(
            DeliveryStatus.COUNTERED,
            DeliveryStatus.OFFERED,
            DeliveryActor.APP,
        )

    def test_a_courier_cannot_be_chosen_outside_the_negotiation(self):
        with self.assertRaises(InvalidDeliveryTransition):
            validate_delivery_transition(
                DeliveryStatus.IN_TRANSIT,
                DeliveryStatus.COURIER_ASSIGNED,
                DeliveryActor.APP,
            )'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
