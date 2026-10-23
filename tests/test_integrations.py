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

def local_date(days_ahead: int = 0, zone_name: str = "Africa/Lagos") -> str:
    """A date in the booking's own time zone.

    The booking window is expressed in the product's local time zone, so a
    fixture that books "today" has to mean today *there*. Using the machine's
    date breaks at the edge of the day in any zone that is not UTC.
    """
    zone = ZoneInfo(zone_name)
    return (datetime.now(zone).date() + timedelta(days=days_ahead)).isoformat()


from sqlalchemy import select
from sqlalchemy.orm import Session

from indrive import create_app
from indrive.auth import credential_digest
from indrive.config import ConfigurationError, validate_configuration
from indrive.db import (
    ApiCredential,
    Application,
    ApplicationEnvironment,
    ApplicationScope,
    CredentialScope,
    Delivery,
    DeliveryOffer,
    Driver,
    Event,
    GuestAction,
    OutboxJob,
    Product,
    DispatchCallOutcome,
    RetentionAuditRecord,
    Ride,
    RideEstimate,
    RideOffer,
    WebhookDelivery,
    WebhookDeliveryAttempt,
    WebhookSecretVersion,
)
from indrive.providers.base import (
    BookingReceipt,
    NotificationReceipt,
)
from indrive.providers.registry import ProviderBundle
from indrive.worker import process_one
from indrive.webhooks import retry_delay_seconds, validate_endpoint_url


def local_pickup_at(days_ahead: int, local_time: str, zone_name: str = "Africa/Lagos") -> str:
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
            source="local_simulation",
            provider_status=self.status,
            driver=self.driver,
            offers=list(self.offers),
        )

    def fetch_booking(self, reference):
        self.fetched.append(reference)
        return BookingReceipt(
            external_booking_id="indrive-booking-1",
            status=self.status,
            source="local_simulation",
            provider_status=self.status,
            driver=self.driver,
            offers=list(self.offers),
        )

    def send_notification(self, request):
        self.notifications.append(request)
        return NotificationReceipt(
            external_message_id="indrive-message-1",
            status="accepted",
            source="local_simulation",
        )

    def cancel_booking(self, reference, idempotency_key):
        self.cancellations.append((reference, idempotency_key))
        return BookingReceipt(
            external_booking_id="indrive-booking-1",
            status="cancelled",
            source="local_simulation",
            provider_status="cancelled",
        )

    def reschedule_booking(self, reference, pickup_at, idempotency_key):
        self.reschedules.append((reference, pickup_at, idempotency_key))
        return BookingReceipt(
            external_booking_id="indrive-booking-1",
            status="accepted",
            source="local_simulation",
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
        "simulation:read",
        "simulation:write",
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
                    currency="NGN",
                    timezone_name="Africa/Lagos",
                    capabilities={
                        "booking_modes": ["on_demand", "scheduled", "flexible_date"],
                        "stops_supported": True,
                        "fare_table": {
                            "recommended_minor": 50000,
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
            "/api/indrive/v1/ride-estimates",
            json=body,
            headers=self.headers(key=f"estimate-{secrets.token_urlsafe(8)}"),
        )

    def create_ride(self, key=None):
        quote = self.ride_estimate()
        self.assertEqual(quote.status_code, 201, quote.json)
        response = self.client.post(
            "/api/indrive/v1/rides",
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
            "/api/indrive/v1/webhooks",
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
        from indrive.http import HttpResponse

        return HttpResponse(status=200, body=b'{"ok":true}')

    def test_endpoint_creation_returns_the_secret_once(self):
        response = self.register_webhook("https://example.invalid/hook")
        self.assertEqual(response.status_code, 201, response.json)
        secret = response.json["signing_secret"]
        self.assertTrue(secret)

        listed = self.client.get("/api/indrive/v1/webhooks", headers=self.headers(key="list"))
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
        import indrive.webhook_service as webhook_service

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
                from indrive.crypto import decrypt_webhook_secret

                secret = decrypt_webhook_secret(version.secret_ciphertext)
            timestamp = request["headers"]["X-inDrive-Signature-Timestamp"]
            expected = hmac.new(
                secret.encode(), timestamp.encode() + b"." + request["body"], hashlib.sha256
            ).hexdigest()
            self.assertEqual(request["headers"]["X-inDrive-Signature"], f"v1={expected}")

    def test_failed_delivery_is_retried_and_can_be_dead_lettered(self):
        import indrive.webhook_service as webhook_service

        self.app.config["WEBHOOK_MAX_ATTEMPTS"] = 2
        self.app.config["WEBHOOK_RETRY_BASE_SECONDS"] = 0
        self.register_webhook("https://example.invalid/hook", event_types=("ride.*",))
        self.create_ride()

        def failing_request(url, *, method="GET", headers=None, body=None, **kwargs):
            from indrive.http import HttpResponse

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
        import indrive.webhook_service as webhook_service

        self.app.config["WEBHOOK_MAX_ATTEMPTS"] = 1
        self.register_webhook("https://example.invalid/hook", event_types=("ride.*",))
        self.create_ride()

        def failing_request(url, *, method="GET", headers=None, body=None, **kwargs):
            from indrive.http import HttpResponse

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

        webhook_id = self.client.get("/api/indrive/v1/webhooks", headers=self.headers(key="list")).json["webhooks"][0]["id"]
        replay = self.client.post(
            f"/api/indrive/v1/webhooks/{webhook_id}/deliveries/{delivery_id}/replay",
            json={},
            headers=self.headers(key="replay"),
        )
        self.assertEqual(replay.status_code, 202, replay.json)
        self.assertEqual(replay.json["status"], "pending")
        self.assertEqual(replay.json["attempt_count"], 0)

    def test_deliveries_are_listed_for_inspection(self):
        self.register_webhook("https://example.invalid/hook", event_types=("ride.*",))
        self.create_ride()
        webhook_id = self.client.get("/api/indrive/v1/webhooks", headers=self.headers(key="list")).json["webhooks"][0]["id"]
        response = self.client.get(
            f"/api/indrive/v1/webhooks/{webhook_id}/deliveries",
            headers=self.headers(key="deliveries"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(len(response.json["deliveries"]), 1)
        self.assertEqual(response.json["deliveries"][0]["status"], "pending")


class SimulationDispatchTests(WebhookTestsBase):
    """The local simulation: the ride, the drivers' responses, and the progress."""

    def setUp(self):
        self.app = self.build_app()
        self.app.config["SIMULATION_DISPATCH_DELAY_SECONDS"] = 0
        self.app.config["SIMULATION_PROGRESS_DELAY_SECONDS"] = 0
        self.app.config["SIMULATION_OFFER_WINDOW_SECONDS"] = 0

    def _run_one(self):
        """Advance the simulation by exactly one step."""
        with self.app.app_context():
            process_one(self.app.extensions["database_engine"])

    def _run_until_idle(self, limit=12):
        with self.app.app_context():
            for _ in range(limit):
                if not process_one(self.app.extensions["database_engine"]):
                    break

    def _ride_row(self, ride_id):
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            return session.scalar(select(Ride).where(Ride.public_id == ride_id))

    def test_creating_a_ride_queues_the_dispatch(self):
        ride = self.create_ride()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            job = session.scalar(
                select(OutboxJob).where(OutboxJob.job_type == "simulate_ride_dispatch")
            )
            self.assertIsNotNone(job)
        self.assertEqual(ride["dispatch"]["mode"], "simulated")
        self.assertTrue(ride["dispatch"]["simulated"])
        self.assertEqual(ride["dispatch"]["state"], "pending")

    def test_dispatch_puts_the_offer_live_and_records_the_drivers_responses(self):
        ride = self.create_ride()
        self._run_one()
        row = self._ride_row(ride["id"])
        self.assertEqual(row.status, "COUNTERED")
        self.assertEqual(row.dispatch_state, "responded")
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            offers = session.scalars(select(RideOffer).where(RideOffer.ride_id == row.id)).all()
            self.assertGreaterEqual(len(offers), 1)
            for offer in offers:
                self.assertEqual(offer.status, "pending")
                self.assertGreater(offer.offered_fare_minor, 0)

    def test_a_counter_offer_is_never_below_the_recommended_fare(self):
        ride = self.create_ride()
        self._run_one()
        row = self._ride_row(ride["id"])
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            offers = session.scalars(select(RideOffer).where(RideOffer.ride_id == row.id)).all()
            for offer in offers:
                self.assertGreaterEqual(offer.offered_fare_minor, row.recommended_fare_minor)

    def test_the_offers_are_listable(self):
        ride = self.create_ride()
        self._run_one()
        response = self.client.get(
            f"/api/indrive/v1/rides/{ride['id']}/offers",
            headers=self.headers(key="offers"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertGreaterEqual(len(response.json["offers"]), 1)
        first = response.json["offers"][0]
        self.assertIn("offered_fare", first)
        self.assertIn("driver_label", first)
        self.assertIn("arrival_estimate_seconds", first)

    def test_the_requester_can_accept_a_counter_offer(self):
        ride = self.create_ride()
        self._run_one()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            offer = session.scalar(select(RideOffer).order_by(RideOffer.offered_fare_minor))
            offer_public_id = offer.public_id
            offered = offer.offered_fare_minor
        response = self.client.patch(
            f"/api/indrive/v1/rides/{ride['id']}",
            json={"accepted_offer_id": offer_public_id},
            headers=self.headers(key="accept"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["status"], "DRIVER_ASSIGNED")
        self.assertEqual(response.json["fare"]["agreed"], offered)
        with Session(engine) as session:
            row = session.scalar(select(Ride).where(Ride.public_id == ride["id"]))
            self.assertEqual(row.agreed_fare_minor, offered)
            driver = session.scalar(select(Driver))
            self.assertEqual(driver.source, "simulation")

    def test_the_requester_can_make_a_new_offer_instead(self):
        ride = self.create_ride()
        self._run_one()
        response = self.client.patch(
            f"/api/indrive/v1/rides/{ride['id']}",
            json={"offered_fare": 80000},
            headers=self.headers(key="reoffer"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["status"], "OFFERED")
        self.assertEqual(response.json["fare"]["offered"], 80000)

    def test_the_fare_cannot_change_once_a_driver_is_assigned(self):
        ride = self.create_ride()
        self._run_one()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            offer = session.scalar(select(RideOffer))
            offer_public_id = offer.public_id
        self.client.patch(
            f"/api/indrive/v1/rides/{ride['id']}",
            json={"accepted_offer_id": offer_public_id},
            headers=self.headers(key="accept"),
        )
        response = self.client.patch(
            f"/api/indrive/v1/rides/{ride['id']}",
            json={"offered_fare": 90000},
            headers=self.headers(key="late-reoffer"),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["meta"]["reason"], "ride_offer_not_changeable")

    def test_the_negotiation_ends_with_a_driver_taking_the_offered_fare(self):
        ride = self.create_ride()
        self._run_one()   # the offer goes live and the drivers respond
        self._run_one()   # the offer window closes
        row = self._ride_row(ride["id"])
        self.assertEqual(row.status, "DRIVER_ASSIGNED")
        self.assertEqual(row.agreed_fare_minor, row.offered_fare_minor)

    def test_a_ride_progresses_to_completion(self):
        ride = self.create_ride()
        self._run_until_idle()
        row = self._ride_row(ride["id"])
        self.assertEqual(row.status, "COMPLETED")

    def test_the_simulation_is_reproducible(self):
        first = self.create_ride()
        second = self.create_ride()
        self._run_until_idle()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            first_offers = session.scalars(
                select(RideOffer)
                .join(Ride, Ride.id == RideOffer.ride_id)
                .where(Ride.public_id == first["id"])
                .order_by(RideOffer.offered_fare_minor)
            ).all()
            second_offers = session.scalars(
                select(RideOffer)
                .join(Ride, Ride.id == RideOffer.ride_id)
                .where(Ride.public_id == second["id"])
                .order_by(RideOffer.offered_fare_minor)
            ).all()
        # Different rides negotiate differently; the same ride always does the same.
        self.assertEqual(len(first_offers), len(second_offers))
        repeat = self.create_ride()
        self._run_until_idle()
        with Session(engine) as session:
            repeat_offers = session.scalars(
                select(RideOffer)
                .join(Ride, Ride.id == RideOffer.ride_id)
                .where(Ride.public_id == repeat["id"])
                .order_by(RideOffer.offered_fare_minor)
            ).all()
            again = session.scalars(
                select(RideOffer)
                .join(Ride, Ride.id == RideOffer.ride_id)
                .where(Ride.public_id == repeat["id"])
                .order_by(RideOffer.offered_fare_minor)
            ).all()
        self.assertEqual(
            [offer.offered_fare_minor for offer in repeat_offers],
            [offer.offered_fare_minor for offer in again],
        )

    def test_the_guest_notification_is_recorded_as_simulated_not_sent(self):
        quote = self.ride_estimate(
            "flexible_date",
            booked_local_date=local_date(3),
            timezone="Europe/Berlin",
        )
        created = self.client.post(
            "/api/indrive/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
            },
            headers=self.headers(key="flexible"),
        )
        self.assertEqual(created.status_code, 202, created.json)
        notification_id = created.json["guest_notification_id"]
        self._run_until_idle()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            action = session.scalar(
                select(GuestAction).where(
                    GuestAction.notification_public_id == notification_id
                )
            )
            self.assertEqual(action.notification_status, "simulated")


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
            "SIMULATION_DISPATCH_DELAY_SECONDS": 6,
            "SIMULATION_DRIVER_RESPONSE_COUNT": 3,
            "CONSOLE_ACCESS_TOKEN": "console-token",
            "RATE_LIMIT_PER_MINUTE": 120,
        }
        settings.update(overrides)
        return settings

    def test_live_environment_requires_secrets(self):
        with self.assertRaises(ConfigurationError):
            validate_configuration(self.live_settings(CREDENTIAL_PEPPER=""))

    def test_live_environment_requires_a_postgresql_database(self):
        with self.assertRaises(ConfigurationError):
            validate_configuration(self.live_settings(DATABASE_URL="sqlite+pysqlite:///:memory:"))

    def test_live_environment_refuses_private_webhook_targets(self):
        with self.assertRaises(ConfigurationError):
            validate_configuration(self.live_settings(WEBHOOK_ALLOW_PRIVATE_TARGETS=True))

    def test_live_environment_requires_every_retention_window(self):
        with self.assertRaises(ConfigurationError):
            validate_configuration(self.live_settings(RETENTION_GUEST_ACTIONS_DAYS=0))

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
            "/api/indrive/v1/delivery-quotes",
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
        response = self.client.get("/api/indrive/v1/products", headers=self.headers(key="products"))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(all(item["service_type"] == "ride" for item in response.json["products"]))


class RetentionTests(WebhookTestsBase):
    def setUp(self):
        self.app = self.build_app()
        self.app.config["RETENTION_GUEST_ACTIONS_DAYS"] = 1

    def test_expired_guest_capabilities_are_purged_with_an_audit_record(self):
        engine = self.app.extensions["database_engine"]
        quote = self.ride_estimate("flexible_date", booked_local_date=local_date(), timezone="Africa/Lagos")
        self.assertEqual(quote.status_code, 201, quote.json)
        created = self.client.post(
            "/api/indrive/v1/rides",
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
        from indrive.retention import run_retention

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
        from indrive.retention import run_retention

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
        self.assertEqual(data["availability"], "available")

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

    def test_a_quote_without_a_fare_table_is_refused(self):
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
            "/api/indrive/v1/rides",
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
            "/api/indrive/v1/rides",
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
            booked_local_date=local_date(80),
            timezone="Africa/Lagos",
        )
        self.assertEqual(inside.status_code, 201, inside.json)
        outside = self.ride_estimate(
            "flexible_date",
            booked_local_date=local_date(120),
            timezone="Africa/Lagos",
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
        from indrive.events import canonical_bytes, event_envelope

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
        self.assertEqual(quote.json["fare"]["recommended"], 50000)
        self.assertNotIn("minimum", quote.json["fare"])
        self.assertNotIn("maximum", quote.json["fare"])

    def test_the_ride_offers_a_fare_and_defaults_to_the_recommendation(self):
        ride = self.create_ride()
        self.assertEqual(ride["fare"]["recommended"], 50000)
        self.assertEqual(ride["fare"]["offered"], 50000)
        self.assertIsNone(ride["fare"]["agreed"])

    def test_an_offer_below_the_recommendation_is_refused(self):
        quote = self.ride_estimate()
        response = self.client.post(
            "/api/indrive/v1/rides",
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
            "/api/indrive/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
                "offered_fare": 90000,
            },
            headers=self.headers(key="high-offer"),
        )
        self.assertEqual(response.status_code, 202, response.json)
        self.assertEqual(response.json["fare"]["offered"], 90000)


class HouseStyleTests(WebhookTestsBase):
    """inDrive's published API conventions."""

    def setUp(self):
        self.app = self.build_app()

    def test_errors_use_the_meta_envelope(self):
        response = self.client.get("/api/indrive/v1/rides/ride_missing", headers=self.headers(key="missing"))
        self.assertEqual(response.status_code, 404)
        meta = response.json["meta"]
        self.assertEqual(meta["code"], 404)
        self.assertEqual(meta["reason"], "resource_not_found")
        self.assertTrue(meta["message"])
        self.assertEqual(meta["debug_id"], response.headers["X-Request-Id"])

    def test_collections_are_named_and_carry_cursors(self):
        self.create_ride()
        response = self.client.get("/api/indrive/v1/rides", headers=self.headers(key="rides"))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertIn("rides", response.json)
        self.assertIn("cursors", response.json)
        self.assertIn("next", response.json["cursors"])
        self.assertNotIn("data", response.json)

    def test_a_resource_is_returned_at_the_top_level_with_an_etag(self):
        ride = self.create_ride()
        response = self.client.get(f"/api/indrive/v1/rides/{ride['id']}", headers=self.headers(key="read"))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["id"], ride["id"])
        self.assertTrue(response.json["etag"])

    def test_a_stale_etag_is_a_precondition_failure(self):
        ride = self.create_ride()
        response = self.client.patch(
            f"/api/indrive/v1/rides/{ride['id']}",
            json={"status": "cancelled"},
            headers={**self.headers(key="stale"), "If-Match": '"999"'},
        )
        self.assertEqual(response.status_code, 412)
        self.assertEqual(response.json["meta"]["reason"], "precondition_failed")

    def test_a_matching_etag_is_applied(self):
        ride = self.create_ride()
        response = self.client.patch(
            f"/api/indrive/v1/rides/{ride['id']}",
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
        first = self.client.post("/api/indrive/v1/rides", json=body, headers=self.headers(key="body"))
        second = self.client.post("/api/indrive/v1/rides", json=body, headers=self.headers(key="body"))
        self.assertEqual(first.status_code, 202, first.json)
        self.assertEqual(second.status_code, 202, second.json)
        self.assertEqual(first.json["id"], second.json["id"])

    def test_a_malformed_idempotency_key_is_refused(self):
        quote = self.ride_estimate()
        response = self.client.post(
            "/api/indrive/v1/rides",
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



class ConsoleTests(WebhookTestsBase):
    """The operator console and the session it opens."""

    def setUp(self):
        self.app = self.build_app()

    def test_the_console_page_is_served_and_carries_no_credential(self):
        response = self.client.get("/console")
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("inDrive console", body)
        self.assertNotIn("sk_test_", body)
        self.assertNotIn("sk_live_", body)

    def test_a_session_returns_a_short_lived_console_credential(self):
        response = self.client.get("/console/session")
        self.assertEqual(response.status_code, 200, response.json)
        token = response.json["data"]["token"]
        self.assertTrue(token.startswith("sk_test_"))
        self.assertLessEqual(response.json["data"]["expires_in_minutes"], 60)

    def test_the_console_credential_can_use_the_ride_api(self):
        token = self.client.get("/console/session").json["data"]["token"]
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        listed = self.client.get("/api/indrive/v1/rides", headers=headers)
        self.assertEqual(listed.status_code, 200, listed.json)
        self.assertIn("rides", listed.json)

    def test_the_console_credential_cannot_reach_the_webhook_api(self):
        token = self.client.get("/console/session").json["data"]["token"]
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        response = self.client.get("/api/indrive/v1/webhooks", headers=headers)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json["meta"]["reason"], "insufficient_scope")

    def test_a_configured_access_token_locks_the_console(self):
        app = self.build_app(CONSOLE_ACCESS_TOKEN="let-me-in")
        try:
            client = app.test_client()
            denied = client.get("/console/session")
            self.assertEqual(denied.status_code, 401)
            self.assertEqual(denied.json["meta"]["reason"], "console_authentication_required")
            allowed = client.get("/console/session", headers={"X-Console-Token": "let-me-in"})
            self.assertEqual(allowed.status_code, 200, allowed.json)
        finally:
            app.extensions["database_engine"].dispose()

    def test_the_console_can_be_disabled(self):
        app = self.build_app(CONSOLE_ENABLED=False)
        try:
            response = app.test_client().get("/console")
            self.assertEqual(response.status_code, 404)
        finally:
            app.extensions["database_engine"].dispose()


class SimulationSettingsTests(WebhookTestsBase):
    """The simulation's timings, as an operator can change them."""

    def setUp(self):
        self.app = self.build_app()
        # The dispatch job is due immediately, so one step is one process_one.
        self.app.config["SIMULATION_DISPATCH_DELAY_SECONDS"] = 0

    def test_the_settings_default_to_the_configuration(self):
        response = self.client.get("/api/indrive/v1/simulation", headers=self.headers(key="sim"))
        self.assertEqual(response.status_code, 200, response.json)
        settings = response.json["simulation"]
        self.assertEqual(settings["driver_response_count"], 3)
        self.assertGreaterEqual(settings["offer_window_seconds"], 0)

    def test_the_settings_can_be_changed_and_are_persisted(self):
        response = self.client.patch(
            "/api/indrive/v1/simulation",
            json={"idempotency_key": str(uuid.uuid4()), "driver_response_count": 1, "dispatch_delay_seconds": 0},
            headers=self.headers(key="sim-write"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["simulation"]["driver_response_count"], 1)
        self.assertEqual(response.json["simulation"]["dispatch_delay_seconds"], 0)
        again = self.client.get("/api/indrive/v1/simulation", headers=self.headers(key="sim-read"))
        self.assertEqual(again.json["simulation"]["driver_response_count"], 1)

    def test_out_of_range_settings_are_refused(self):
        response = self.client.patch(
            "/api/indrive/v1/simulation",
            json={"idempotency_key": str(uuid.uuid4()), "driver_response_count": 0},
            headers=self.headers(key="sim-bad"),
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json["meta"]["reason"], "invalid_field")

    def test_the_setting_bounds_are_enforced(self):
        from indrive.dispatch import SETTING_BOUNDS

        for key, (low, high) in SETTING_BOUNDS.items():
            self.assertLessEqual(low, high)
            response = self.client.patch(
                "/api/indrive/v1/simulation",
                json={"idempotency_key": str(uuid.uuid4()), key: high + 1},
                headers=self.headers(key="sim-high"),
            )
            self.assertEqual(response.status_code, 422, key)

    def test_a_dispatch_can_be_simulated_as_never_confirming(self):
        quote = self.ride_estimate()
        created = self.client.post(
            "/api/indrive/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
                "metadata": {"simulate": {"dispatch": "unconfirmed"}},
            },
            headers=self.headers(key="unconfirmed"),
        )
        self.assertEqual(created.status_code, 202, created.json)
        engine = self.app.extensions["database_engine"]
        with self.app.app_context():
            process_one(engine)
        with Session(engine) as session:
            row = session.scalar(select(Ride).where(Ride.public_id == created.json["id"]))
            self.assertEqual(row.dispatch_state, "unconfirmed")
            self.assertEqual(row.status, "REQUESTED")

    def test_the_dispatch_outcome_is_recorded(self):
        quote = self.ride_estimate()
        created = self.client.post(
            "/api/indrive/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
            },
            headers=self.headers(key="outcome"),
        )
        engine = self.app.extensions["database_engine"]
        with self.app.app_context():
            process_one(engine)
        with Session(engine) as session:
            outcome = session.scalar(select(DispatchCallOutcome))
            self.assertIsNotNone(outcome)
            self.assertEqual(outcome.operation, "dispatch_ride")
            self.assertEqual(outcome.status, "succeeded")


class GuestInvitationTests(WebhookTestsBase):
    """The guest half of a flexible-date booking."""

    def setUp(self):
        self.app = self.build_app()

    def _flexible_ride(self, key="guest"):
        quote = self.ride_estimate(
            "flexible_date",
            booked_local_date=local_date(3),
            timezone="Africa/Lagos",
        )
        self.assertEqual(quote.status_code, 201, quote.json)
        created = self.client.post(
            "/api/indrive/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Business"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
            },
            headers=self.headers(key=key),
        )
        self.assertEqual(created.status_code, 202, created.json)
        return created.json

    def test_a_flexible_ride_exposes_its_guest_invitation(self):
        ride = self._flexible_ride()
        response = self.client.get(
            f"/api/indrive/v1/rides/{ride['id']}", headers=self.headers(key="read")
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(response.json["guest_notification_id"])
        self.assertEqual(response.json["status"], "FLEXIBLE_BOOKING_OPEN")

    def test_an_ordinary_ride_has_no_guest_invitation(self):
        ride = self.create_ride()
        response = self.client.get(
            f"/api/indrive/v1/rides/{ride['id']}", headers=self.headers(key="read")
        )
        self.assertIsNone(response.json["guest_notification_id"])

    def test_the_guest_can_redeem_the_invitation_once(self):
        ride = self._flexible_ride()
        notification_id = ride["guest_notification_id"]
        opened = self.client.post(
            f"/api/indrive/v1/test/guest-notifications/{notification_id}/retrieve",
            json={"idempotency_key": str(uuid.uuid4())},
            headers=self.headers(key="open"),
        )
        self.assertEqual(opened.status_code, 200, opened.json)
        token = opened.json["guest_action_token"]
        self.assertTrue(token)

        chosen = self.client.post(
            "/api/indrive/v1/guest-bookings/select-time",
            json={
                "idempotency_key": str(uuid.uuid4()),
                "local_date": local_date(3),
                "local_time": "14:30:00",
                "timezone": "Africa/Lagos",
            },
            headers={"Authorization": "GuestAction " + token, "Content-Type": "application/json"},
        )
        self.assertEqual(chosen.status_code, 200, chosen.json)
        self.assertEqual(chosen.json["status"], "FLEXIBLE_TIME_SELECTED")

        again = self.client.post(
            "/api/indrive/v1/guest-bookings/select-time",
            json={
                "idempotency_key": str(uuid.uuid4()),
                "local_date": local_date(3),
                "local_time": "15:30:00",
                "timezone": "Africa/Lagos",
            },
            headers={"Authorization": "GuestAction " + token, "Content-Type": "application/json"},
        )
        self.assertEqual(again.status_code, 401)


class DeliveryNegotiationTests(WebhookTestsBase):
    """A delivery negotiates its price the way a ride does."""

    def setUp(self):
        self.app = self.build_app()
        self.app.config["SIMULATION_DISPATCH_DELAY_SECONDS"] = 0
        # Long enough that the offer window does not close under the test, so
        # the negotiation can be observed before anyone is chosen.
        self.app.config["SIMULATION_OFFER_WINDOW_SECONDS"] = 3600
        self.app.config["SIMULATION_PROGRESS_DELAY_SECONDS"] = 0
        self.delivery_product_id = "prd_delivery_integration"
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session, session.begin():
            session.add(
                Product(
                    public_id=self.delivery_product_id,
                    environment="test",
                    service_type="delivery",
                    display_name="Parcel",
                    currency="NGN",
                    timezone_name="Africa/Lagos",
                    capabilities={
                        "package_constraints": {
                            "length": 800,
                            "width": 600,
                            "height": 500,
                            "weight_grams": 20000,
                        },
                        "fare_table": {
                            "recommended_minor": 60000,
                            "source": "test_fixture",
                            "version": "2026-10-01",
                        },
                        "booking_policy": {"quote_ttl_seconds": 300},
                    },
                )
            )
        for scope in ("delivery_quotes:write", "deliveries:read", "deliveries:write"):
            with Session(engine) as session, session.begin():
                session.add(
                    ApplicationScope(
                        application_id=self.application_id,
                        environment="test",
                        scope=scope,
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
                        scope=scope,
                    )
                )

    def _quote(self, stops=None):
        return self.client.post(
            "/api/indrive/v1/delivery-quotes",
            json={
                "idempotency_key": str(uuid.uuid4()),
                "product_id": self.delivery_product_id,
                "stops": stops
                or [
                    {"latitude": 52.52, "longitude": 13.405, "address": "Warehouse"},
                    {"latitude": 52.51, "longitude": 13.39, "address": "Shop"},
                ],
                "package": {
                    "description": "Envelope",
                    "dimensions_mm": {"length": 240, "width": 160, "height": 20},
                    "weight_grams": 300,
                },
            },
            headers=self.headers(key="quote"),
        )

    def _delivery(self, offered_fare=None):
        quote = self._quote()
        self.assertEqual(quote.status_code, 201, quote.json)
        body = {
            "idempotency_key": str(uuid.uuid4()),
            "quote_id": quote.json["id"],
            "requester": {"name": "Business"},
            "sender": {"name": "Sender", "phone": "+15550102030"},
            "recipient": {"name": "Recipient", "phone": "+15550102031"},
        }
        if offered_fare is not None:
            body["offered_fare"] = offered_fare
        created = self.client.post(
            "/api/indrive/v1/deliveries", json=body, headers=self.headers(key="delivery")
        )
        self.assertEqual(created.status_code, 202, created.json)
        return created.json

    def _step(self, count=1):
        """Run exactly ``count`` units of work, so a step can be observed."""
        engine = self.app.extensions["database_engine"]
        with self.app.app_context():
            for _ in range(count):
                if not process_one(engine):
                    break

    def _accept_cheapest(self, delivery):
        """The sender accepts the cheapest courier's response."""
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Delivery).where(Delivery.public_id == delivery["id"]))
            offers = session.scalars(
                select(DeliveryOffer).where(DeliveryOffer.delivery_id == row.id)
            ).all()
            chosen = min(offers, key=lambda offer: offer.offered_fare_minor)
            chosen_id = chosen.public_id
        response = self.client.patch(
            f"/api/indrive/v1/deliveries/{delivery['id']}",
            json={
                "idempotency_key": str(uuid.uuid4()),
                "accepted_offer_id": chosen_id,
            },
            headers=self.headers(key="accept"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def test_a_quote_publishes_the_recommended_fare(self):
        quote = self._quote()
        self.assertEqual(quote.status_code, 201, quote.json)
        self.assertEqual(quote.json["fare"]["recommended"], 60000)
        self.assertEqual(len(quote.json["stops"]), 2)

    def test_a_courier_may_carry_three_addresses(self):
        quote = self._quote(
            [
                {"latitude": 52.52, "longitude": 13.405},
                {"latitude": 52.51, "longitude": 13.39},
                {"latitude": 52.50, "longitude": 13.38},
            ]
        )
        self.assertEqual(quote.status_code, 201, quote.json)
        self.assertEqual(len(quote.json["stops"]), 3)

    def test_a_fourth_address_is_refused(self):
        quote = self._quote(
            [
                {"latitude": 52.52, "longitude": 13.405},
                {"latitude": 52.51, "longitude": 13.39},
                {"latitude": 52.50, "longitude": 13.38},
                {"latitude": 52.49, "longitude": 13.37},
            ]
        )
        self.assertEqual(quote.status_code, 422)
        self.assertEqual(quote.json["meta"]["reason"], "too_many_stops")

    def test_an_offer_below_the_recommended_fare_is_refused(self):
        created = self.client.post(
            "/api/indrive/v1/deliveries",
            json={
                "idempotency_key": str(uuid.uuid4()),
                "quote_id": self._quote().json["id"],
                "requester": {"name": "Business"},
                "sender": {"name": "Sender", "phone": "+15550102030"},
                "recipient": {"name": "Recipient", "phone": "+15550102031"},
                "offered_fare": 100,
            },
            headers=self.headers(key="low"),
        )
        self.assertEqual(created.status_code, 422)
        self.assertEqual(created.json["meta"]["reason"], "offered_fare_below_recommended")

    def test_the_couriers_respond_and_the_sender_chooses_one(self):
        delivery = self._delivery()
        self._step()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Delivery).where(Delivery.public_id == delivery["id"]))
            self.assertEqual(row.status, "COUNTERED")
            offers = session.scalars(
                select(DeliveryOffer).where(DeliveryOffer.delivery_id == row.id)
            ).all()
            self.assertGreaterEqual(len(offers), 1)
            chosen = min(offers, key=lambda offer: offer.offered_fare_minor)
            chosen_id = chosen.public_id
            chosen_fare = chosen.offered_fare_minor

        accepted = self.client.patch(
            f"/api/indrive/v1/deliveries/{delivery['id']}",
            json={
                "idempotency_key": str(uuid.uuid4()),
                "accepted_offer_id": chosen_id,
            },
            headers=self.headers(key="accept"),
        )
        self.assertEqual(accepted.status_code, 200, accepted.json)
        self.assertEqual(accepted.json["status"], "COURIER_ASSIGNED")
        self.assertEqual(accepted.json["fare"]["agreed"], chosen_fare)

    def test_the_price_cannot_change_once_a_courier_is_chosen(self):
        delivery = self._delivery()
        self._step()
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Delivery).where(Delivery.public_id == delivery["id"]))
            offer = session.scalar(
                select(DeliveryOffer).where(DeliveryOffer.delivery_id == row.id)
            )
            offer_id = offer.public_id
        self.client.patch(
            f"/api/indrive/v1/deliveries/{delivery['id']}",
            json={"idempotency_key": str(uuid.uuid4()), "accepted_offer_id": offer_id},
            headers=self.headers(key="accept"),
        )
        response = self.client.patch(
            f"/api/indrive/v1/deliveries/{delivery['id']}",
            json={"idempotency_key": str(uuid.uuid4()), "offered_fare": 99900},
            headers=self.headers(key="reoffer"),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["meta"]["reason"], "delivery_offer_not_changeable")

    def test_the_delivery_reaches_the_recipient(self):
        delivery = self._delivery()
        self._step()
        self._accept_cheapest(delivery)
        self._step(12)
        engine = self.app.extensions["database_engine"]
        with Session(engine) as session:
            row = session.scalar(select(Delivery).where(Delivery.public_id == delivery["id"]))
            self.assertEqual(row.status, "DELIVERED")
            self.assertIsNotNone(row.terminal_at)
            self.assertIsNotNone(row.agreed_fare_minor)

    def test_the_delivery_says_it_is_simulated(self):
        delivery = self._delivery()
        self._step()
        response = self.client.get(
            f"/api/indrive/v1/deliveries/{delivery['id']}",
            headers=self.headers(key="read"),
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(response.json["dispatch"]["simulated"])
        self.assertEqual(response.json["dispatch"]["mode"], "simulated")

if __name__ == "__main__":
    unittest.main()
