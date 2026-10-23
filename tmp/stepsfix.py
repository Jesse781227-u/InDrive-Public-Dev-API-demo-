import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\delivery_dispatch.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''_COURIER_STEPS: tuple[tuple[DeliveryStatus, int], ...] = (
    (DeliveryStatus.COURIER_ARRIVING_PICKUP, 8),'''
new = '''_COURIER_STEPS: tuple[tuple[DeliveryStatus, int], ...] = (
    (DeliveryStatus.COURIER_ASSIGNED, 8),
    (DeliveryStatus.COURIER_ARRIVING_PICKUP, 16),'''
assert old in t
t = t.replace(old, new)
# The timings shift by one step now that the chain starts at the assignment.
for old_s, new_s in [
    ("(DeliveryStatus.COURIER_ARRIVED_PICKUP, 16),", "(DeliveryStatus.COURIER_ARRIVED_PICKUP, 24),"),
    ("(DeliveryStatus.AWAITING_SENDER_HANDOFF, 24),", "(DeliveryStatus.AWAITING_SENDER_HANDOFF, 32),"),
    ("(DeliveryStatus.PARCEL_PICKED_UP, 32),", "(DeliveryStatus.PARCEL_PICKED_UP, 42),"),
    ("(DeliveryStatus.IN_TRANSIT, 42),", "(DeliveryStatus.IN_TRANSIT, 54),"),
    ("(DeliveryStatus.COURIER_ARRIVED_DROPOFF, 54),", "(DeliveryStatus.COURIER_ARRIVED_DROPOFF, 64),"),
    ("(DeliveryStatus.AWAITING_RECIPIENT, 64),", "(DeliveryStatus.AWAITING_RECIPIENT, 76),"),
    ("(DeliveryStatus.DELIVERED, 76),", "(DeliveryStatus.DELIVERED, 90),"),
]:
    assert old_s in t, old_s
    t = t.replace(old_s, new_s)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
