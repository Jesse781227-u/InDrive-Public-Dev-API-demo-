import json, urllib.request, uuid
BASE = "http://localhost:5055/api/ride-ops/v1"
HEAD = {"Authorization": "Bearer sk_test_consolekey1.console-secret-value-that-is-long-enough-123456", "Content-Type": "application/json"}

def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, headers=HEAD)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, data) as r:
        return json.loads(r.read().decode())

quote = call("POST", "/delivery-quotes", {
    "idempotency_key": str(uuid.uuid4()), "product_id": "prd_delivery_demo",
    "stops": [
        {"latitude": 52.5200, "longitude": 13.4050, "address": "Sample warehouse"},
        {"latitude": 52.5100, "longitude": 13.3900, "address": "Sample shop"},
        {"latitude": 52.5050, "longitude": 13.3850, "address": "Sample back office"},
    ],
    "package": {"description": "Two cartons", "dimensions_mm": {"length": 240, "width": 160, "height": 20}, "weight_grams": 300},
})
print("quote", quote["id"], "recommended", quote["fare"]["recommended"], "stops", len(quote["stops"]))
delivery = call("POST", "/deliveries", {
    "idempotency_key": str(uuid.uuid4()), "quote_id": quote["id"],
    "requester": {"name": "Northwind Supply"},
    "sender": {"name": "Sample warehouse", "phone": "+15550102030"},
    "recipient": {"name": "Sample shop", "phone": "+15550102031"},
    "offered_fare": 1100,
})
print("delivery", delivery["id"], delivery["status"])
print("done")
