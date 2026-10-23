import base64, secrets, sys, uuid
sys.path.insert(0, "src")
from datetime import datetime, timezone
from rideops import create_app
from rideops.auth import credential_digest
from rideops.db import *
from rideops.worker import process_one
from sqlalchemy.orm import Session
from sqlalchemy import select

class R:
    def eval(self, s, n, k): return 1
    def ttl(self, k): return 60

app = create_app({"TESTING": True, "DATABASE_URL": "sqlite+pysqlite:///:memory:", "REDIS_CLIENT": R(),
    "AUTO_CREATE_SCHEMA": True, "CREDENTIAL_PEPPER": "p",
    "GUEST_TOKEN_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"g"*32).decode(),
    "WEBHOOK_SECRET_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"w"*32).decode(), "METRICS_TOKEN": "t", "SIMULATION_DISPATCH_DELAY_SECONDS": 0, "SIMULATION_OFFER_WINDOW_SECONDS": 3600, "SIMULATION_PROGRESS_DELAY_SECONDS": 0})
engine = app.extensions["database_engine"]
sec = secrets.token_urlsafe(36); cid = "k12345678"
with Session(engine) as s, s.begin():
    a = Application(public_id="app_x", display_name="x"); s.add(a); s.flush()
    s.add(ApplicationEnvironment(application_id=a.id, environment="test", enabled=True))
    for sc in ("products:read","delivery_quotes:write","deliveries:read","deliveries:write"):
        s.add(ApplicationScope(application_id=a.id, environment="test", scope=sc))
    s.flush()
    c = ApiCredential(public_id=cid, application_id=a.id, environment="test", name="k", secret_hash=credential_digest(sec,"p"))
    s.add(c); s.flush()
    for sc in ("products:read","delivery_quotes:write","deliveries:read","deliveries:write"):
        s.add(CredentialScope(credential_id=c.id, application_id=a.id, environment="test", scope=sc))
    s.add(Product(public_id="prd_d", environment="test", service_type="delivery", display_name="D", currency="EUR",
        timezone_name="Europe/Berlin", capabilities={"package_constraints":{"length":800,"width":600,"height":500,"weight_grams":20000},
        "fare_table":{"recommended_minor":600,"source":"test_fixture","version":"v1"},
        "booking_policy":{"quote_ttl_seconds":300}}))
cl = app.test_client()
H = {"Authorization": f"Bearer sk_test_{cid}.{sec}", "Content-Type": "application/json"}
q = cl.post("/api/ride-ops/v1/delivery-quotes", json={"idempotency_key": str(uuid.uuid4()), "product_id": "prd_d",
    "stops": [{"latitude":52.52,"longitude":13.405},{"latitude":52.51,"longitude":13.39}],
    "package": {"dimensions_mm":{"length":240,"width":160,"height":20},"weight_grams":300}}, headers=H)
print("quote", q.status_code)
d = cl.post("/api/ride-ops/v1/deliveries", json={"idempotency_key": str(uuid.uuid4()), "quote_id": q.json["id"],
    "requester":{"name":"B"},"sender":{"name":"S","phone":"+15550102030"},"recipient":{"name":"R","phone":"+15550102031"}}, headers=H)
print("delivery", d.status_code, d.json.get("status"))
with app.app_context():
    process_one(engine)
with Session(engine) as s:
    dl = s.scalar(select(Delivery))
    offer = s.scalar(select(DeliveryOffer))
    print("offer", offer.public_id, offer.offered_fare_minor)
    oid = offer.public_id
acc = cl.patch(f"/api/ride-ops/v1/deliveries/{d.json['id']}", json={"idempotency_key": str(uuid.uuid4()), "accepted_offer_id": oid}, headers=H)
print("accept", acc.status_code, acc.json.get("status"), acc.json.get("meta"))
from rideops.delivery_dispatch import _COURIER_STEPS, advance_delivery
print("steps:", [(s.value, sec) for s, sec in _COURIER_STEPS][:3])
with app.app_context():
    with Session(engine) as s, s.begin():
        print("direct advance ->", advance_delivery(s, delivery_public_id=d.json["id"], application_id=None, environment="test"))
with app.app_context():
    for i in range(6):
        process_one(engine)
        with Session(engine) as s:
            print("jobs:", [(j.job_type, j.status, j.last_error_code) for j in s.scalars(select(OutboxJob)).all()])
            dl = s.scalar(select(Delivery))
            print("  delivery:", dl.status, dl.dispatch_state)
