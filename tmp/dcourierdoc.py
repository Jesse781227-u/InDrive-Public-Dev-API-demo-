import io
p = r"C:\Users\HP\Desktop\Bolt\scripts\build_openapi.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''        "/deliveries/{delivery_id}/offers": {'''
new = '''        "/deliveries/{delivery_id}/courier": {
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
                "getDeliveryCourier",
                "Read a limited summary of the courier carrying a delivery.",
                ["deliveries"],
                {**ok(ref("DeliveryCourier")), **error()},
            ),
        },
        "/deliveries/{delivery_id}/offers": {'''
assert old in t
t = t.replace(old, new)
old2 = '''    "DeliveryOffer": {'''
new2 = '''    "DeliveryCourier": {
        "type": "object",
        "description": "A limited summary of the assigned courier. No identifiers are exposed.",
        "required": ["display_name"],
        "properties": {
            "display_name": {"type": "string"},
            "rating": {"type": ["number", "null"]},
            "vehicle": {"type": "object", "additionalProperties": True},
            "assigned_at": {"type": "string", "format": "date-time"},
            "source": {"type": "string"},
        },
    },
    "DeliveryOffer": {'''
assert old2 in t
t = t.replace(old2, new2)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
