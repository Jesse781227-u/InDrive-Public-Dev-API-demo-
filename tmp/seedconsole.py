import base64, json, secrets, sys, time, urllib.request
sys.path.insert(0, "src")
from rideops import create_app
from rideops.auth import credential_digest
from rideops.db import *
from sqlalchemy.orm import Session
from sqlalchemy import select

class R:
    def eval(self, s, n, k): return 1
    def ttl(self, k): return 60

app = create_app({"TESTING": True, "DATABASE_URL": "sqlite+pysqlite:///./tmp/console_demo.db",
    "REDIS_CLIENT": R(), "AUTO_CREATE_SCHEMA": False, "CREDENTIAL_PEPPER": "console-demo-pepper-value-000000",
    "GUEST_TOKEN_ENCRYPTION_KEY": "Z3Vlc3QtdG9rZW4tZW5jcnlwdGlvbi1rZXktMzJieXQ=",
    "WEBHOOK_SECRET_ENCRYPTION_KEY": "d2ViaG9vay1zZWNyZXQtZW5jcnlwdGlvbi1rZXktMzJi",
    "METRICS_TOKEN": "console-demo-metrics", "SIMULATION_DISPATCH_DELAY_SECONDS": 0,
    "SIMULATION_OFFER_WINDOW_SECONDS": 600})
engine = app.extensions["database_engine"]
with Session(engine) as s, s.begin():
    a = s.scalar(select(Application).where(Application.public_id == "app_console"))
    if a is None:
        a = Application(public_id="app_console", display_name="Console"); s.add(a); s.flush()
        s.add(ApplicationEnvironment(application_id=a.id, environment="test", enabled=True))
        for sc in ("products:read","delivery_quotes:write","deliveries:read","deliveries:write","rides:read","rides:write","ride_estimates:write","events:read"):
            s.add(ApplicationScope(application_id=a.id, environment="test", scope=sc))
        s.flush()
        c = ApiCredential(public_id="consolekey1", application_id=a.id, environment="test", name="c", secret_hash=credential_digest("console-secret-value-that-is-long-enough-123456", "console-demo-pepper-value-000000"))
        s.add(c); s.flush()
        for sc in ("products:read","delivery_quotes:write","deliveries:read","deliveries:write","rides:read","rides:write","ride_estimates:write","events:read"):
            s.add(CredentialScope(credential_id=c.id, application_id=a.id, environment="test", scope=sc))
        s.add(Product(public_id="prd_delivery_demo", environment="test", service_type="delivery", display_name="Parcel",
            currency="EUR", timezone_name="Europe/Berlin",
            capabilities={"package_constraints":{"length":800,"width":600,"height":500,"weight_grams":20000},
            "fare_table":{"recommended_minor":900,"source":"test_fixture","version":"v1"},
            "booking_policy":{"quote_ttl_seconds":300}}))
        print("seeded console app")

# Make sure the console credential has the secret the demo script uses.
with Session(engine) as s, s.begin():
    cred = s.scalar(select(ApiCredential).where(ApiCredential.public_id == "consolekey1"))
    if cred is not None:
        cred.secret_hash = credential_digest(
            "console-secret-value-that-is-long-enough-123456",
            "console-demo-pepper-value-000000",
        )
        print("credential refreshed")
