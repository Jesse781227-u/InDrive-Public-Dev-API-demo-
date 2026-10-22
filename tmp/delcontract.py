import io
def edit(path, pairs):
    p = r"C:\Users\HP\Desktop\Bolt" + "\\" + path.replace("/", "\\")
    with io.open(p, encoding="utf-8") as f:
        t = f.read()
    for old, new in pairs:
        if old not in t:
            print("MISS", path, old[:70].replace("\n", " "))
        t = t.replace(old, new)
    with io.open(p, "w", encoding="utf-8", newline="") as f:
        f.write(t)

edit("README.md", [
 ("""### The simulation

The simulation is deterministic: the same ride always produces the same
responses, so a scenario can be reproduced and a test can assert on it.""",
  """### The delivery surface

Parcel delivery follows the same peer-to-peer shape as a ride, and it is
modelled on inDrive's business delivery:

- **Up to three addresses with one courier.** A delivery is a list of stops,
  not a single drop-off.
- **The courier is chosen by the sender**, by price, rating, and arrival time,
  exactly as a driver is.
- **The price is offered, not looked up.** The platform publishes a recommended
  minimum; the sender proposes; the couriers counter.
- **The parcel is tracked from pickup to delivery.** The courier's journey
  passes through the handoffs that matter: arriving at the pickup, waiting
  for the sender, the parcel being picked up, the journey, arriving at the
  drop-off, and the recipient.

### The simulation

The simulation is deterministic: the same ride always produces the same
responses, so a scenario can be reproduced and a test can assert on it."""),
])

edit("docs/product-contract.md", [
 ("""## 3. The API description""",
  """### 2.5 The delivery surface

Parcel delivery is a first-class surface, and it follows the same peer-to-peer
shape as a ride.

| Field | Meaning |
| --- | --- |
| `stops` | The addresses the parcel is carried to. One to three, like inDrive's business delivery. |
| `fare.recommended` | The platform's recommended minimum for the route. |
| `fare.offered` | What the sender proposed. |
| `fare.agreed` | What was agreed once a courier was chosen. |

The couriers' responses are records in their own right (`delivery_offers`), and
the sender chooses among them by price, rating, and arrival time. A delivery
then moves through the handoffs that matter: `COURIER_ASSIGNED`,
`COURIER_ARRIVING_PICKUP`, `COURIER_ARRIVED_PICKUP`, `AWAITING_SENDER_HANDOFF`,
`PARCEL_PICKED_UP`, `IN_TRANSIT`, `COURIER_ARRIVED_DROPOFF`,
`AWAITING_RECIPIENT`, `DELIVERED`.

The price cannot change once a courier has been chosen.

## 3. The API description"""),
])
print("ok")
