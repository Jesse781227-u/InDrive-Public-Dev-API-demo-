import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()

# --- The quote takes the addresses it will carry. -------------------------
old = '''    product_id = _required_string(body.get("product_id"), "product_id", 64)
    pickup, dropoff = _point(body.get("pickup"), "pickup"), _point(body.get("dropoff"), "dropoff")
    package = body.get("package")
    if not isinstance(package, dict):
        raise ApiError(422, "invalid_field", "package must be an object.", field="package")'''
new = '''    product_id = _required_string(body.get("product_id"), "product_id", 64)
    stops = _delivery_stops(body.get("stops"))
    pickup, dropoff = stops[0], stops[-1]
    package = body.get("package")
    if not isinstance(package, dict):
        raise ApiError(422, "invalid_field", "package must be an object.", field="package")'''
assert old in t
t = t.replace(old, new)

old = '''                quote = DeliveryQuote(
                    public_id=new_public_id("dqt"),
                    application_id=principal.application_id,
                    environment=principal.environment,
                    product_id=product.id,
                    pickup=pickup,
                    dropoff=dropoff,
                    package=normalized_package,'''
new = '''                quote = DeliveryQuote(
                    public_id=new_public_id("dqt"),
                    application_id=principal.application_id,
                    environment=principal.environment,
                    product_id=product.id,
                    pickup=pickup,
                    dropoff=dropoff,
                    stops=stops,
                    package=normalized_package,'''
assert old in t
t = t.replace(old, new)

old = '''                response = {
                    "id": quote.public_id,
                    "service_type": "delivery",
                    "pickup": quote.pickup,
                    "dropoff": quote.dropoff,
                    "package": quote.package,'''
new = '''                response = {
                    "id": quote.public_id,
                    "service_type": "delivery",
                    "pickup": quote.pickup,
                    "dropoff": quote.dropoff,
                    "stops": quote.stops,
                    "package": quote.package,'''
assert old in t
t = t.replace(old, new)

# --- The helper for the addresses. ---------------------------------------
helper = '''

def _delivery_stops(value: Any) -> list[dict[str, Any]]:
    """The addresses a delivery will be carried to.

    inDrive's business delivery carries up to three addresses with one
    courier, so a delivery is a list of stops rather than a single drop-off.
    """
    if value is None:
        raise ApiError(
            422, "invalid_field", "At least one address is required.", field="stops"
        )
    if not isinstance(value, list) or not value:
        raise ApiError(
            422, "invalid_field", "stops must be a non-empty array.", field="stops"
        )
    if len(value) > 3:
        raise ApiError(
            422,
            "too_many_stops",
            "A courier carries up to three addresses.",
            field="stops",
        )
    return [_point(stop, f"stops[{index}]") for index, stop in enumerate(value)]
'''
marker = "\n\n@api.post(\"/delivery-quotes\")"
assert marker in t
t = t.replace(marker, helper + marker, 1)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
