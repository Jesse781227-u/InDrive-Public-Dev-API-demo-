import base64, secrets, sys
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
    "WEBHOOK_SECRET_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"w"*32).decode(), "METRICS_TOKEN": "t"})
engine = app.extensions["database_engine"]
sec = secrets.token_urlsafe(36); cid = "k12345678"
with Session(engine) as s, s.begin():
    a = Application(public_id="app_x", display_name="x"); s.add(a); s.flush()
    s.add(ApplicationEnvironment(application_id=a.id, environment="test", enabled=True))
    for sc in ("products:read","ride_estimates:write","rides:read","rides:write","events:read"):
        s.add(ApplicationScope(application_id=a.id, environment="test", scope=sc))
    s.flush()
    c = ApiCredential(public_id=cid, application_id=a.id, environment="test", name="k", secret_hash=credential_digest(sec,"p"))
    s.add(c); s.flush()
    for sc in ("products:read","ride_estimates:write","rides:read","rides:write","events:read"):
        s.add(CredentialScope(credential_id=c.id, application_id=a.id, environment="test", scope=sc))
    s.add(Product(public_id="prd_1", environment="test", service_type="ride", display_name="R", currency="EUR",
        timezone_name="Europe/Berlin", capabilities={"booking_modes":["on_demand"],"stops_supported":True,
        "fare_table":{"recommended_minor":500,"source":"test_fixture","version":"v1"},
        "booking_policy":{"quote_ttl_seconds":300}}))
cl = app.test_client()
H = {"Authorization": f"Bearer sk_test_{cid}.{sec}", "Content-Type": "application/json"}
import uuid
q = cl.post("/api/ride-ops/v1/ride-estimates", json={"idempotency_key": str(uuid.uuid4()),
    "product_id": "prd_1", "booking_mode": "on_demand", "pickup":{"latitude":52.5,"longitude":13.4},
    "dropoff":{"latitude":52.51,"longitude":13.39}}, headers=H)
r = cl.post("/api/ride-ops/v1/rides", json={"idempotency_key": str(uuid.uuid4()), "estimate_id": q.json["id"],
    "requester":{"name":"B"}, "passenger":{"name":"G","phone":"+15550102030"}}, headers=H)
print("ride", r.status_code, r.json.get("id"))
for i in range(10):
    with Session(engine) as s, s.begin():
        s.query(OutboxJob).filter(OutboxJob.status == "pending").update({OutboxJob.run_at: datetime.now(timezone.utc)}, synchronize_session=False)
    with Session(engine) as s:
        jobs = [(j.job_type, j.status, j.last_error_code) for j in s.scalars(select(OutboxJob)).all()]
    print("jobs:", jobs)
    if not process_one(engine): break
with Session(engine) as s:
    ride = s.scalar(select(Ride))
    print("ride status:", ride.status, "dispatch:", ride.dispatch_state)
