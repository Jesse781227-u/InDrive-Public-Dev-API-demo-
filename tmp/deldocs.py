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

edit("src/rideops/config.py", [
 ('''    # --- First-release surface -------------------------------------------------
    # The parcel-delivery surface is deferred for the first release. Set to false
    # to take the delivery routes and delivery products out of service.
    DELIVERY_SURFACE_ENABLED = env_flag("DELIVERY_SURFACE_ENABLED", True)''',
  '''    # --- The delivery surface --------------------------------------------------
    # Parcel delivery is a first-class surface, modelled on inDrive's business
    # delivery: up to three addresses with one courier, and a price the sender
    # offers rather than a price the platform sets. Set this to false to take
    # the delivery routes and delivery products out of service.
    DELIVERY_SURFACE_ENABLED = env_flag("DELIVERY_SURFACE_ENABLED", True)'''),
])

edit(".env.example", [
 ('''# --- First-release surface ---
# The parcel-delivery surface is deferred for the first release. Set to false
# to take the delivery routes and delivery products out of service.
DELIVERY_SURFACE_ENABLED=true''',
  '''# --- The delivery surface ---
# Parcel delivery is a first-class surface: up to three addresses with one
# courier, and a price the sender offers rather than a price the platform sets.
# Set to false to take the delivery routes and delivery products out of service.
DELIVERY_SURFACE_ENABLED=true'''),
])

edit("README.md", [
 ("""| Parcel delivery | **Deferred** | The code exists; the surface is switched off by default with `DELIVERY_SURFACE_ENABLED=false`. |""",
  """| Parcel delivery | **Implemented** | Up to three addresses with one courier, a negotiated price, and the courier's journey from pickup to the recipient. |"""),
 ("""| **Rides** | Awaiting a guest, awaiting an offer, active, and completed rides, with counts and a card per ride. |""",
  """| **Rides** | Awaiting a guest, awaiting an offer, active, and completed rides, with counts and a card per ride. |
| **Deliveries** | Awaiting a courier, on the way, and completed deliveries, with counts and a card per delivery. |"""),
 ("""| **Ride** | The drivers' responses with their price, rating, vehicle, and arrival estimate; accept a counter-offer, make a new offer, or cancel; the fare panel; and the full event history. For a flexible-date ride, the **guest invitation** panel opens the one-time capability and lets the guest pick their time. |""",
  """| **Ride** | The drivers' responses with their price, rating, vehicle, and arrival estimate; accept a counter-offer, make a new offer, or cancel; the fare panel; and the full event history. For a flexible-date ride, the **guest invitation** panel opens the one-time capability and lets the guest pick their time. |
| **Delivery** | The couriers' responses, the addresses on the route, the agreed price, and the courier's progress from pickup to the recipient. |"""),
 ("""- **No parcel delivery lifecycle.** The delivery surface exists as a quote,
  a request, a read, and a cancel, and it is switched off by default with
  `DELIVERY_SURFACE_ENABLED=false`.
""", ""),
])
print("ok")
