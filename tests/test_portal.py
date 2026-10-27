"""The developer portal, the concept statement, and the Nigerian sandbox.

The product looks like inDrive's, so the statement that it is a personal
concept is a requirement, not decoration: these tests fail if any surface a
person or a client can reach stops carrying it.
"""

import base64
import json
import re
import unittest
import uuid

from rideops import create_app
from rideops.concept import CONCEPT_HEADER, CONCEPT_NOTICE, CONCEPT_STATEMENT
from rideops.delivery_states import DeliveryStatus
from rideops.event_catalogue import EVENT_TYPES
from rideops.ride_states import RideStatus
from rideops.worker import process_one

from test_integrations import InMemoryRedis

API = "/api/ride-ops/v1"

PORTAL_PAGES = ("/", "/about", "/developers/quickstart", "/developers/keys", "/developers/webhooks")
OTHER_PAGES = ("/console", "/docs", "/driver-client")


def build_app(**overrides):
    settings = {
        "TESTING": True,
        "DATABASE_URL": "sqlite+pysqlite:///:memory:",
        "REDIS_CLIENT": InMemoryRedis(),
        "AUTO_CREATE_SCHEMA": True,
        "CREDENTIAL_PEPPER": "portal-test-pepper",
        "GUEST_TOKEN_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"g" * 32).decode(),
        "WEBHOOK_SECRET_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"w" * 32).decode(),
        "METRICS_TOKEN": "portal",
        "WEBHOOK_ALLOW_PRIVATE_TARGETS": True,
        "SIMULATION_DISPATCH_DELAY_SECONDS": 0,
    }
    settings.update(overrides)
    return create_app(settings)


def visible_text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


class PortalTestCase(unittest.TestCase):
    def setUp(self):
        self.app = build_app()
        self.client = self.app.test_client()

    def tearDown(self):
        self.app.extensions["database_engine"].dispose()

    def sandbox_key(self, name="Hotel front desk"):
        response = self.client.post(
            "/developers/sandbox-keys",
            json={"app_name": name, "acknowledge_concept": True},
        )
        self.assertEqual(response.status_code, 201, response.json)
        return response.json["data"]["api_key"]


class ConceptStatementTests(PortalTestCase):
    def test_every_page_says_it_is_a_personal_concept(self):
        for path in PORTAL_PAGES + OTHER_PAGES:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                text = visible_text(response.get_data(as_text=True))
                self.assertIn(CONCEPT_NOTICE, text)
                self.assertIn("inDrive Open API Nigeria", response.get_data(as_text=True))

    def test_the_about_page_carries_the_full_statement(self):
        text = visible_text(self.client.get("/about").get_data(as_text=True))
        self.assertIn(CONCEPT_STATEMENT, text)

    def test_every_response_carries_the_notice_header(self):
        for path in ("/", f"{API}/products", "/openapi.json", "/health/live"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).headers[CONCEPT_HEADER], CONCEPT_NOTICE)

    def test_the_api_description_carries_the_statement(self):
        document = json.loads(self.client.get("/openapi.json").get_data(as_text=True))
        self.assertEqual(document["info"]["title"], "inDrive Open API Nigeria")
        self.assertEqual(document["info"]["x-concept-notice"], CONCEPT_STATEMENT)
        self.assertIn(CONCEPT_STATEMENT, document["info"]["description"])

    def test_a_sandbox_key_needs_the_concept_acknowledged(self):
        response = self.client.post("/developers/sandbox-keys", json={"app_name": "Shop"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json["meta"]["reason"], "concept_not_acknowledged")


class SandboxKeyTests(PortalTestCase):
    def test_a_key_is_issued_once_and_works(self):
        response = self.client.post(
            "/developers/sandbox-keys",
            json={"app_name": "Hotel front desk", "acknowledge_concept": True},
        )
        self.assertEqual(response.status_code, 201)
        data = response.json["data"]
        self.assertTrue(data["api_key"].startswith("sk_test_"))
        self.assertEqual(data["environment"], "test")
        self.assertIsNotNone(data["expires_at"])
        self.assertNotIn("simulation:write", data["scopes"])
        self.assertIn(CONCEPT_STATEMENT, response.json["notice"])

        products = self.client.get(
            f"{API}/products", headers={"Authorization": f"Bearer {data['api_key']}"}
        )
        self.assertEqual(products.status_code, 200, products.json)
        self.assertEqual({p["currency"] for p in products.json["products"]}, {"NGN"})

    def test_products_are_seeded_once(self):
        self.sandbox_key("First")
        key = self.sandbox_key("Second")
        products = self.client.get(f"{API}/products", headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(len(products.json["products"]), 2)

    def test_the_app_name_is_validated(self):
        for name in ("", "   ", "x" * 81, 7):
            with self.subTest(name=name):
                response = self.client.post(
                    "/developers/sandbox-keys",
                    json={"app_name": name, "acknowledge_concept": True},
                )
                self.assertEqual(response.status_code, 422)

    def test_keys_are_limited_per_caller(self):
        self.app.config["SANDBOX_KEYS_PER_HOUR"] = 2
        self.sandbox_key("One")
        self.sandbox_key("Two")
        response = self.client.post(
            "/developers/sandbox-keys",
            json={"app_name": "Three", "acknowledge_concept": True},
        )
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response.headers)

    def test_keys_can_be_switched_off(self):
        self.app.config["SANDBOX_KEYS_ENABLED"] = False
        response = self.client.post(
            "/developers/sandbox-keys",
            json={"app_name": "Shop", "acknowledge_concept": True},
        )
        self.assertEqual(response.status_code, 404)


class EventCatalogueTests(PortalTestCase):
    def test_every_state_change_has_an_event_type(self):
        for status in RideStatus:
            self.assertIn(f"ride.{status.value.lower()}", EVENT_TYPES)
        for status in DeliveryStatus:
            self.assertIn(f"delivery.{status.value.lower()}", EVENT_TYPES)

    def test_the_catalogue_is_served_as_the_api_enforces_it(self):
        served = {item["type"] for item in self.client.get("/developers/event-types").json["event_types"]}
        self.assertEqual(served, set(EVENT_TYPES))

    def test_a_webhook_can_subscribe_to_delivery_progress(self):
        key = self.sandbox_key()
        response = self.client.post(
            f"{API}/webhooks",
            json={
                "url": "https://example.com/hooks",
                "event_types": ["delivery.delivered", "ride.countered"],
                "idempotency_key": str(uuid.uuid4()),
            },
            headers={"Authorization": f"Bearer {key}"},
        )
        self.assertEqual(response.status_code, 201, response.json)


class QuickstartTests(PortalTestCase):
    """The quickstart, call by call, as a developer would follow it."""

    def call(self, method, path, body=None):
        if body is not None:
            body = {**body, "idempotency_key": str(uuid.uuid4())}
        return self.client.open(
            f"{API}{path}", method=method, json=body, headers={"Authorization": f"Bearer {self.key}"}
        )

    def setUp(self):
        super().setUp()
        self.key = self.sandbox_key()

    def estimate(self):
        product = self.call("GET", "/products?service_type=ride").json["products"][0]
        self.assertEqual(product["currency"], "NGN")
        response = self.call(
            "POST",
            "/ride-estimates",
            {
                "product_id": product["id"],
                "booking_mode": "on_demand",
                "pickup": {"latitude": 6.6142, "longitude": 3.3581, "address": "Office reception"},
                "dropoff": {"latitude": 6.4253, "longitude": 3.4268, "address": "Hotel lobby"},
            },
        )
        self.assertEqual(response.status_code, 201, response.json)
        return response.json

    def ride(self, phone="08031234567", offered_fare=180000):
        return self.call(
            "POST",
            "/rides",
            {
                "estimate_id": self.estimate()["id"],
                "requester": {"name": "Hotel front desk"},
                "passenger": {"name": "Adaeze Okafor", "phone": phone},
                "offered_fare": offered_fare,
            },
        )

    def test_the_quickstart_books_a_ride_in_naira(self):
        estimate = self.estimate()
        self.assertEqual(estimate["fare"]["recommended"], 150000)
        self.assertEqual(estimate["fare"]["currency"], "NGN")

        ride = self.ride()
        self.assertEqual(ride.status_code, 202, ride.json)
        ride_id = ride.json["id"]

        engine = self.app.extensions["database_engine"]
        offers = []
        with self.app.app_context():
            for _ in range(10):
                process_one(engine)
                offers = self.call("GET", f"/rides/{ride_id}/offers").json["offers"]
                if offers:
                    break
        self.assertTrue(offers, "the simulated drivers never responded")
        self.assertTrue(all(o["currency"] == "NGN" for o in offers))
        self.assertTrue(all(o["offered_fare"] >= 150000 for o in offers))

        cheapest = offers[0]
        assigned = self.call("PATCH", f"/rides/{ride_id}", {"accepted_offer_id": cheapest["id"]})
        self.assertEqual(assigned.status_code, 200, assigned.json)
        self.assertEqual(assigned.json["status"], "DRIVER_ASSIGNED")
        self.assertEqual(assigned.json["fare"]["agreed"], cheapest["offered_fare"])

    def test_nigerian_numbers_are_accepted_in_local_and_international_form(self):
        for phone in ("08031234567", "+2348031234567", "2348031234567", "0803 123 4567", "0903-123-4567"):
            with self.subTest(phone=phone):
                self.assertEqual(self.ride(phone=phone).status_code, 202)

    def test_numbers_outside_nigeria_are_refused(self):
        for phone in ("+15550102030", "+447700900123", "0603123456", "080312345", "+2341234567890"):
            with self.subTest(phone=phone):
                response = self.ride(phone=phone)
                self.assertEqual(response.status_code, 422, response.json)
                self.assertIn("Nigerian mobile number", response.json["meta"]["message"])

    def test_an_offer_below_the_recommended_minimum_is_refused(self):
        response = self.ride(offered_fare=100000)
        self.assertEqual(response.status_code, 422, response.json)


if __name__ == "__main__":
    unittest.main()


class ReferencePageTests(PortalTestCase):
    """Each section of the API reference is its own page."""

    def test_every_section_has_a_page(self):
        tags = [tag["name"] for tag in json.loads(self.client.get("/openapi.json").get_data(as_text=True))["tags"]]
        self.assertEqual(
            set(tags), {"products", "rides", "guests", "deliveries", "events", "webhooks", "simulation"}
        )
        for tag in tags:
            with self.subTest(tag=tag):
                response = self.client.get(f"/docs/{tag}")
                self.assertEqual(response.status_code, 200)
                self.assertIn(CONCEPT_NOTICE, visible_text(response.get_data(as_text=True)))

    def test_an_unknown_section_is_not_found(self):
        self.assertEqual(self.client.get("/docs/payments").status_code, 404)

    def test_the_home_page_links_to_every_section(self):
        body = self.client.get("/").get_data(as_text=True)
        for tag in ("products", "rides", "guests", "deliveries", "events", "webhooks", "simulation"):
            self.assertIn(f'href="/docs/{tag}"', body)


class CopyTests(PortalTestCase):
    """The product speaks of Nigeria, not of particular cities."""

    CITIES = re.compile(r"Lagos|Abuja|Port Harcourt|Ikeja|Lekki|Victoria Island|Kano|Ibadan|Enugu", re.I)

    def test_no_page_singles_out_a_city(self):
        for path in PORTAL_PAGES + OTHER_PAGES + ("/static/console.js", "/static/portal.js"):
            with self.subTest(path=path):
                text = self.client.get(path).get_data(as_text=True).replace("Africa/Lagos", "")
                self.assertIsNone(self.CITIES.search(text), path)

    def test_every_photograph_is_credited(self):
        body = self.client.get("/").get_data(as_text=True)
        images = re.findall(r'<img src="https://images\.unsplash\.com/photo-([0-9a-f-]+)', body)
        self.assertTrue(images)
        about = self.client.get("/about").get_data(as_text=True)
        from rideops.portal import PHOTOS

        for item in PHOTOS.values():
            self.assertIn(item["by"], about)


class WordingTests(PortalTestCase):
    """inDrive's words: a passenger offers a fare; drivers accept or counter."""

    def test_no_page_calls_the_passenger_a_rider(self):
        for path in PORTAL_PAGES + ("/static/console.js",):
            with self.subTest(path=path):
                text = self.client.get(path).get_data(as_text=True)
                self.assertIsNone(re.search(r"riders?|drivers answer", text, re.I), path)

    def test_the_home_page_shows_the_api_inside_a_partner_app(self):
        body = self.client.get("/").get_data(as_text=True)
        self.assertIn("The Palmview Hotel", body)
        self.assertIn("Murtala Muhammed International Airport", body)
        for event in ("ride.requested", "ride.countered", "ride.driver_assigned", "ride.trip_started", "ride.completed"):
            self.assertIn(event, body + self.client.get("/static/portal.js").get_data(as_text=True))


class PhoneTests(PortalTestCase):
    """The demo phone is drawn at iPhone 14 Pro's real proportions."""

    def test_the_phone_has_a_real_status_bar(self):
        body = self.client.get("/").get_data(as_text=True)
        for part in ("ios-status", "ios-time", "ios-island", "ios-battery", "ios-home"):
            self.assertIn(part, body)

    def test_the_phone_uses_iphone_14_pro_measurements(self):
        css = self.client.get("/static/portal.css").get_data(as_text=True)
        screen = css[css.index(".iphone__screen {"):]
        screen = screen[: screen.index("}")]
        self.assertIn("width: 393px", screen)
        self.assertIn("height: 852px", screen)
        self.assertIn("border-radius: 55px", screen)
        island = css[css.index(".ios-island {"):]
        island = island[: island.index("}")]
        self.assertIn("width: 126px", island)
        self.assertIn("height: 37.33px", island)


class SimulationRosterTests(unittest.TestCase):
    def test_the_same_driver_never_responds_twice_to_one_ride(self):
        from rideops.providers.simulation import generate_courier_responses, generate_responses

        for n in range(200):
            drivers = generate_responses(seed=f"ride-{n}", offered_fare_minor=180000, currency="NGN",
                                         recommended_fare_minor=150000, count=3)
            self.assertEqual(len({d.driver_label for d in drivers}), 3)
            couriers = generate_courier_responses(seed=f"delivery-{n}", offered_fare_minor=200000, currency="NGN",
                                                  recommended_fare_minor=200000, count=3)
            self.assertEqual(len({c.driver_label for c in couriers}), 3)


class DeploymentTests(PortalTestCase):
    def test_behind_a_proxy_each_caller_has_their_own_key_limit(self):
        app = build_app(TRUSTED_PROXY_COUNT=1, SANDBOX_KEYS_PER_HOUR=1)
        client = app.test_client()

        def ask(address):
            return client.post(
                "/developers/sandbox-keys",
                json={"app_name": "Shop", "acknowledge_concept": True},
                headers={"X-Forwarded-For": address, "X-Forwarded-Proto": "https"},
            )

        first = ask("198.51.100.1")
        self.assertEqual(first.status_code, 201)
        self.assertTrue(first.json["data"]["base_url"].startswith("https://"))
        self.assertEqual(ask("198.51.100.2").status_code, 201)
        self.assertEqual(ask("198.51.100.1").status_code, 429)
        app.extensions["database_engine"].dispose()


class EnvFileTests(unittest.TestCase):
    """The .env.local that `neon deploy` writes is read for local runs, and
    never overrides a variable that is already set."""

    def test_env_local_is_read_and_real_variables_win(self):
        import os
        import tempfile

        from rideops import envfile

        keys = ("RIDEOPS_T_URL", "RIDEOPS_T_KEPT", "RIDEOPS_T_QUOTED")
        saved_switch = os.environ.pop("RIDEOPS_ENV_FILES", None)
        try:
            os.environ["RIDEOPS_T_KEPT"] = "from-the-environment"
            with tempfile.TemporaryDirectory() as directory:
                with open(os.path.join(directory, ".env.local"), "w", encoding="utf-8") as handle:
                    handle.write(
                        "# written by neon deploy\n"
                        "RIDEOPS_T_URL=postgresql://u:p@ep-x-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require\n"
                        "export RIDEOPS_T_KEPT=from-the-file\n"
                        'RIDEOPS_T_QUOTED="quoted value"\n'
                    )
                self.assertEqual(envfile.load_env_files(directory), [".env.local"])
            self.assertTrue(os.environ["RIDEOPS_T_URL"].endswith("sslmode=require"))
            self.assertEqual(os.environ["RIDEOPS_T_KEPT"], "from-the-environment")
            self.assertEqual(os.environ["RIDEOPS_T_QUOTED"], "quoted value")
        finally:
            for key in keys:
                os.environ.pop(key, None)
            os.environ["RIDEOPS_ENV_FILES"] = saved_switch or "off"

    def test_files_can_be_switched_off(self):
        import os
        import tempfile

        from rideops import envfile

        with tempfile.TemporaryDirectory() as directory:
            with open(os.path.join(directory, ".env.local"), "w", encoding="utf-8") as handle:
                handle.write("RIDEOPS_T_OFF=1\n")
            self.assertEqual(envfile.load_env_files(directory), [])
        self.assertNotIn("RIDEOPS_T_OFF", os.environ)


class RedisUrlTests(unittest.TestCase):
    """A wrong REDIS_URL is explained, and its password is never printed."""

    def check(self, url):
        from rideops.config import ConfigurationError, validate_configuration

        with self.assertRaises(ConfigurationError) as caught:
            validate_configuration({"ENVIRONMENT": "test", "REDIS_URL": url})
        message = str(caught.exception)
        self.assertNotIn("s3cret", message)
        return message

    def test_the_upstash_rest_url_is_recognised(self):
        self.assertIn("REST URL", self.check("https://eu1-fine-cat-12345.upstash.io"))

    def test_a_redis_cli_command_is_recognised(self):
        self.assertIn("after -u", self.check("redis-cli --tls -u redis://default:s3cret@x.upstash.io:6379"))

    def test_quotes_are_recognised(self):
        self.assertIn("quotes", self.check('"rediss://default:s3cret@x.upstash.io:6379"'))

    def test_a_proper_url_passes(self):
        from rideops.config import validate_configuration

        validate_configuration({"ENVIRONMENT": "test", "REDIS_URL": "rediss://default:s3cret@x.upstash.io:6379"})


class FaviconTests(PortalTestCase):
    def test_every_page_links_the_green_favicon(self):
        for path in PORTAL_PAGES + OTHER_PAGES:
            with self.subTest(path=path):
                body = self.client.get(path).get_data(as_text=True)
                self.assertIn('href="/static/brand/favicon.svg"', body)
                self.assertIn('rel="apple-touch-icon"', body)

    def test_the_icon_files_are_served(self):
        for path, kind in (("/favicon.ico", "image/"), ("/static/brand/favicon.svg", "image/svg+xml"),
                           ("/static/brand/favicon-32.png", "image/png"), ("/static/brand/apple-touch-icon.png", "image/png")):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.content_type.startswith(kind), response.content_type)
                response.close()
