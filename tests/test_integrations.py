"""Tests for the downstream adapters, webhook delivery, and operational policy."""

import base64
import hashlib
import hmac
import json
import secrets
import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from indrive_ops import create_app
from indrive_ops.auth import credential_digest
from indrive_ops.config import ConfigurationError, validate_configuration
from indrive_ops.db import (
    ApiCredential,
    Application,
    ApplicationEnvironment,
    ApplicationScope,
    CredentialScope,
    Driver,
    Event,
    GuestAction,
    OutboxJob,
    Product,
    ProviderCallOutcome,
    RetentionAuditRecord,
    Ride,
    RideEstimate,
    RideOffer,
    RideTransition,
    WebhookDelivery,
    WebhookDeliveryAttempt,
    WebhookSecretVersion,
)
from indrive_ops.providers.base import (
    BookingReceipt,
    DriverOffer,
    NotificationReceipt,
    ProviderOutcomeUncertain,
)
from indrive_ops.providers.registry import ProviderBundle
from indrive_ops.worker import process_one
from indrive_ops.webhooks import retry_delay_seconds, validate_endpoint_url


def local_pickup_at(days_ahead: int, local_time: str, zone_name: str = "Europe/Berlin") -> str:
    """Render a local wall-clock time with the offset that zone uses on that day."""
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


class InMemoryRedis:
    def __init__(self):
        self.counters = {}

    def eval(self, _script, _key_count, key):
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def ttl(self, _key):
        return 60


class FakeInDriveProvider:
    """A downstream booking system that records what it was asked to do."""

    def __init__(self, *, status="accepted", driver=None, submit_error=None, offers=None):
        self.name = "indrive"
        self.is_external = True
        self.submissions = []
        self.fetched = []
        self.cancellations = []
        self.reschedules = []
        self.status = status
        self.driver = driver
        self.submit_error = submit_error
        self.offers = list(offers or [])
        self.notifications = []

    def list_ride_products(self, environment):
        return []

    def estimate_ride(self, request):  # pragma: no cover - not used here
        raise AssertionError("not used")

    def submit_booking(self, request):
        self.submissions.append(request)
        if self.submit_error is not None:
            raise self.submit_error
        return BookingReceipt(
            external_booking_id="indrive-booking-1",
            status=self.status,
            source="indrive_booking",
            provider_status=self.status,
            driver=self.driver,
            offers=list(self.offers),
        )

    def fetch_booking(self, reference):
        self.fetched.append(reference)
        return BookingReceipt(
            external_booking_id="indrive-booking-1",
            status=self.status,
            source="indrive_booking",
            provider_status=self.status,
            driver=self.driver,
            offers=list(self.offers),
        )

    def send_notification(self, request):
        self.notifications.append(request)
        return NotificationReceipt(
            external_message_id="indrive-message-1",
            status="accepted",
            source="indrive_messaging",
        )

    def cancel_booking(self, reference, idempotency_key):
        self.cancellations.append((reference, idempotency_key))
        return BookingReceipt(
            external_booking_id="indrive-booking-1",
            status="cancelled",
            source="indrive_booking",
            provider_status="cancelled",
        )

    def reschedule_booking(self, reference, pickup_at, idempotency_key):
        self.reschedules.append((reference, pickup_at, idempotency_key))
        return BookingReceipt(
            external_booking_id="indrive-booking-1",
            status="accepted",
            source="indrive_booking",
            provider_status="scheduled",
        )


class WebhookTestsBase(unittest.TestCase):
    scopes = {
        "products:read",
        "ride_estimates:write",
        "rides:read",
        "rides:write",
        "events:read",
        "webhooks:read",
        "webhooks:write",
    }
    secret = secrets.token_urlsafe(36)
    credential_public_id = "integrationkey1234"
    api_key = f"sk_test_{credential_public_id}.{secret}"
    pepper = "integration-credential-pepper"
    encryption_key = base64.urlsafe_b64encode(b"g" * 32).decode()
    webhook_key = base64.urlsafe_b64encode(b"w" * 32).decode()

    def build_app(self, **overrides):
        settings = {
            "TESTING": True,
            "DATABASE_URL": "sqlite+pysqlite:///:memory:",
            "REDIS_CLIENT": InMemoryRedis(),
            "AUTO_CREATE_SCHEMA": True,
            "CREDENTIAL_PEPPER": self.pepper,
            "GUEST_TOKEN_ENCRYPTION_KEY": self.encryption_key,
            "WEBHOOK_SECRET_ENCRYPTION_KEY": self.webhook_key,
            "METRICS_TOKEN": "metrics-test-token",
            "WEBHOOK_ALLOW_PRIVATE_TARGETS": True,
        }
        settings.update(overrides)
        app = create_app(settings)
        self.client = app.test_client()
        engine = app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            application = Application(public_id="app_integration", display_name="Integration app")
            session.add(application)
            session.flush()
            self.application_id = application.id
            session.add(
                ApplicationEnvironment(application_id=self.application_id, environment="test", enabled=True)
            )
            for scope in self.scopes:
                session.add(
                    ApplicationScope(
                        application_id=self.application_id,
                        environment="test",
                        scope=scope,
                    )
                )
            session.flush()
            credential = ApiCredential(
                public_id=self.credential_public_id,
                application_id=self.application_id,
                environment="test",
                name="integration",
                secret_hash=credential_digest(self.secret, self.pepper),
            )
            session.add(credential)
            session.flush()
            for scope in self.scopes:
                session.add(
                    CredentialScope(
                        credential_id=credential.id,
                        application_id=self.application_id,
                        environment="test",
                        scope=scope,
                    )
                )
            self.product_id = "prd_ride_integration"
            session.add(
                Product(
                    public_id=self.product_id,
                    environment="test",
                    service_type="ride",
                    display_name="Integration ride",
                    currency="EUR",
                    timezone_name="Europe/Berlin",
                    capabilities={
                        "booking_modes": ["on_demand", "scheduled", "flexible_date"],
                        "stops_supported": True,
                        "fare_table": {
                            "recommended_minor": 500,
                            "source": "test_fixture",
                            "version": "2026-10-01",
                        },
                        "booking_policy": {
                            "quote_ttl_seconds": 300,
                            "max_schedule_days": 90,
                            "min_schedule_lead_minutes": 30,
                            "flexible_booking_expiry_hours": 24,
                        },
                    },
                )
            )
        return app

    def tearDown(self):
        app = getattr(self, "app", None)
        if app is None:
            return
        engine = app.extensions.get("database_engine")
        if engine is not None:
            engine.dispose()

    def headers(self, key: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Idempotency-Key": key,
            "Content-Type": "application/json",
        }

    def ride_estimate(self, mode="on_demand", **extra):
        body = {
            "product_id": self.product_id,
            "booking_mode": mode,
            "pickup": {"latitude": 52.52, "longitude": 13.405},
            "dropoff": {"latitude": 52.51, "longitude": 13.39},
        }
        body.update(extra)
        return self.client.post(
            "/api/ride-ops/v1/ride-estimates",
            json=body,
            headers=self.headers(key=f"estimate-{secrets.token_urlsafe(8)}"),
        )

    def create_ride(self, key=None):
        quote = self.ride_estimate()
        self.assertEqual(quote.status_code, 201, quote.json)
        response = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
            },
            headers=self.headers(key=key or f"ride-{secrets.token_urlsafe(8)}"),
        )
        self.assertEqual(response.status_code, 202, response.json)
        return response.json

    def register_webhook(self, url, event_types=("ride.*",), key=None):
        return self.client.post(
            "/api/ride-ops/v1/webhooks",
            json={"url": url, "event_types": list(event_types)},
            headers=self.headers(key=key or f"wh-{secrets.token_urlsafe(8)}"),
        )


class WebhookTargetValidationTests(WebhookTestsBase):
    def setUp(self):
        self.app = self.build_app(WEBHOOK_ALLOW_PRIVATE_TARGETS=False)

    def test_https_is_required(self):
        response = self.register_webhook("http://example.invalid/hook")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json["meta"]["reason"], "invalid_webhook_target")

    def test_private_targets_are_refused(self):
        response = self.register_webhook("https://127.0.0.1/hook")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json["meta"]["reason"], "invalid_webhook_target")

    def test_private_network_targets_are_refused(self):
        response = self.register_webhook("https://192.168.1.10/hook")
        self.assertEqual(response.status_code, 422)

    def test_credentials_in_the_url_are_refused(self):
        response = self.register_webhook("https://user:pass@example.invalid/hook")
        self.assertEqual(response.status_code, 422)

    def test_unknown_event_types_are_refused(self):
        response = self.register_webhook("https://example.invalid/hook", event_types=("ride.teleported",))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json["meta"]["details"][0]["fields"][0], "event_types")

    def test_non_standard_ports_are_refused(self):
        response = self.register_webhook("https://example.invalid:8443/hook")
        self.assertEqual(response.status_code, 422)

    def test_validation_helper_rejects_private_resolution(self):
        with self.assertRaises(Exception):
            validate_endpoint_url("https://192.168.1.10/hook")


class WebhookDeliveryTests(WebhookTestsBase):
    def setUp(self):
        self.app = self.build_app()
        self.sent = []

    def _fake_request(self, url, *, method="GET", headers=None, body=None, **kwargs):
        self.sent.append({"url": url, "headers": headers or {}, "body": body or b""})
        from indrive_ops.http import HttpResponse

        return HttpResponse(status=200, body=b'{"ok":true}')

    def test_endpoint_creation_returns_the_secret_once(self):
        response = self.register_webhook("https://example.invalid/hook")
        self.assertEqual(response.status_code, 201, response.json)
        secret = response.json["signing_secret"]
        self.assertTrue(secret)

        listed = self.client.get("/api/ride-ops/v1/webhooks", headers=self.headers(key="list"))
        self.assertEqual(listed.status_code, 200)
        self.assertNotIn("signing_secret", listed.json["webhooks"][0])

    def test_events_fan_out_only_to_subscribed_endpoints(self):
        self.register_webhook("https://example.invalid/ride-hook", event_types=("ride.requested",))
        self.register_webhook("https://example.invalid/other-hook", event_types=("delivery.*",))
        ride = self.create_ride()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            deliveries = session.scalars(select(WebhookDelivery)).all()
            self.assertEqual(len(deliveries), 1)
            self.assertEqual(deliveries[0].resource_id, ride["id"])

    def test_delivery_signs_the_exact_stored_bytes(self):
        import indrive_ops.webhook_service as webhook_service

        self.register_webhook("https://example.invalid/hook", event_types=("ride.*",))
        self.create_ride()
        original = webhook_service.request
        webhook_service.request = self._fake_request
        try:
            with self.app.app_context():
                self.assertTrue(process_one(self.app.extensions["database_engine"]))
        finally:
            webhook_service.request = original

        self.assertEqual(len(self.sent), 1)
        request = self.sent[0]
        engine = self.app.extensions["database_engine"]
        with self.app.app_context():
            with Session(engine) as session:
                delivery = session.scalar(select(WebhookDelivery))
                attempt = session.scalar(select(WebhookDeliveryAttempt))
                self.assertEqual(delivery.status, "succeeded")
                self.assertEqual(attempt.outcome, "succeeded")
                self.assertEqual(attempt.http_status, 200)
                event = session.get(Event, delivery.event_id)
                self.assertEqual(request["body"], event.body_bytes)
                version = session.scalar(
                    select(WebhookSecretVersion).where(
                        WebhookSecretVersion.endpoint_id == delivery.endpoint_id
                    )
                )
                from indrive_ops.crypto import decrypt_webhook_secret

                secret = decrypt_webhook_secret(version.secret_ciphertext)
            timestamp = request["headers"]["X-InDrive-Signature-Timestamp"]
            expected = hmac.new(
                secret.encode(), timestamp.encode() + b"." + request["body"], hashlib.sha256
            ).hexdigest()
            self.assertEqual(request["headers"]["X-InDrive-Signature"], f"v1={expected}")

    def test_failed_delivery_is_retried_and_can_be_dead_lettered(self):
        import indrive_ops.webhook_service as webhook_service

        self.app.config["WEBHOOK_MAX_ATTEMPTS"] = 2
        self.app.config["WEBHOOK_RETRY_BASE_SECONDS"] = 0
        self.register_webhook("https://example.invalid/hook", event_types=("ride.*",))
        self.create_ride()

        def failing_request(url, *, method="GET", headers=None, body=None, **kwargs):
            from indrive_ops.http import HttpResponse

            return HttpResponse(status=500, body=b"boom")

        original = webhook_service.request
        webhook_service.request = failing_request
        try:
            with self.app.app_context():
                for _ in range(4):
                    process_one(self.app.extensions["database_engine"])
        finally:
            webhook_service.request = original

        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            delivery = session.scalar(select(WebhookDelivery))
            self.assertEqual(delivery.status, "dead_lettered")
            self.assertEqual(delivery.attempt_count, 2)
            self.assertEqual(delivery.last_error_code, "http_500")
            attempts = session.scalars(
                select(WebhookDeliveryAttempt).order_by(WebhookDeliveryAttempt.attempt_number)
            ).all()
            self.assertEqual(len(attempts), 2)
            self.assertTrue(all(attempt.outcome == "http_error" for attempt in attempts))

    def test_dead_lettered_delivery_can_be_replayed(self):
        import indrive_ops.webhook_service as webhook_service

        self.app.config["WEBHOOK_MAX_ATTEMPTS"] = 1
        self.register_webhook("https://example.invalid/hook", event_types=("ride.*",))
        self.create_ride()

        def failing_request(url, *, method="GET", headers=None, body=None, **kwargs):
            from indrive_ops.http import HttpResponse

            return HttpResponse(status=500, body=b"boom")

        original = webhook_service.request
        webhook_service.request = failing_request
        try:
            with self.app.app_context():
                process_one(self.app.extensions["database_engine"])
        finally:
            webhook_service.request = original

        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            delivery = session.scalar(select(WebhookDelivery))
            self.assertEqual(delivery.status, "dead_lettered")
            delivery_id = delivery.public_id

        webhook_id = self.client.get("/api/ride-ops/v1/webhooks", headers=self.headers(key="list")).json["webhooks"][0]["id"]
        replay = self.client.post(
            f"/api/ride-ops/v1/webhooks/{webhook_id}/deliveries/{delivery_id}/replay",
            json={},
            headers=self.headers(key="replay"),
        )
        self.assertEqual(replay.status_code, 202, replay.json)
        self.assertEqual(replay.json["status"], "pending")
        self.assertEqual(replay.json["attempt_count"], 0)

    def test_deliveries_are_listed_for_inspection(self):
        self.register_webhook("https://example.invalid/hook", event_types=("ride.*",))
        self.create_ride()
        webhook_id = self.client.get("/api/ride-ops/v1/webhooks", headers=self.headers(key="list")).json["webhooks"][0]["id"]
        response = self.client.get(
            f"/api/ride-ops/v1/webhooks/{webhook_id}/deliveries",
            headers=self.headers(key="deliveries"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(len(response.json["deliveries"]), 1)
        self.assertEqual(response.json["deliveries"][0]["status"], "pending")


class DownstreamBookingTests(WebhookTestsBase):
    def setUp(self):
        self.app = self.build_app()
        self.fake = FakeInDriveProvider()
        self.app.extensions["providers"] = ProviderBundle(
            name="indrive",
            pricing=self.app.extensions["providers"].pricing,
            catalogue=self.app.extensions["providers"].catalogue,
            booking=self.fake,
            notifications=self.fake,
        )

    def test_ride_creation_queues_a_downstream_submission(self):
        ride = self.create_ride()
        self.assertEqual(ride["booking"]["provider"], "indrive")
        self.assertEqual(ride["booking"]["state"], "pending")
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            job = session.scalar(
                select(OutboxJob).where(OutboxJob.job_type == "submit_ride_booking")
            )
            self.assertIsNotNone(job)

    def test_submission_records_the_downstream_booking_identifier(self):
        ride = self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Ride).where(Ride.public_id == ride["id"]))
            self.assertEqual(row.booking_state, "submitted")
            self.assertEqual(row.provider_booking_id, "indrive-booking-1")
            outcome = session.scalar(select(ProviderCallOutcome))
            self.assertEqual(outcome.status, "succeeded")
            self.assertEqual(outcome.operation, "submit_booking")

    def test_submission_uses_a_stable_idempotency_key(self):
        ride = self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        self.assertEqual(len(self.fake.submissions), 1)
        self.assertEqual(self.fake.submissions[0].idempotency_key, f"ride:{ride['id']}")

    def test_uncertain_outcome_is_reconciled_and_not_resubmitted(self):
        self.fake.submit_error = ProviderOutcomeUncertain("no answer")
        ride = self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Ride).where(Ride.public_id == ride["id"]))
            self.assertEqual(row.booking_state, "uncertain")
            self.assertEqual(row.booking_error_code, "provider_outcome_uncertain")

        # The next unit of work must be a reconciliation, not a second submission.
        self._make_reconciliation_due()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        self.assertEqual(len(self.fake.submissions), 1)
        self.assertGreaterEqual(len(self.fake.fetched), 1)

    def _make_reconciliation_due(self):
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            job = session.scalar(
                select(OutboxJob).where(OutboxJob.job_type == "reconcile_ride_booking")
            )
            self.assertIsNotNone(job)
            job.run_at = datetime.now(timezone.utc) - timedelta(seconds=1)

    def test_provider_status_drives_the_ride_state_machine(self):
        self.fake.status = "driver_arrived"
        ride = self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Ride).where(Ride.public_id == ride["id"]))
            self.assertEqual(row.status, "DRIVER_ARRIVED")
            transitions = session.scalars(
                select(RideTransition).where(RideTransition.ride_id == row.id)
            ).all()
            actor = [t.actor for t in transitions]
            self.assertIn("provider", actor)

    def test_provider_assignment_creates_a_driver_summary(self):
        self.fake.status = "driver_assigned"
        self.fake.driver = {"display_name": "inDrive driver 42", "vehicle": {"description": "inDrive"}}
        ride = self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Ride).where(Ride.public_id == ride["id"]))
            self.assertEqual(row.status, "DRIVER_ASSIGNED")
            driver = session.scalar(select(Driver))
            self.assertEqual(driver.display_name, "inDrive driver 42")
            self.assertEqual(driver.source, "provider_supplied")

    def test_passenger_phone_is_not_forwarded_downstream(self):
        self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        self.assertNotIn("phone", self.fake.submissions[0].passenger)

    def test_cancellation_is_propagated_to_the_downstream_booking(self):
        ride = self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        cancelled = self.client.patch(
            f"/api/ride-ops/v1/rides/{ride['id']}",
            json={"status": "cancelled"},
            headers=self.headers(key="cancel"),
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.json)
        self.assertEqual(cancelled.json["status"], "CANCELLED")
        self.assertEqual(cancelled.json["booking"]["state"], "cancelling")
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        self.assertEqual(len(self.fake.cancellations), 1)
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Ride).where(Ride.public_id == ride["id"]))
            self.assertEqual(row.booking_state, "cancelled")

    def test_reschedule_is_propagated_to_the_downstream_booking(self):
        pickup_at = local_pickup_at(3, "14:00:00")
        quote = self.ride_estimate("scheduled", pickup_at=pickup_at, timezone="Europe/Berlin")
        self.assertEqual(quote.status_code, 201, quote.json)
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
            },
            headers=self.headers(key="scheduled-for-reschedule"),
        )
        ride_id = created.json["id"]
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        new_pickup = local_pickup_at(4, "15:00:00")
        rescheduled = self.client.patch(
            f"/api/ride-ops/v1/rides/{ride_id}",
            json={"pickup_at": new_pickup, "timezone": "Europe/Berlin"},
            headers=self.headers(key="reschedule"),
        )
        self.assertEqual(rescheduled.status_code, 200, rescheduled.json)
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        self.assertEqual(len(self.fake.reschedules), 1)
        # The downstream booking identifier is used as the reference once it
        # is known.
        self.assertEqual(self.fake.reschedules[0][0], "indrive-booking-1")
        self.assertTrue(self.fake.reschedules[0][2].endswith(":reschedule"))


class LiveEnvironmentTests(WebhookTestsBase):
    def live_settings(self, **overrides):
        settings = {
            "ENVIRONMENT": "live",
            "DATABASE_URL": "postgresql+psycopg://localhost/ride",
            "REDIS_URL": "redis://localhost:6379/0",
            "CREDENTIAL_PEPPER": "p" * 40,
            "GUEST_TOKEN_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"g" * 32).decode(),
            "METRICS_TOKEN": "token",
            "WEBHOOK_SECRET_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"w" * 32).decode(),
            "WEBHOOK_ENABLED": True,
            "RETENTION_ENABLED": True,
            "RETENTION_GUEST_ACTIONS_DAYS": 7,
            "RETENTION_IDEMPOTENCY_RECORDS_DAYS": 30,
            "RETENTION_REQUEST_OBSERVATIONS_DAYS": 30,
            "RETENTION_RIDE_LOCATION_UPDATES_DAYS": 90,
            "RETENTION_EVENT_SNAPSHOTS_DAYS": 365,
            "RIDE_PROVIDER": "indrive",
            "INDRIVE_API_BASE_URL": "https://ride.example.invalid",
            "INDRIVE_API_TOKEN": "token",
        }
        settings.update(overrides)
        return settings

    def test_live_environment_refuses_to_start_without_a_downstream_provider(self):
        with self.assertRaises(ConfigurationError):
            validate_configuration(self.live_settings(RIDE_PROVIDER="local"))

    def test_live_environment_requires_secrets(self):
        with self.assertRaises(ConfigurationError):
            validate_configuration(self.live_settings(CREDENTIAL_PEPPER=""))

    def test_live_environment_requires_https_downstream(self):
        with self.assertRaises(ConfigurationError):
            validate_configuration(
                self.live_settings(INDRIVE_API_BASE_URL="http://ride.example.invalid")
            )

    def test_live_environment_refuses_private_webhook_targets(self):
        with self.assertRaises(ConfigurationError):
            validate_configuration(self.live_settings(WEBHOOK_ALLOW_PRIVATE_TARGETS=True))

    def test_live_environment_accepts_a_complete_configuration(self):
        validate_configuration(self.live_settings())


class DeferredSurfaceTests(WebhookTestsBase):
    def setUp(self):
        self.app = self.build_app(DELIVERY_SURFACE_ENABLED=False)
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            session.add(
                ApplicationScope(
                    application_id=self.application_id,
                    environment="test",
                    scope="delivery_quotes:write",
                )
            )
            credential_id = session.scalar(
                select(ApiCredential.id).where(
                    ApiCredential.public_id == self.credential_public_id
                )
            )
            session.add(
                CredentialScope(
                    credential_id=credential_id,
                    application_id=self.application_id,
                    environment="test",
                    scope="delivery_quotes:write",
                )
            )

    def test_delivery_surface_can_be_taken_out_of_service(self):
        response = self.client.post(
            "/api/ride-ops/v1/delivery-quotes",
            json={
                "product_id": "prd_delivery_missing",
                "pickup": {"latitude": 52.52, "longitude": 13.405},
                "dropoff": {"latitude": 52.51, "longitude": 13.39},
                "package": {
                    "dimensions_mm": {"length": 100, "width": 100, "height": 10},
                    "weight_grams": 500,
                },
            },
            headers=self.headers(key="deferred"),
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json["meta"]["reason"], "delivery_surface_deferred")

    def test_delivery_products_are_hidden_when_the_surface_is_deferred(self):
        response = self.client.get("/api/ride-ops/v1/products", headers=self.headers(key="products"))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(all(item["service_type"] == "ride" for item in response.json["products"]))


class RetentionTests(WebhookTestsBase):
    def setUp(self):
        self.app = self.build_app()
        self.app.config["RETENTION_GUEST_ACTIONS_DAYS"] = 1

    def test_expired_guest_capabilities_are_purged_with_an_audit_record(self):
        engine = self.app.extensions["database_engine"]
        quote = self.ride_estimate("flexible_date", booked_local_date=date.today().isoformat(), timezone="Europe/Berlin")
        self.assertEqual(quote.status_code, 201, quote.json)
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
            },
            headers=self.headers(key="retention-ride"),
        )
        self.assertEqual(created.status_code, 202, created.json)
        with Session(engine) as session, session.begin():
            action = session.scalar(select(GuestAction))
            action.expires_at = datetime.now(timezone.utc) - timedelta(days=5)
        from indrive_ops.retention import run_retention

        with Session(engine) as session, session.begin():
            results = run_retention(session, self.app.config, environment="test")
        purged = [result for result in results if result.policy == "guest_actions"]
        self.assertTrue(purged)
        self.assertEqual(purged[0].action, "purge")
        self.assertGreaterEqual(purged[0].affected_rows, 1)
        with Session(engine) as session:
            self.assertIsNone(session.scalar(select(GuestAction)))
            audit = session.scalar(select(RetentionAuditRecord))
            self.assertEqual(audit.policy, "guest_actions")
            self.assertEqual(audit.action, "purge")
            self.assertGreaterEqual(audit.affected_rows, 1)

    def test_event_snapshots_are_redacted_but_the_envelope_is_kept(self):
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            event = Event(
                public_id="evt_old",
                application_id=self.application_id,
                environment="test",
                resource_type="ride",
                resource_id="ride_old",
                sequence=1,
                event_type="ride.requested",
                api_version="v1",
                data={"status": "REQUESTED"},
                body_bytes=b'{"x":1}',
                created_at=datetime.now(timezone.utc) - timedelta(days=400),
            )
            session.add(event)
        from indrive_ops.retention import run_retention

        with Session(engine) as session, session.begin():
            run_retention(session, self.app.config, environment="test")
        with Session(engine) as session:
            row = session.scalar(select(Event).where(Event.public_id == "evt_old"))
            self.assertIsNotNone(row)
            self.assertEqual(row.data, {})
            self.assertIsNone(row.body_bytes)


class QuoteProvenanceTests(WebhookTestsBase):
    def setUp(self):
        self.app = self.build_app()

    def test_a_quote_names_the_source_and_version_of_its_price(self):
        quote = self.ride_estimate()
        self.assertEqual(quote.status_code, 201, quote.json)
        data = quote.json
        self.assertEqual(data["fare"]["source"], "test_fixture")
        self.assertEqual(data["fare"]["source_version"], "2026-10-01")
        self.assertEqual(data["route_source"], "unconfigured")
        self.assertEqual(data["availability"], "unconfigured")

    def test_the_stored_quote_keeps_the_price_provenance(self):
        quote = self.ride_estimate()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            stored = session.scalar(
                select(RideEstimate).where(RideEstimate.public_id == quote.json["id"])
            )
            self.assertEqual(stored.fare_source, "test_fixture")
            self.assertEqual(stored.fare_source_version, "2026-10-01")
            self.assertEqual(stored.routing_source, "unconfigured")

    def test_a_quote_without_a_pricebook_is_refused(self):
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            product = session.scalar(select(Product).where(Product.public_id == self.product_id))
            product.capabilities = {"booking_modes": ["on_demand"]}
        quote = self.ride_estimate()
        self.assertEqual(quote.status_code, 503)
        self.assertEqual(quote.json["meta"]["reason"], "pricing_unconfigured")


class RideNoteTests(WebhookTestsBase):
    def setUp(self):
        self.app = self.build_app()

    def test_the_driver_note_and_the_expense_note_are_separate_fields(self):
        quote = self.ride_estimate()
        self.assertEqual(quote.status_code, 201, quote.json)
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business", "reference": "cost-centre-4711"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
                "driver_note": "Meet at the sample entrance",
                "expense_note": "Client visit",
            },
            headers=self.headers(key="noted-ride"),
        )
        self.assertEqual(created.status_code, 202, created.json)
        data = created.json
        self.assertEqual(data["driver_note"], "Meet at the sample entrance")
        self.assertEqual(data["expense_note"], "Client visit")
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            ride = session.scalar(select(Ride).where(Ride.public_id == data["id"]))
            self.assertEqual(ride.driver_note, "Meet at the sample entrance")
            self.assertEqual(ride.expense_note, "Client visit")

    def test_notes_are_optional(self):
        quote = self.ride_estimate()
        created = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
            },
            headers=self.headers(key="unnoted-ride"),
        )
        self.assertEqual(created.status_code, 202, created.json)
        self.assertIsNone(created.json["driver_note"])
        self.assertIsNone(created.json["expense_note"])

    def test_the_booking_horizon_is_ninety_days(self):
        """inDrive publishes a 90-day scheduling horizon; the service must match it."""
        inside = self.ride_estimate(
            "flexible_date",
            booked_local_date=(date.today() + timedelta(days=80)).isoformat(),
            timezone="Europe/Berlin",
        )
        self.assertEqual(inside.status_code, 201, inside.json)
        outside = self.ride_estimate(
            "flexible_date",
            booked_local_date=(date.today() + timedelta(days=120)).isoformat(),
            timezone="Europe/Berlin",
        )
        self.assertEqual(outside.status_code, 422)
        self.assertEqual(outside.json["meta"]["reason"], "schedule_out_of_policy")


class RetryPolicyTests(unittest.TestCase):
    def test_retry_delay_is_bounded_and_grows(self):
        first = retry_delay_seconds(1, base_seconds=60, max_seconds=3600)
        later = retry_delay_seconds(5, base_seconds=60, max_seconds=3600)
        capped = retry_delay_seconds(20, base_seconds=60, max_seconds=3600)
        self.assertLessEqual(first, 60)
        self.assertLess(later, capped)
        self.assertLessEqual(capped, 3600)

    def test_canonical_event_bytes_are_stable(self):
        from indrive_ops.events import canonical_bytes, event_envelope

        envelope = event_envelope(
            public_id="evt_1",
            event_type="ride.requested",
            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            environment="test",
            resource_type="ride",
            resource_id="ride_1",
            sequence=1,
            data={"b": 2, "a": 1},
        )
        body = canonical_bytes(envelope)
        self.assertEqual(json.loads(body.decode()), envelope)
        self.assertEqual(canonical_bytes(envelope), body)



class InDriveFareModelTests(WebhookTestsBase):
    """The peer-to-peer fare model, as inDrive publishes it."""

    def setUp(self):
        self.app = self.build_app()

    def test_a_quote_publishes_a_recommended_minimum_fare(self):
        quote = self.ride_estimate()
        self.assertEqual(quote.status_code, 201, quote.json)
        self.assertEqual(quote.json["fare"]["recommended"], 500)
        self.assertNotIn("minimum", quote.json["fare"])
        self.assertNotIn("maximum", quote.json["fare"])

    def test_the_ride_offers_a_fare_and_defaults_to_the_recommendation(self):
        ride = self.create_ride()
        self.assertEqual(ride["fare"]["recommended"], 500)
        self.assertEqual(ride["fare"]["offered"], 500)
        self.assertIsNone(ride["fare"]["agreed"])

    def test_an_offer_below_the_recommendation_is_refused(self):
        quote = self.ride_estimate()
        response = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
                "offered_fare": 100,
            },
            headers=self.headers(key="low-offer"),
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json["meta"]["reason"], "offered_fare_below_recommended")

    def test_a_higher_offer_is_accepted(self):
        quote = self.ride_estimate()
        response = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
                "offered_fare": 900,
            },
            headers=self.headers(key="high-offer"),
        )
        self.assertEqual(response.status_code, 202, response.json)
        self.assertEqual(response.json["fare"]["offered"], 900)


class HouseStyleTests(WebhookTestsBase):
    """inDrive's published API conventions."""

    def setUp(self):
        self.app = self.build_app()

    def test_errors_use_the_meta_envelope(self):
        response = self.client.get("/api/ride-ops/v1/rides/ride_missing", headers=self.headers(key="missing"))
        self.assertEqual(response.status_code, 404)
        meta = response.json["meta"]
        self.assertEqual(meta["code"], 404)
        self.assertEqual(meta["reason"], "resource_not_found")
        self.assertTrue(meta["message"])
        self.assertEqual(meta["debug_id"], response.headers["X-Request-Id"])

    def test_collections_are_named_and_carry_cursors(self):
        self.create_ride()
        response = self.client.get("/api/ride-ops/v1/rides", headers=self.headers(key="rides"))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertIn("rides", response.json)
        self.assertIn("cursors", response.json)
        self.assertIn("next", response.json["cursors"])
        self.assertNotIn("data", response.json)

    def test_a_resource_is_returned_at_the_top_level_with_an_etag(self):
        ride = self.create_ride()
        response = self.client.get(f"/api/ride-ops/v1/rides/{ride['id']}", headers=self.headers(key="read"))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["id"], ride["id"])
        self.assertTrue(response.json["etag"])

    def test_a_stale_etag_is_a_precondition_failure(self):
        ride = self.create_ride()
        response = self.client.patch(
            f"/api/ride-ops/v1/rides/{ride['id']}",
            json={"status": "cancelled"},
            headers={**self.headers(key="stale"), "If-Match": '"999"'},
        )
        self.assertEqual(response.status_code, 412)
        self.assertEqual(response.json["meta"]["reason"], "precondition_failed")

    def test_a_matching_etag_is_applied(self):
        ride = self.create_ride()
        response = self.client.patch(
            f"/api/ride-ops/v1/rides/{ride['id']}",
            json={"status": "cancelled"},
            headers={**self.headers(key="fresh"), "If-Match": '"1"'},
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["status"], "CANCELLED")

    def test_the_idempotency_key_may_travel_in_the_body(self):
        quote = self.ride_estimate()
        key = str(uuid.uuid4())
        body = {
            "idempotency_key": key,
            "estimate_id": quote.json["id"],
            "requester": {"name": "Business"},
            "passenger": {"name": "Guest", "phone": "+15550102030"},
        }
        first = self.client.post("/api/ride-ops/v1/rides", json=body, headers=self.headers(key="body"))
        second = self.client.post("/api/ride-ops/v1/rides", json=body, headers=self.headers(key="body"))
        self.assertEqual(first.status_code, 202, first.json)
        self.assertEqual(second.status_code, 202, second.json)
        self.assertEqual(first.json["id"], second.json["id"])

    def test_a_malformed_idempotency_key_is_refused(self):
        quote = self.ride_estimate()
        response = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "idempotency_key": "not-a-uuid",
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
            },
            headers=self.headers(key="bad-uuid"),
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json["meta"]["reason"], "invalid_field")


class DriverOfferTests(WebhookTestsBase):
    def setUp(self):
        self.app = self.build_app()
        self.fake = FakeInDriveProvider()
        self.app.extensions["providers"] = ProviderBundle(
            name="indrive",
            pricing=self.app.extensions["providers"].pricing,
            catalogue=self.app.extensions["providers"].catalogue,
            booking=self.fake,
            notifications=self.fake,
        )

    def test_a_driver_counter_offer_is_recorded_and_the_ride_is_countered(self):
        self.fake.offers = [
            DriverOffer(
                external_offer_id="off-1",
                driver_label="Driver One",
                offered_fare_minor=650,
                currency="EUR",
                driver_rating=4.8,
            )
        ]
        self.fake.status = "countered"
        ride = self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Ride).where(Ride.public_id == ride["id"]))
            self.assertEqual(row.status, "COUNTERED")
            offer = session.scalar(select(RideOffer))
            self.assertEqual(offer.offered_fare_minor, 650)
            self.assertEqual(offer.driver_label, "Driver One")
            self.assertEqual(offer.status, "pending")

    def test_the_requester_can_accept_a_counter_offer(self):
        self.fake.offers = [
            DriverOffer(
                external_offer_id="off-1",
                driver_label="Driver One",
                offered_fare_minor=650,
                currency="EUR",
            )
        ]
        self.fake.status = "countered"
        ride = self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            offer = session.scalar(select(RideOffer))
            offer_public_id = offer.public_id
        response = self.client.patch(
            f"/api/ride-ops/v1/rides/{ride['id']}",
            json={"accepted_offer_id": offer_public_id},
            headers=self.headers(key="accept"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["status"], "DRIVER_ASSIGNED")
        self.assertEqual(response.json["fare"]["agreed"], 650)
        with Session(engine) as session:
            row = session.scalar(select(Ride).where(Ride.public_id == ride["id"]))
            self.assertEqual(row.agreed_fare_minor, 650)

    def test_the_requester_can_make_a_new_offer_instead(self):
        self.fake.offers = [
            DriverOffer(
                external_offer_id="off-1",
                driver_label="Driver One",
                offered_fare_minor=650,
                currency="EUR",
            )
        ]
        self.fake.status = "countered"
        ride = self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        response = self.client.patch(
            f"/api/ride-ops/v1/rides/{ride['id']}",
            json={"offered_fare": 800},
            headers=self.headers(key="reoffer"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["status"], "OFFERED")
        self.assertEqual(response.json["fare"]["offered"], 800)

    def test_offers_are_listable(self):
        self.fake.offers = [
            DriverOffer(
                external_offer_id="off-1",
                driver_label="Driver One",
                offered_fare_minor=650,
                currency="EUR",
            )
        ]
        self.fake.status = "countered"
        ride = self.create_ride()
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])
        response = self.client.get(
            f"/api/ride-ops/v1/rides/{ride['id']}/offers",
            headers=self.headers(key="offers"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(len(response.json["offers"]), 1)
        self.assertEqual(response.json["offers"][0]["offered_fare"], 650)


if __name__ == "__main__":
    unittest.main()
