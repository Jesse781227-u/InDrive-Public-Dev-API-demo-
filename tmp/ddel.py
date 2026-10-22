import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()

# --- The delivery inherits the addresses and starts a dispatch. -----------
old = '''                    pickup=quote.pickup,
                    dropoff=quote.dropoff,
                    package=quote.package,
                    pickup_note=_optional_string(body.get("pickup_note"), "pickup_note", 500),
                    dropoff_note=_optional_string(body.get("dropoff_note"), "dropoff_note", 500),
                    recommended_fare_minor=quote.recommended_fare_minor,
                    offered_fare_minor=offered_fare,
                    currency=quote.currency,
                    fare_source=quote.fare_source,'''
new = '''                    pickup=quote.pickup,
                    dropoff=quote.dropoff,
                    stops=list(quote.stops or []),
                    package=quote.package,
                    pickup_note=_optional_string(body.get("pickup_note"), "pickup_note", 500),
                    dropoff_note=_optional_string(body.get("dropoff_note"), "dropoff_note", 500),
                    recommended_fare_minor=quote.recommended_fare_minor,
                    offered_fare_minor=offered_fare,
                    currency=quote.currency,
                    fare_source=quote.fare_source,'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
