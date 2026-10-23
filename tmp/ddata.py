import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()

# --- The delivery's representation carries the addresses and the dispatch.
old = '''        "pickup": delivery.pickup,
        "dropoff": delivery.dropoff,
        "package": delivery.package,
        "fare": {
            "recommended": delivery.recommended_fare_minor,
            "offered": delivery.offered_fare_minor,
            "agreed": delivery.agreed_fare_minor,
            "currency": delivery.currency,
            "source": delivery.fare_source,
            "source_version": delivery.fare_source_version,
        },
        "route": {
            "distance_meters": None,
            "duration_seconds": None,
            "source": delivery.routing_source,
        },
        "environment": delivery.environment,'''
new = '''        "pickup": delivery.pickup,
        "dropoff": delivery.dropoff,
        "stops": list(delivery.stops or []),
        "package": delivery.package,
        "fare": {
            "recommended": delivery.recommended_fare_minor,
            "offered": delivery.offered_fare_minor,
            "agreed": delivery.agreed_fare_minor,
            "currency": delivery.currency,
            "source": delivery.fare_source,
            "source_version": delivery.fare_source_version,
        },
        "route": {
            "distance_meters": None,
            "duration_seconds": None,
            "source": delivery.routing_source,
        },
        "dispatch": {
            "mode": delivery.dispatch_mode,
            "simulated": True,
            "state": delivery.dispatch_state,
            "order_id": delivery.dispatch_order_id,
            "error_code": delivery.dispatch_error_code,
            "started_at": _timestamp(delivery.dispatch_started_at),
        },
        "environment": delivery.environment,'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
