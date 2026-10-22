import base64, json, sys, uuid
sys.path.insert(0, "src")
from sqlalchemy import select
from sqlalchemy.orm import Session
from rideops import create_app
from rideops.auth import credential_digest
from rideops.db import (ApiCredential, Application, ApplicationEnvironment, ApplicationScope,
                        CredentialScope, Delivery, Product)
from rideops.worker import process_one

class R:
    def eval(self, s, n, k): return 1
    def ttl(self, k): return 60

app = create_app({
    "TESTING": True, "DATABASE_URL": "sqlite+pysqlite:///./tmp/console_demo.db",
    "REDIS_CLIENT": R(), "AUTO_CREATE_SCHEMA": False,
    "CREDENTIAL_PEPPER": "console-demo-pepper-value-000000",
    "GUEST_TOKEN_ENCRYPTION_KEY": "Z3Vlc3QtdG9rZW4tZW5jcnlwdGlvbi1rZXktMzJieXQ=",
    "WEBHOOK_SECRET_ENCRYPTION_KEY": "d2ViaG9vay1zZWNyZXQtZW5jcnlwdGlvbi1rZXktMzJi",
    "METRICS_TOKEN": "console-demo-metrics",
    "SIMULATION_DISPATCH_DELAY_SECONDS": 0, "SIMULATION_OFFER_WINDOW_SECONDS": 600,
})
engine = app.extensions["database_engine"]
SCOPES = ("products:read", "delivery_quotes:write", "deliveries:read", "deliveries:write",
           "rides:read", "rides:write", "ride_estimates:write", "events:read")

with Session(engine) as s, s.begin():
    a = s.scalar(select(Application).where(Application.public_id == "app_console"))
    if a is None:
        a = Application(public_id="app_console", display_name="Console")
        s.add(a); s.flush()
        s.add(ApplicationEnvironment(application_id=a.id, environment="test", enabled=True))
    for sc in SCOPES:
        if s.scalar(select(ApplicationScope).where(
                ApplicationScope.application_id == a.id, ApplicationScope.scope == sc)) is None:
            s.add(ApplicationScope(application_id=a.id, environment="test", scope=sc))
    s.flush()
    c = s.scalar(select(ApiCredential).where(ApiCredential.public_id == "consolekey1"))
    if c is None:
        c = ApiCredential(public_id="consolekey1", application_id=a.id, environment="test",
                          name="console", secret_hash=credential_digest("x" * 40, "console-demo-pepper-value-000000"))
        s.add(c); s.flush()
    for sc in SCOPES:
        if s.scalar(select(CredentialScope).where(
                CredentialScope.credential_id == c.id, CredentialScope.scope == sc)) is None:
            s.add(CredentialScope(credential_id=c.id, application_id=a.id, environment="test", scope=sc))
    if s.scalar(select(Product).where(Product.public_id == "prd_delivery_demo")) is None:
        s.add(Product(public_id="prd_delivery_demo", environment="test", service_type="delivery",
                      display_name="Parcel", currency="EUR", timezone_name="Europe/Berlin",
                      capabilities={"package_constraints": {"length": 800, "width": 600, "height": 500, "weight_grams": 20000},
                                    "fare_table": {"recommended_minor": 900, "source": "test_fixture", "version": "v1"},
                                    "booking_policy": {"quote_ttl_seconds": 300}}))

client = app.test_client()
H = {"Authorization": "Bearer sk_test_consolekey1." + "x" * 40, "Content-Type": "application/json"}
q = client.post("/api/ride-ops/v1/delivery-quotes", json={
    "idempotency_key": str(uuid.uuid4()), "product_id": "prd_delivery_demo",
    "stops": [
        {"latitude": 52.5200, "longitude": 13.4050, "address": "Sample warehouse"},
        {"latitude": 52.5100, "longitude": 13.3900, "address": "Sample shop"},
        {"latitude": 52.5050, "longitude": 13.3850, "address": "Sample back office"},
    ],
    "package": {"description": "Two cartons", "dimensions_mm": {"length": 240, "width": 160, "height": 20}, "weight_grams": 300},
}, headers=H)
print("quote", q.status_code, q.json.get("fare", {}).get("recommended"), "stops", len(q.json.get("stops", [])))
d = client.post("/api/ride-ops/v1/deliveries", json={
    "idempotency_key": str(uuid.uuid4()), "quote_id": q.json["id"],
    "requester": {"name": "Northwind Supply"},
    "sender": {"name": "Sample warehouse", "phone": "+15550102030"},
    "recipient": {"name": "Sample shop", "phone": "+15550102031"},
    "offered_fare": 1100,
}, headers=H)
print("delivery", d.status_code, d.json.get("status"), d.json.get("id"))
with app.app_context():
    process_one(engine)
with Session(engine) as s:
    row = s.scalar(select(Delivery))
    print("after dispatch:", row.status, row.dispatch_state)
