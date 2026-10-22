import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\worker.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = t.replace("from rideops.db import Event, GuestAction, OutboxJob, RequestObservation, Ride",
              "from rideops.db import (\n    Delivery,\n    Event,\n    GuestAction,\n    OutboxJob,\n    RequestObservation,\n    Ride,\n)")
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
