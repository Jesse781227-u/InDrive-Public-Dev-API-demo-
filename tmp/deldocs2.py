import io, re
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

edit("src/rideops/config.py", [
 ('''    # --- First-release surface -------------------------------------------------
    # The first inDrive release covers the Ride Booker guest-ride workflow only. The
    # parcel-delivery surface is deferred, not removed: set this to false to take
    # delivery routes and delivery products out of service for a deployment.''',
  '''    # --- The delivery surface --------------------------------------------------
    # Parcel delivery is a first-class surface, modelled on inDrive's business
    # delivery: up to three addresses with one courier, and a price the sender
    # offers rather than a price the platform sets. Set this to false to take
    # the delivery routes and delivery products out of service.'''),
])

# The README's capability table.
p = r"C:\Users\HP\Desktop\Bolt\README.md"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = re.sub(r"\| Parcel delivery \| \*\*Deferred\*\* \|[^\n]*\|", 
           "| Parcel delivery | **Implemented** | Up to three addresses with one courier, a negotiated price, and the courier's journey from pickup to the recipient. |", t)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
