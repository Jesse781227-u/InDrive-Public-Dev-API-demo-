import base64
import secrets
import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy import func
from sqlalchemy.orm import Session

from rideops import create_app
from rideops.auth import credential_digest
from rideops.db import (
    ApiCredential,
    Application,
    ApplicationEnvironment,
    ApplicationScope,
    CredentialScope,
    Delivery,
    DeliveryCourierAssignment,
    DeliveryOffer,
    Driver,
    DeliveryQuote,
    DriverDeviceCredential,
    Event,
    GuestAction,
    IdempotencyRecord,
    OutboxJob,
    Product,
    Ride,
    RideDriverAssignment,
    RideEstimate,
    RideLocationUpdate,
    RideDriverStatusUpdate,
    RideTransition,
    RequestObservation,
)
from rideops.worker import process_one


class InMemoryRedis:
    def __init__(self):
        self.counters = {}

    def eval(self, _script, _key_count, key):
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def ttl(self, _key):
        return 60


def local_pickup_at(days_ahead: int, local_time: str, zone_name: str = "Africa/Lagos") -> str:
    """Render a local wall-clock time with the offset that zone uses on that day.

    The offset is resolved from the time zone database rather than hardcoded,
    so the fixture stays correct across daylight-saving transitions.
    """
    zone = ZoneInfo(zone_name)
    day = date.today() + timedelta(days=days_ahead)
    naive = datetime.fromisoformat(f"{day.isoformat()}T{local_time}")
    offset = naive.replace(tzinfo=zone).utcoffset() or timedelta(0)
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    total_minutes = abs(total_minutes)
    return (
        f"{day.isoformat()}T{local_time}"
        f"{sign}{total_minutes // 60:02d}:{total_minutes % 60:02d}"
    )


class ApiTests(unittest.TestCase):
    scopes = {
        "products:read",
        "ride_estimates:write",
        "delivery_quotes:write",
        "rides:read",
        "rides:write",
        "deliveries:read",
        "deliveries:write",
        "events:read",
    }
    secret = secrets.token_urlsafe(36)
    credential_public_id = "testkeyid1234"
    api_key = f"sk_test_{credential_public_id}.{secret}"
    pepper = "test-credential-pepper"
    encryption_key = base64.urlsafe_b64encode(b"g" * 32).decode()

    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite+pysqlite:///:memory:",
                "REDIS_CLIENT": InMemoryRedis(),
                "AUTO_CREATE_SCHEMA": True,
                "CREDENTIAL_PEPPER": self.pepper,
                "GUEST_TOKEN_ENCRYPTION_KEY": self.encryption_key,
                "METRICS_TOKEN": "metrics-test-token",
            }
        )
        self.client = self.app.test_client()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            self.application = Application(public_id="app_test_owner", display_name="Test app")
            session.add(self.application)
            session.flush()
            self.application_id = self.application.id
            session.add(ApplicationEnvironment(application_id=self.application_id, environment="test", enabled=True))
            for scope in self.scopes:
                session.add(ApplicationScope(
                    application_id=self.application_id,
                    environment="test",
                    scope=scope,
                ))
            session.flush()
            credential = ApiCredential(
                public_id=self.credential_public_id,
                application_id=self.application_id,
                environment="test",
                name="test",
                secret_hash=credential_digest(self.secret, self.pepper),
            )
            session.add(credential)
            session.flush()
            for scope in self.scopes:
                session.add(CredentialScope(
                    credential_id=credential.id,
                    application_id=self.application_id,
                    environment="test",
                    scope=scope,
                ))
            self.ride_product_id = "prd_ride_test"
            self.delivery_product_id = "prd_delivery_test"
            common_policy = {"quote_ttl_seconds": 300, "max_schedule_days": 60, "min_schedule_lead_minutes": 30}
            session.add_all([
                Product(
                    public_id=self.ride_product_id,
                    environment="test",
                    service_type="ride",
                    display_name="Synthetic ride",
                    currency="NGN",
                    timezone_name="Africa/Lagos",
                    capabilities={
                        "booking_modes": ["on_demand", "scheduled", "flexible_date"],
                        "booking_policy": {**common_policy, "dispatch_lead_minutes": 30},
                        "fare_table": {"recommended_minor": 500, "source": "test_fixture"},
                    },
                ),
                Product(
                    public_id=self.delivery_product_id,
                    environment="test",
                    service_type="delivery",
                    display_name="Synthetic delivery",
                    currency="NGN",
                    timezone_name="Africa/Lagos",
                    capabilities={
                        "package_constraints": {"length": 500, "width": 500, "height": 500, "weight_grams": 5000},
                        "booking_policy": common_policy,
                        "fare_table": {"recommended_minor": 600, "source": "test_fixture"},
                    },
                ),
            ])

    def tearDown(self):
        self.app.extensions["database_engine"].dispose()

    def headers(self, scope="rides:write", key="test-key"):
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Idempotency-Key": key,
            "Content-Type": "application/json",
        }

    def ride_estimate(self, mode="on_demand", **extra):
        body = {
            "product_id": self.ride_product_id,
            "booking_mode": mode,
            "pickup": {"latitude": 52.52, "longitude": 13.405},
            "dropoff": {"latitude": 52.51, "longitude": 13.39},
            **extra,
        }
        return self.client.post(
            "/api/ride-ops/v1/ride-estimates",
            json=body,
            headers=self.headers(key=f"quote-{secrets.token_hex(4)}"),
        )

    def delivery_quote(self, stops=None):
        return self.client.post(
            "/api/ride-ops/v1/delivery-quotes",
            json={
                "product_id": self.delivery_product_id,
                "stops": stops
                if stops is not None
                else [
                    {"latitude": 52.52, "longitude": 13.405, "address": "Sample warehouse"},
                    {"latitude": 52.51, "longitude": 13.39, "address": "Sample shop"},
                ],
                "package": {
                    "description": "Synthetic envelope",
                    "dimensions_mm": {"length": 240, "width": 160, "height": 20},
                    "weight_grams": 300,
                    "category": "documents",
                },
            },
            headers=self.headers(key=f"delivery-quote-{secrets.token_hex(4)}"),
        )

    def _drain_synthetic_jobs(self, limit=30):
        engine = self.app.extensions["database_engine"]
        for _ in range(limit):
            with Session(engine) as session, session.begin():
                session.query(OutboxJob).filter(OutboxJob.status == "pending").update(
                    {OutboxJob.run_at: datetime.now(timezone.utc)},
                    synchronize_session=False,
                )
            if not process_one(engine):
                break

    def _run_due_job(self, job_type, resource_id):
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            ride = session.scalar(select(Ride).where(Ride.public_id == resource_id))
            delivery = (
                None
                if ride is not None
                else session.scalar(select(Delivery).where(Delivery.public_id == resource_id))
            )
            resource = ride or delivery
            self.assertIsNotNone(resource)
            job = next(
                job
                for job in session.scalars(
                    select(OutboxJob).where(
                        OutboxJob.job_type == job_type,
                        OutboxJob.status == "pending",
                    )
                )
                if job.payload.get("ride_id", job.payload.get("delivery_id")) == resource_id
                and job.payload.get("expected_version") == resource.version
                and (
                    job.payload.get("expected_generation") is None
                    or job.payload["expected_generation"] == resource.schedule_generation
                )
            )
            target_job_id = job.id
            job.run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        for _ in range(10):
            self.assertTrue(process_one(engine))
            with Session(engine) as session:
                job = session.get(OutboxJob, target_job_id)
                if job.status == "completed":
                    return
                self.assertNotEqual(job.status, "dead_lettered")
        self.fail(f"Outbox job {job_type} for {resource_id} was not processed.")

    def _create_searching_ride(self, key="device-ride"):
        quote = self.ride_estimate()
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Requester"},
                "passenger": {"name": "Guest", "phone": "+2348031234567"},
            },
            headers=self.headers(key=key),
        )
        self.assertEqual(created.status_code, 202, created.json)
        ride_id = created.json["id"]
        with Session(self.app.extensions["database_engine"]) as session, session.begin():
            ride = session.scalar(select(Ride).where(Ride.public_id == ride_id))
            ride.status = "SEARCHING"  # Explicit test fixture for device-enrollment tests.
            self.assertEqual(ride.status, "SEARCHING")
        return ride_id

    def _enroll_device(self, ride_id, display_name="Test driver"):
        result = self.app.test_cli_runner().invoke(
            args=[
                "driver-device-enroll",
                "--ride-id",
                ride_id,
                "--display-name",
                display_name,
                "--vehicle-description",
                "Fixed test fixture vehicle",
                "--device-name",
                "Fixed test device",
            ]
        )
        self.assertEqual(result.exit_code, 0, result.output)
        return result.output.strip().splitlines()[-1]

    def test_demo_application_command_prints_one_time_api_key(self):
        result = self.app.test_cli_runner().invoke(args=["create-demo"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertRegex(result.output, r"(?m)^Application: app_[A-Za-z0-9_-]+$")
        self.assertRegex(
            result.output,
            r"(?m)^API key \(store securely; shown once\): sk_test_[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$",
        )

    def _fixed_location_test_payload(self, *, update_id=None, observed_at=None, **values):
        return {
            "update_id": update_id or str(uuid.uuid4()),
            "latitude": 52.5201,
            "longitude": 13.4051,
            "accuracy_meters": 8.5,
            "observed_at": observed_at or datetime.now(timezone.utc).isoformat(),
            **values,
        }

    def _insert_isolated_ride(self, *, application_id=None, environment="test"):
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            if application_id is None:
                application = Application(
                    public_id=f"app_{secrets.token_urlsafe(10)}",
                    display_name="Isolated synthetic application",
                )
                session.add(application)
                session.flush()
                application_id = application.id
            if session.get(ApplicationEnvironment, (application_id, environment)) is None:
                session.add(
                    ApplicationEnvironment(
                        application_id=application_id,
                        environment=environment,
                        enabled=True,
                    )
                )
                session.flush()
            product = Product(
                public_id=f"prd_ride_{secrets.token_urlsafe(8)}",
                environment=environment,
                service_type="ride",
                display_name="Synthetic isolated ride",
                currency="NGN",
                timezone_name="Africa/Lagos",
                capabilities={},
            )
            session.add(product)
            session.flush()
            pickup = {"latitude": 52.52, "longitude": 13.405, "address": None}
            dropoff = {"latitude": 52.51, "longitude": 13.39, "address": None}
            quote = RideEstimate(
                public_id=f"est_{secrets.token_urlsafe(8)}",
                application_id=application_id,
                environment=environment,
                product_id=product.id,
                status="consumed",
                booking_mode="on_demand",
                pickup=pickup,
                dropoff=dropoff,
                stops=[],
                distance_meters=1000,
                duration_seconds=300,
                recommended_fare_minor=500,
                currency="NGN",
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                consumed_at=datetime.now(timezone.utc),
            )
            session.add(quote)
            session.flush()
            ride = Ride(
                public_id=f"ride_{secrets.token_urlsafe(8)}",
                application_id=application_id,
                environment=environment,
                estimate_id=quote.id,
                product_id=product.id,
                booking_mode="on_demand",
                status="REQUESTED",
                requester={"name": "Test requester"},
                passenger={"name": "Synthetic passenger"},
                passenger_phone_ciphertext=b"synthetic-test-ciphertext",
                pickup=pickup,
                dropoff=dropoff,
                stops=[],
                recommended_fare_minor=500,
                offered_fare_minor=500,
                currency="NGN",
            )
            session.add(ride)
            session.flush()
            return ride.public_id

    def test_authentication_and_scope_enforcement(self):
        response = self.client.get("/api/ride-ops/v1/products")
        self.assertEqual(response.status_code, 401)
        limited = self.client.get(
            "/api/ride-ops/v1/products",
            headers={"Authorization": "Bearer " + self.api_key.replace("testkeyid1234", "differentid1234")},
        )
        self.assertEqual(limited.status_code, 401)

        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            row = session.scalar(select(CredentialScope).where(CredentialScope.scope == "products:read"))
            session.delete(row)
        denied = self.client.get("/api/ride-ops/v1/products", headers={"Authorization": f"Bearer {self.api_key}"})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json["meta"]["reason"], "insufficient_scope")

    def test_rate_limit_and_signed_filter_bound_product_cursor(self):
        self.app.config["RATE_LIMIT_PER_MINUTE"] = 1
        auth_headers = {"Authorization": f"Bearer {self.api_key}"}
        first = self.client.get("/api/ride-ops/v1/products?limit=1&service_type=ride", headers=auth_headers)
        self.assertEqual(first.status_code, 200)
        limited = self.client.get("/api/ride-ops/v1/products?limit=1&service_type=ride", headers=auth_headers)
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.headers["Retry-After"], "60")

        self.app.config["RATE_LIMIT_PER_MINUTE"] = 120
        first = self.client.get("/api/ride-ops/v1/products?limit=1", headers=auth_headers)
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json["cursors"]["next"] is not None)
        cursor = first.json["cursors"]["next"]
        next_page = self.client.get(f"/api/ride-ops/v1/products?limit=1&cursor={cursor}", headers=auth_headers)
        self.assertEqual(next_page.status_code, 200)
        self.assertEqual(len(next_page.json["products"]), 1)
        wrong_filter = self.client.get(
            f"/api/ride-ops/v1/products?limit=1&service_type=ride&cursor={cursor}",
            headers=auth_headers,
        )
        self.assertEqual(wrong_filter.status_code, 400)

    def test_rides_list_uses_signed_cursor_and_isolates_application_and_environment(self):
        ride_ids = []
        for index in range(3):
            quote = self.ride_estimate()
            created = self.client.post(
                "/api/ride-ops/v1/rides",
                json={
                    "estimate_id": quote.json["id"],
                    "requester": {"name": f"Requester {index}"},
                    "passenger": {"name": f"Guest {index}", "phone": "+2348031234567"},
                },
                headers=self.headers(key=f"list-ride-{index}"),
            )
            self.assertEqual(created.status_code, 202, created.json)
            ride_ids.append(created.json["id"])

        other_application_ride = self._insert_isolated_ride()
        live_ride = self._insert_isolated_ride(
            application_id=self.application_id,
            environment="live",
        )
        auth = {"Authorization": self.headers()["Authorization"]}
        first_page = self.client.get("/api/ride-ops/v1/rides?limit=2", headers=auth)
        self.assertEqual(first_page.status_code, 200, first_page.json)
        self.assertTrue(first_page.json["cursors"]["next"] is not None)
        self.assertEqual(len(first_page.json["rides"]), 2)
        self.assertNotIn("passenger_phone_ciphertext", first_page.json["rides"][0])
        self.assertNotIn("id", first_page.json["rides"][0]["passenger"])

        cursor = first_page.json["cursors"]["next"]
        second_page = self.client.get(f"/api/ride-ops/v1/rides?limit=2&cursor={cursor}", headers=auth)
        self.assertEqual(second_page.status_code, 200, second_page.json)
        self.assertIsNone(second_page.json["cursors"]["next"])
        listed_ids = [ride["id"] for ride in first_page.json["rides"] + second_page.json["rides"]]
        self.assertEqual(len(listed_ids), 3)
        self.assertEqual(set(listed_ids), set(ride_ids))
        self.assertNotIn(other_application_ride, listed_ids)
        self.assertNotIn(live_ride, listed_ids)

        invalid_cursor = self.client.get(
            f"/api/ride-ops/v1/rides?cursor={'A' if cursor[0] != 'A' else 'B'}{cursor[1:]}",
            headers=auth,
        )
        self.assertEqual(invalid_cursor.status_code, 400)
        self.assertEqual(invalid_cursor.json["meta"]["reason"], "invalid_cursor")
        for foreign_id in (other_application_ride, live_ride):
            hidden = self.client.get(f"/api/ride-ops/v1/rides/{foreign_id}", headers=auth)
            self.assertEqual(hidden.status_code, 404)
            self.assertEqual(hidden.json["meta"]["reason"], "resource_not_found")
            hidden_driver = self.client.get(f"/api/ride-ops/v1/rides/{foreign_id}/driver", headers=auth)
            self.assertEqual(hidden_driver.status_code, 404)
            hidden_location = self.client.get(f"/api/ride-ops/v1/rides/{foreign_id}/location", headers=auth)
            self.assertEqual(hidden_location.status_code, 404)

    def test_device_reported_location_ingestion_is_bound_and_retryable(self):
        ride_id = self._create_searching_ride("monitoring-ride")
        auth = {"Authorization": self.headers()["Authorization"]}
        missing = self.client.get("/api/ride-ops/v1/rides/ride_missing/driver", headers=auth)
        self.assertEqual(missing.status_code, 404)
        unassigned = self.client.get(f"/api/ride-ops/v1/rides/{ride_id}/driver", headers=auth)
        self.assertEqual(unassigned.status_code, 409)
        self.assertEqual(unassigned.json["meta"]["reason"], "ride_driver_unassigned")
        unavailable = self.client.get(f"/api/ride-ops/v1/rides/{ride_id}/location", headers=auth)
        self.assertEqual(unavailable.status_code, 409)
        self.assertEqual(unavailable.json["meta"]["reason"], "ride_driver_unassigned")

        payload = self._fixed_location_test_payload(accuracy_meters=500)
        unauthenticated = self.client.post(f"/api/ride-ops/v1/rides/{ride_id}/location", json=payload)
        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(unauthenticated.json["meta"]["reason"], "device_authentication_required")
        app_key_rejected = self.client.post(
            f"/api/ride-ops/v1/rides/{ride_id}/location",
            json=payload,
            headers=auth,
        )
        self.assertEqual(app_key_rejected.status_code, 401)

        device_token = self._enroll_device(ride_id)
        device_headers = {"Authorization": f"DriverDevice {device_token}"}
        with Session(self.app.extensions["database_engine"]) as session:
            ride = session.scalar(select(Ride).where(Ride.public_id == ride_id))
            self.assertEqual(ride.status, "DRIVER_ASSIGNED")
            transitions = list(
                session.scalars(
                    select(RideTransition)
                    .where(RideTransition.ride_id == ride.id)
                    .order_by(RideTransition.sequence)
                )
            )
            self.assertEqual(transitions[-1].actor, "operator")

        driver = self.client.get(f"/api/ride-ops/v1/rides/{ride_id}/driver", headers=auth)
        self.assertEqual(driver.status_code, 200)
        self.assertEqual(driver.json["display_name"], "Test driver")
        self.assertEqual(driver.json["source"], "operator_provided")
        self.assertNotIn("id", driver.json)
        self.assertNotIn("driver_id", str(driver.json))
        self.assertNotIn("device", str(driver.json).lower())
        self.assertNotIn("credential", str(driver.json).lower())
        no_report = self.client.get(f"/api/ride-ops/v1/rides/{ride_id}/location", headers=auth)
        self.assertEqual(no_report.status_code, 409)
        self.assertEqual(no_report.json["meta"]["reason"], "ride_location_unavailable")

        created = self.client.post(
            f"/api/ride-ops/v1/rides/{ride_id}/location",
            json=payload,
            headers=device_headers,
        )
        self.assertEqual(created.status_code, 201, created.json)
        self.assertEqual(created.json["location"]["latitude"], 52.5201)
        self.assertEqual(created.json["location"]["accuracy_meters"], 500)
        self.assertEqual(created.json["source"], "driver_device_reported")
        self.assertEqual(created.json["observed_at"], payload["observed_at"].replace("+00:00", "Z"))
        self.app.config["DRIVER_LOCATION_MAX_AGE_SECONDS"] = 0
        replay = self.client.post(
            f"/api/ride-ops/v1/rides/{ride_id}/location",
            json=payload,
            headers=device_headers,
        )
        self.app.config["DRIVER_LOCATION_MAX_AGE_SECONDS"] = 120
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.headers["Idempotent-Replayed"], "true")
        conflicting = self.client.post(
            f"/api/ride-ops/v1/rides/{ride_id}/location",
            json={**payload, "latitude": 51.5},
            headers=device_headers,
        )
        self.assertEqual(conflicting.status_code, 409)
        self.assertEqual(conflicting.json["meta"]["reason"], "idempotency_conflict")

        monitored = self.client.get(f"/api/ride-ops/v1/rides/{ride_id}/location", headers=auth)
        self.assertEqual(monitored.status_code, 200, monitored.json)
        self.assertEqual(monitored.json["location"], created.json["location"])
        self.assertIn("observed_at", monitored.json)
        self.assertIn("received_at", monitored.json)
        self.assertNotIn("synthetic", str(monitored.json).lower())
        self.assertNotIn("device_credential_id", str(monitored.json))
        status_body = {
            "update_id": str(uuid.uuid4()),
            "status": "DRIVER_ARRIVING",
        }
        status_response = self.client.post(
            f"/api/ride-ops/v1/rides/{ride_id}/status",
            json=status_body,
            headers=device_headers,
        )
        self.assertEqual(status_response.status_code, 202, status_response.json)
        status_retry = self.client.post(
            f"/api/ride-ops/v1/rides/{ride_id}/status",
            json=status_body,
            headers=device_headers,
        )
        self.assertEqual(status_retry.status_code, 200, status_retry.json)
        self.assertEqual(status_retry.headers["Idempotent-Replayed"], "true")
        invalid_skip = self.client.post(
            f"/api/ride-ops/v1/rides/{ride_id}/status",
            json={"update_id": str(uuid.uuid4()), "status": "COMPLETED"},
            headers=device_headers,
        )
        self.assertEqual(invalid_skip.status_code, 409)
        with Session(self.app.extensions["database_engine"]) as session:
            stored = list(session.scalars(select(RideLocationUpdate)))
            credentials = list(session.scalars(select(DriverDeviceCredential)))
            self.assertEqual(len(stored), 1)
            self.assertEqual(len(credentials), 1)
            self.assertNotIn(device_token.split(".")[1].encode(), credentials[0].secret_hash)

        foreign_ride = self._insert_isolated_ride()
        hidden = self.client.get(f"/api/ride-ops/v1/rides/{foreign_ride}/location", headers=auth)
        self.assertEqual(hidden.status_code, 404)
        live_ride = self._insert_isolated_ride(
            application_id=self.application_id,
            environment="live",
        )
        hidden_live = self.client.get(f"/api/ride-ops/v1/rides/{live_ride}/location", headers=auth)
        self.assertEqual(hidden_live.status_code, 404)
        wrong_ride = self.client.post(
            f"/api/ride-ops/v1/rides/{foreign_ride}/location",
            json=self._fixed_location_test_payload(),
            headers=device_headers,
        )
        self.assertEqual(wrong_ride.status_code, 403)
        self.assertEqual(wrong_ride.json["meta"]["reason"], "device_ride_mismatch")
        wrong_environment = self.client.post(
            f"/api/ride-ops/v1/rides/{live_ride}/location",
            json=self._fixed_location_test_payload(),
            headers=device_headers,
        )
        self.assertEqual(wrong_environment.status_code, 403)
        self.assertEqual(wrong_environment.json["meta"]["reason"], "device_ride_mismatch")

    def test_location_validation_order_freshness_and_terminal_rules(self):
        ride_id = self._create_searching_ride("location-validation")
        token = self._enroll_device(ride_id)
        device_headers = {"Authorization": f"DriverDevice {token}"}
        route = f"/api/ride-ops/v1/rides/{ride_id}/location"

        invalid_payloads = (
            {"latitude": 91},
            {"longitude": -181},
            {"accuracy_meters": 0},
            {"accuracy_meters": 500.1},
            {"observed_at": "not-a-timestamp"},
        )
        for index, change in enumerate(invalid_payloads):
            with self.subTest(change=change):
                response = self.client.post(
                    route,
                    json=self._fixed_location_test_payload(update_id=str(uuid.uuid4()), **change),
                    headers=device_headers,
                )
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json["meta"]["reason"], "invalid_location")

        old_time = datetime.now(timezone.utc) - timedelta(minutes=10)
        stale = self.client.post(
            route,
            json=self._fixed_location_test_payload(observed_at=old_time.isoformat()),
            headers=device_headers,
        )
        self.assertEqual(stale.status_code, 422)
        self.assertEqual(stale.json["meta"]["reason"], "stale_location_update")
        future = datetime.now(timezone.utc) + timedelta(minutes=2)
        future_response = self.client.post(
            route,
            json=self._fixed_location_test_payload(observed_at=future.isoformat()),
            headers=device_headers,
        )
        self.assertEqual(future_response.status_code, 422)
        self.assertEqual(future_response.json["meta"]["reason"], "invalid_location_timestamp")

        first_time = datetime.now(timezone.utc)
        first = self.client.post(
            route,
            json=self._fixed_location_test_payload(
                observed_at=first_time.isoformat(),
                accuracy_meters=500,
            ),
            headers=device_headers,
        )
        self.assertEqual(first.status_code, 201, first.json)
        self.assertEqual(first.json["location"]["accuracy_meters"], 500)
        older = self.client.post(
            route,
            json=self._fixed_location_test_payload(observed_at=(first_time - timedelta(seconds=1)).isoformat()),
            headers=device_headers,
        )
        self.assertEqual(older.status_code, 409)
        self.assertEqual(older.json["meta"]["reason"], "out_of_order_location_update")

        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            ride = session.scalar(select(Ride).where(Ride.public_id == ride_id))
            stored = session.scalar(select(RideLocationUpdate).where(RideLocationUpdate.ride_id == ride.id))
            stored.observed_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        app_auth = {"Authorization": self.headers()["Authorization"]}
        stale_read = self.client.get(route, headers=app_auth)
        self.assertEqual(stale_read.status_code, 409)
        self.assertEqual(stale_read.json["meta"]["reason"], "ride_location_unavailable")

        with Session(engine) as session, session.begin():
            ride = session.scalar(select(Ride).where(Ride.public_id == ride_id))
            ride.status = "COMPLETED"
            ride.terminal_at = datetime.now(timezone.utc)
        terminal_read = self.client.get(route, headers=app_auth)
        self.assertEqual(terminal_read.status_code, 409)
        self.assertEqual(terminal_read.json["meta"]["reason"], "ride_terminal")
        terminal_write = self.client.post(
            route,
            json=self._fixed_location_test_payload(observed_at=datetime.now(timezone.utc).isoformat()),
            headers=device_headers,
        )
        self.assertEqual(terminal_write.status_code, 409)
        self.assertEqual(terminal_write.json["meta"]["reason"], "ride_terminal")

    def test_metrics_are_authenticated_and_use_persisted_non_personal_observations(self):
        with Session(self.app.extensions["database_engine"]) as session, session.begin():
            session.add(
                RequestObservation(
                    environment="test",
                    source="public",
                    route="test_error_observation",
                    method="GET",
                    status_code=422,
                    latency_ms=1.0,
                    occurred_at=datetime.now(timezone.utc),
                )
            )
        self.client.get("/health/live")
        unauthorized = self.client.get("/internal/metrics")
        self.assertEqual(unauthorized.status_code, 401)
        response = self.client.get(
            "/internal/metrics",
            headers={"Authorization": "Bearer metrics-test-token"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('api_requests_in_window{environment="test",source="public",route="liveness",window_seconds="3600"}', response.text)
        self.assertIn("# TYPE api_requests_in_window gauge", response.text)
        self.assertIn("# TYPE api_request_errors_in_window gauge", response.text)
        self.assertIn("status 400 or higher", response.text)
        self.assertIn(
            'api_request_errors_in_window{environment="test",source="public",route="test_error_observation",window_seconds="3600"} 1',
            response.text,
        )
        self.assertNotIn("ride_dispatch_outcomes_total", response.text)
        self.assertNotIn("api_requests_total", response.text)
        self.assertIn('dispatch_provider_configured{service="ride",source="configuration"} 0', response.text)
        self.assertNotIn("passenger", response.text.lower())
        with Session(self.app.extensions["database_engine"]) as session:
            self.assertGreater(session.scalar(select(func.count()).select_from(RequestObservation)), 0)

    def test_browser_driver_client_requires_explicit_interaction(self):
        response = self.client.get("/driver-client")
        self.assertEqual(response.status_code, 200)
        self.assertIn("getCurrentPosition", response.text)
        self.assertIn('addEventListener("click"', response.text)
        self.assertNotIn("getCurrentPosition(async", response.text.split("addEventListener", 1)[0])

    def test_separate_quote_flows_and_quote_idempotency(self):
        request_body = {
            "product_id": self.ride_product_id,
            "booking_mode": "on_demand",
            "pickup": {"latitude": 52.52, "longitude": 13.405},
            "dropoff": {"latitude": 52.51, "longitude": 13.39},
        }
        headers = self.headers(key="same-ride-quote")
        created = self.client.post("/api/ride-ops/v1/ride-estimates", json=request_body, headers=headers)
        replayed = self.client.post("/api/ride-ops/v1/ride-estimates", json=request_body, headers=headers)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json, replayed.json)
        self.assertEqual(replayed.headers["Idempotent-Replayed"], "true")

        invalid_delivery_product = {**request_body, "product_id": self.delivery_product_id}
        invalid = self.client.post("/api/ride-ops/v1/ride-estimates", json=invalid_delivery_product, headers=self.headers(key="wrong-service"))
        self.assertEqual(invalid.status_code, 404)

        delivery = self.delivery_quote()
        self.assertEqual(delivery.status_code, 201)
        self.assertTrue(delivery.json["id"].startswith("dqt_"))
        self.assertEqual(delivery.json["service_type"], "delivery")

    def test_quote_fails_when_no_fare_table_is_configured(self):
        with Session(self.app.extensions["database_engine"]) as session, session.begin():
            product = session.scalar(select(Product).where(Product.public_id == self.ride_product_id))
            product.capabilities = {"booking_modes": ["on_demand"]}
        response = self.ride_estimate()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json["meta"]["reason"], "pricing_unconfigured")

    def test_idempotency_key_cannot_be_reused_for_a_different_payload(self):
        headers = self.headers(key="payload-bound-key")
        first_body = {
            "product_id": self.ride_product_id,
            "booking_mode": "on_demand",
            "pickup": {"latitude": 52.52, "longitude": 13.405},
            "dropoff": {"latitude": 52.51, "longitude": 13.39},
        }
        self.assertEqual(self.client.post("/api/ride-ops/v1/ride-estimates", json=first_body, headers=headers).status_code, 201)
        changed_body = {
            **first_body,
            "dropoff": {"latitude": 52.50, "longitude": 13.38},
        }
        conflict = self.client.post("/api/ride-ops/v1/ride-estimates", json=changed_body, headers=headers)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json["meta"]["reason"], "idempotency_key_reused")

    def test_ride_quote_consumption_is_atomic_and_replay_safe(self):
        quote = self.ride_estimate()
        self.assertEqual(quote.status_code, 201)
        self.assertIsNone(quote.json["distance_meters"])
        self.assertIsNone(quote.json["duration_seconds"])
        self.assertEqual(quote.json["route_source"], "unconfigured")
        self.assertEqual(quote.json["fare"]["source"], "test_fixture")
        create_body = {
            "estimate_id": quote.json["id"],
            "requester": {"name": "Business requester", "reference": "ref-1"},
            "passenger": {"name": "Guest passenger", "phone": "+2348031234567", "locale": "en"},
        }
        headers = self.headers(key="create-this-ride")
        created = self.client.post("/api/ride-ops/v1/rides", json=create_body, headers=headers)
        replayed = self.client.post("/api/ride-ops/v1/rides", json=create_body, headers=headers)
        self.assertEqual(created.status_code, 202)
        self.assertEqual(created.json, replayed.json)
        self.assertEqual(created.json["status"], "REQUESTED")
        self.assertEqual(created.json["requester"]["name"], "Business requester")
        self.assertEqual(created.json["passenger"]["name"], "Guest passenger")
        self.assertNotIn("phone", created.json["passenger"])

        reused = self.client.post(
            "/api/ride-ops/v1/rides",
            json=create_body,
            headers=self.headers(key="different-create-key"),
        )
        self.assertEqual(reused.status_code, 409)
        self.assertEqual(reused.json["meta"]["reason"], "quote_already_consumed")
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Event)), 1)
            # Creating a ride queues exactly one simulated dispatch, and nothing else.
            queued = session.scalars(select(OutboxJob)).all()
            self.assertEqual([job.job_type for job in queued], ["simulate_ride_dispatch"])

    def test_resources_are_not_visible_to_another_application(self):
        quote = self.ride_estimate()
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Requester"},
                "passenger": {"name": "Guest", "phone": "+2348031234567"},
            },
            headers=self.headers(key="owner-ride"),
        )
        other_secret = secrets.token_urlsafe(36)
        with Session(self.app.extensions["database_engine"]) as session, session.begin():
            other_application = Application(public_id="app_other_owner", display_name="Other app")
            session.add(other_application)
            session.flush()
            session.add(ApplicationEnvironment(application_id=other_application.id, environment="test", enabled=True))
            session.add_all(
                ApplicationScope(application_id=other_application.id, environment="test", scope=scope)
                for scope in self.scopes
            )
            session.flush()
            credential = ApiCredential(
                public_id="otherkeyid1234",
                application_id=other_application.id,
                environment="test",
                name="other",
                secret_hash=credential_digest(other_secret, self.pepper),
            )
            session.add(credential)
            session.flush()
            session.add_all(
                CredentialScope(
                    credential_id=credential.id,
                    application_id=other_application.id,
                    environment="test",
                    scope=scope,
                )
                for scope in self.scopes
            )
        other_key = f"sk_test_otherkeyid1234.{other_secret}"
        response = self.client.get(
            f"/api/ride-ops/v1/rides/{created.json['id']}",
            headers={"Authorization": f"Bearer {other_key}"},
        )
        self.assertEqual(response.status_code, 404)

    def test_expired_quotes_cannot_be_consumed(self):
        quote = self.ride_estimate()
        with Session(self.app.extensions["database_engine"]) as session, session.begin():
            row = session.scalar(select(RideEstimate).where(RideEstimate.public_id == quote.json["id"]))
            row.expires_at = row.expires_at.replace(year=row.expires_at.year - 1)
        response = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Requester"},
                "passenger": {"name": "Guest", "phone": "+2348031234567"},
            },
            headers=self.headers(key="expired-quote"),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["meta"]["reason"], "quote_expired")

    def test_scheduled_ride_binds_fixed_time_and_queues_dispatch(self):
        pickup_at = local_pickup_at(3, "14:00:00")
        quote = self.ride_estimate("scheduled", pickup_at=pickup_at, timezone="Africa/Lagos")
        self.assertEqual(quote.status_code, 201, quote.json)
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Requester"},
                "passenger": {"name": "Guest", "phone": "+2348031234567"},
            },
            headers=self.headers(key="scheduled-ride"),
        )
        self.assertEqual(created.status_code, 202, created.json)
        self.assertEqual(created.json["status"], "SCHEDULED")
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            job = session.scalar(select(OutboxJob).where(OutboxJob.job_type == "open_dispatch_window"))
            self.assertIsNone(job)

    def test_fixed_time_reschedule_invalidates_old_dispatch_job(self):
        first_pickup = local_pickup_at(3, "14:00:00")
        quote = self.ride_estimate("scheduled", pickup_at=first_pickup, timezone="Africa/Lagos")
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Requester"},
                "passenger": {"name": "Guest", "phone": "+2348031234567"},
            },
            headers=self.headers(key="scheduled-reschedule-create"),
        )
        ride_id = created.json["id"]
        second_pickup = local_pickup_at(4, "15:00:00")
        rescheduled = self.client.patch(
            f"/api/ride-ops/v1/rides/{ride_id}",
            json={"pickup_at": second_pickup, "timezone": "Africa/Lagos"},
            headers=self.headers(key="scheduled-reschedule"),
        )
        self.assertEqual(rescheduled.status_code, 200, rescheduled.json)
        self.assertEqual(rescheduled.json["status"], "SCHEDULED")
        self.assertEqual(
            datetime.fromisoformat(rescheduled.json["pickup_at"].replace("Z", "+00:00")),
            datetime.fromisoformat(second_pickup).astimezone(timezone.utc),
        )
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            self.assertEqual(
                session.scalar(select(func.count()).select_from(OutboxJob).where(
                    OutboxJob.job_type == "open_dispatch_window"
                )),
                0,
            )

    def test_flexible_ride_reschedules_from_scheduled_and_dispatch_window_until_search(self):
        booked_date = datetime.now(ZoneInfo("Africa/Lagos")).date() + timedelta(days=3)
        quote = self.ride_estimate(
            "flexible_date",
            booked_local_date=booked_date.isoformat(),
            timezone="Africa/Lagos",
        )
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+2348031234567"},
            },
            headers=self.headers(key="flexible-reschedule-create"),
        )
        ride_id = created.json["id"]
        notification_id = created.json["guest_notification_id"]
        notice = self.client.post(
            f"/api/ride-ops/v1/test/guest-notifications/{notification_id}/retrieve",
            json={},
            headers=self.headers(key="flexible-reschedule-notice"),
        )
        token = notice.json["guest_action_token"]
        selected = self.client.post(
            "/api/ride-ops/v1/guest-bookings/select-time",
            json={
                "local_date": booked_date.isoformat(),
                "local_time": "14:30:00",
                "timezone": "Africa/Lagos",
            },
            headers={
                "Authorization": f"GuestAction {token}",
                "Idempotency-Key": "flexible-reschedule-selection",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(selected.status_code, 200, selected.json)
        self._run_due_job("schedule_flexible_ride", ride_id)
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            ride = session.scalar(select(Ride).where(Ride.public_id == ride_id))
            self.assertEqual(ride.status, "SCHEDULED")

        pickup_two = local_pickup_at(4, "15:00:00")
        scheduled_reschedule = self.client.patch(
            f"/api/ride-ops/v1/rides/{ride_id}",
            json={"pickup_at": pickup_two, "timezone": "Africa/Lagos"},
            headers=self.headers(key="flexible-reschedule-scheduled"),
        )
        self.assertEqual(scheduled_reschedule.status_code, 200, scheduled_reschedule.json)
        self.assertEqual(scheduled_reschedule.json["status"], "SCHEDULED")

        with Session(engine) as session, session.begin():
            ride = session.scalar(select(Ride).where(Ride.public_id == ride_id))
            ride.status = "DISPATCH_WINDOW_OPEN"  # Operator-state fixture for cutoff coverage.
            self.assertEqual(ride.status, "DISPATCH_WINDOW_OPEN")
        pickup_three = local_pickup_at(5, "16:00:00")
        dispatch_reschedule = self.client.patch(
            f"/api/ride-ops/v1/rides/{ride_id}",
            json={"pickup_at": pickup_three, "timezone": "Africa/Lagos"},
            headers=self.headers(key="flexible-reschedule-dispatch-open"),
        )
        self.assertEqual(dispatch_reschedule.status_code, 200, dispatch_reschedule.json)
        self.assertEqual(dispatch_reschedule.json["status"], "SCHEDULED")

        with Session(engine) as session, session.begin():
            ride = session.scalar(select(Ride).where(Ride.public_id == ride_id))
            ride.status = "SEARCHING"
        searching_reschedule = self.client.patch(
            f"/api/ride-ops/v1/rides/{ride_id}",
            json={
                "pickup_at": local_pickup_at(6, "17:00:00"),
                "timezone": "Africa/Lagos",
            },
            headers=self.headers(key="flexible-reschedule-searching"),
        )
        self.assertEqual(searching_reschedule.status_code, 409)
        self.assertEqual(searching_reschedule.json["meta"]["reason"], "ride_not_reschedulable")

    def test_flexible_guest_capability_is_retrieved_once_and_redeemed_once(self):
        booked_date = datetime.now(ZoneInfo("Africa/Lagos")).date() + timedelta(days=3)
        quote = self.ride_estimate(
            "flexible_date",
            booked_local_date=booked_date.isoformat(),
            timezone="Africa/Lagos",
        )
        self.assertEqual(quote.status_code, 201, quote.json)
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+2348031234567"},
            },
            headers=self.headers(key="flexible-ride"),
        )
        self.assertEqual(created.status_code, 202, created.json)
        self.assertEqual(created.json["status"], "FLEXIBLE_BOOKING_OPEN")
        notification_id = created.json["guest_notification_id"]
        retrieve = self.client.post(
            f"/api/ride-ops/v1/test/guest-notifications/{notification_id}/retrieve",
            json={},
            headers=self.headers(key="retrieve-notification"),
        )
        self.assertEqual(retrieve.status_code, 200, retrieve.json)
        token = retrieve.json["guest_action_token"]
        retrieve_replay = self.client.post(
            f"/api/ride-ops/v1/test/guest-notifications/{notification_id}/retrieve",
            json={},
            headers=self.headers(key="retrieve-notification"),
        )
        self.assertEqual(retrieve_replay.json, retrieve.json)
        self.assertEqual(retrieve_replay.headers["Idempotent-Replayed"], "true")

        selection = {
            "local_date": booked_date.isoformat(),
            "local_time": "14:30:00",
            "timezone": "Africa/Lagos",
        }
        guest_headers = {
            "Authorization": f"GuestAction {token}",
            "Idempotency-Key": "guest-time-choice",
            "Content-Type": "application/json",
        }
        selected = self.client.post("/api/ride-ops/v1/guest-bookings/select-time", json=selection, headers=guest_headers)
        self.assertEqual(selected.status_code, 200, selected.json)
        self.assertEqual(selected.json["status"], "FLEXIBLE_TIME_SELECTED")
        replayed = self.client.post("/api/ride-ops/v1/guest-bookings/select-time", json=selection, headers=guest_headers)
        self.assertEqual(replayed.json, selected.json)
        self.assertEqual(replayed.headers["Idempotent-Replayed"], "true")

        wrong_key = {**guest_headers, "Idempotency-Key": "second-redemption"}
        rejected = self.client.post("/api/ride-ops/v1/guest-bookings/select-time", json=selection, headers=wrong_key)
        self.assertEqual(rejected.status_code, 401)
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            schedule_job_row = next(
                job
                for job in session.scalars(
                    select(OutboxJob).where(OutboxJob.job_type == "schedule_flexible_ride")
                )
                if job.payload["ride_id"] == created.json["id"]
            )
            schedule_job_row.run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.assertTrue(process_one(engine))
        with Session(engine) as session:
            ride = session.scalar(select(Ride).where(Ride.public_id == created.json["id"]))
            self.assertEqual(ride.status, "SCHEDULED")
            dispatch_jobs = list(session.scalars(
                select(OutboxJob).where(OutboxJob.job_type == "open_dispatch_window")
            ))
            self.assertEqual(dispatch_jobs, [])

    def test_the_worker_simulates_the_dispatch_and_says_so(self):
        """The dispatch is simulated, and every part of it says so.

        The product no longer leaves a ride pending and invents nothing: it
        simulates a driver responding and a ride progressing. What it must not
        do is pretend any of that was real.
        """
        engine = self.app.extensions["database_engine"]
        quote = self.ride_estimate()
        ride_response = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Requester"},
                "passenger": {"name": "Guest", "phone": "+2348031234567"},
            },
            headers=self.headers(key="worker-ride"),
        )
        self.assertEqual(ride_response.status_code, 202)
        ride_id = ride_response.json["id"]
        self._drain_synthetic_jobs()

        with Session(engine) as session:
            ride = session.scalar(select(Ride).where(Ride.public_id == ride_id))
            self.assertNotEqual(ride.status, "REQUESTED")
            # The driver summary is a simulated one, and it says so.
            driver = session.scalar(select(Driver))
            self.assertEqual(driver.source, "simulation")
            # No device reported a location, because none did.
            self.assertEqual(
                session.scalar(select(func.count()).select_from(RideLocationUpdate)), 0
            )
            ride_events = list(
                session.scalars(
                    select(Event).where(Event.resource_id == ride_id).order_by(Event.sequence)
                )
            )
            self.assertGreater(len(ride_events), 1)
            self.assertEqual(ride_events[0].event_type, "ride.requested")

        # The representation says the dispatch is simulated, and the driver
        # summary says it is a simulation too.
        read = self.client.get(
            f"/api/ride-ops/v1/rides/{ride_id}", headers=self.headers(key="read")
        )
        self.assertTrue(read.json["dispatch"]["simulated"])
        self.assertEqual(read.json["dispatch"]["mode"], "simulated")
        # A completed ride does not hand out a driver, and that refusal is
        # the same one a real ride would give.
        driver_read = self.client.get(
            f"/api/ride-ops/v1/rides/{ride_id}/driver", headers=self.headers(key="driver")
        )
        self.assertEqual(driver_read.status_code, 409)
        self.assertEqual(driver_read.json["meta"]["reason"], "ride_terminal")

    def test_the_worker_simulates_a_delivery_and_says_so(self):
        engine = self.app.extensions["database_engine"]
        quote = self.delivery_quote()
        delivery_response = self.client.post(
            "/api/ride-ops/v1/deliveries",
            json={
                "quote_id": quote.json["id"],
                "requester": {"name": "Business"},
                "sender": {"name": "Sender", "phone": "+2348031234567"},
                "recipient": {"name": "Recipient", "phone": "+2348031234568"},
            },
            headers=self.headers(key="worker-delivery"),
        )
        self.assertEqual(delivery_response.status_code, 202)
        delivery_id = delivery_response.json["id"]
        self._drain_synthetic_jobs()
        with Session(engine) as session:
            delivery = session.scalar(
                select(Delivery).where(Delivery.public_id == delivery_id)
            )
            self.assertNotEqual(delivery.status, "REQUESTED")
            self.assertEqual(delivery.status, "DELIVERED")
            self.assertEqual(delivery.dispatch_state, "completed")
            self.assertEqual(delivery.agreed_fare_minor, delivery.offered_fare_minor)
            offers = session.scalars(
                select(DeliveryOffer).where(DeliveryOffer.delivery_id == delivery.id)
            ).all()
            self.assertGreaterEqual(len(offers), 1)
            self.assertEqual(
                session.scalar(select(func.count()).select_from(DeliveryCourierAssignment)),
                1,
            )
        read = self.client.get(
            f"/api/ride-ops/v1/deliveries/{delivery_id}",
            headers=self.headers(key="read"),
        )
        self.assertTrue(read.json["dispatch"]["simulated"])
        self.assertEqual(read.json["dispatch"]["mode"], "simulated")

    def test_delivery_scenario_fixtures_are_not_accepted_by_runtime(self):
        response = self.client.post(
            "/api/ride-ops/v1/delivery-quotes",
            json={
                "product_id": self.delivery_product_id,
                "stops": [{"latitude": 52.52, "longitude": 13.405}],
                "package": {
                    "dimensions_mm": {"length": 100, "width": 100, "height": 100},
                    "weight_grams": 100,
                },
                "scenario": "no_courier",
            },
            headers=self.headers(scope="delivery_quotes:write"),
        )
        self.assertEqual(response.status_code, 422)

    def test_delivery_creation_is_a_distinct_resource_and_can_be_cancelled_pre_handoff(self):
        quote = self.delivery_quote()
        created = self.client.post(
            "/api/ride-ops/v1/deliveries",
            json={
                "quote_id": quote.json["id"],
                "requester": {"name": "Business"},
                "sender": {"name": "Sender", "phone": "+2348031234567"},
                "recipient": {"name": "Recipient", "phone": "+2348031234568"},
            },
            headers=self.headers(key="create-delivery"),
        )
        self.assertEqual(created.status_code, 202, created.json)
        self.assertEqual(created.json["service_type"], "delivery")
        self.assertEqual(created.json["status"], "REQUESTED")
        self.assertNotIn("phone", created.json["sender"])
        delivery_id = created.json["id"]
        fetched = self.client.get(
            f"/api/ride-ops/v1/deliveries/{delivery_id}",
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        self.assertEqual(fetched.status_code, 200)
        cancelled = self.client.patch(
            f"/api/ride-ops/v1/deliveries/{delivery_id}",
            json={"status": "cancelled"},
            headers=self.headers(key="cancel-delivery"),
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json["status"], "CANCELLED")

    def test_events_are_tenant_scoped_and_paginated(self):
        quote = self.ride_estimate()
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Requester", "email": "private@example.invalid"},
                "passenger": {"name": "Guest", "phone": "+2348031234567"},
            },
            headers=self.headers(key="event-ride"),
        )
        ride_id = created.json["id"]
        self.client.patch(
            f"/api/ride-ops/v1/rides/{ride_id}",
            json={"status": "cancelled"},
            headers=self.headers(key="event-cancel"),
        )
        first = self.client.get(
            "/api/ride-ops/v1/events?resource_type=ride&limit=1",
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json["events"][0]["type"], "ride.cancelled")
        self.assertTrue(first.json["cursors"]["next"] is not None)
        self.assertNotIn("passenger", first.json["events"][0])
        second = self.client.get(
            f"/api/ride-ops/v1/events?resource_type=ride&limit=1&cursor={first.json["cursors"]["next"]}",
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json["events"][0]["type"], "ride.requested")


if __name__ == "__main__":
    unittest.main()
