import base64
import unittest
import uuid

from indrive import create_app
from indrive.config import Config
from redis.exceptions import ConnectionError as RedisConnectionError


class HealthyRedis:
    def ping(self):
        return True


class UnavailableRedis:
    def ping(self):
        raise RedisConnectionError("not available")


class SignupRedis(HealthyRedis):
    def __init__(self):
        self.counts = {}

    def eval(self, _script, _key_count, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def ttl(self, _key):
        return 3600


class AppTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite+pysqlite:///:memory:",
                "REDIS_CLIENT": HealthyRedis(),
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.app.extensions["database_engine"].dispose()

    def test_liveness_does_not_require_dependencies(self):
        response = self.client.get("/health/live", headers={"X-Request-Id": "req_test-1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ok"})
        self.assertEqual(response.headers["X-Request-Id"], "req_test-1")

    def test_readiness_checks_database_and_redis(self):
        response = self.client.get("/health/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json,
            {
                "status": "ok",
                "checks": {"postgresql": True, "redis": True},
            },
        )
        self.assertTrue(response.headers["X-Request-Id"].startswith("req_"))

    def test_readiness_returns_503_when_redis_is_unavailable(self):
        unavailable_app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite+pysqlite:///:memory:",
                "REDIS_CLIENT": UnavailableRedis(),
            }
        )
        try:
            response = unavailable_app.test_client().get("/health/ready")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json["status"], "not_ready")
            self.assertEqual(response.json["checks"]["postgresql"], True)
            self.assertEqual(response.json["checks"]["redis"], False)
        finally:
            unavailable_app.extensions["database_engine"].dispose()

    def test_invalid_request_id_is_replaced(self):
        response = self.client.get("/health/live", headers={"X-Request-Id": "bad id"})
        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(response.headers["X-Request-Id"], "bad id")

    def test_not_found_uses_stable_error_envelope(self):
        response = self.client.get("/does-not-exist")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json["meta"]["reason"], "resource_not_found")
        self.assertEqual(
            response.json["meta"]["debug_id"],
            response.headers["X-Request-Id"],
        )

    def test_method_not_allowed_preserves_allow_header(self):
        response = self.client.post("/health/live")
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.json["meta"]["reason"], "method_not_allowed")
        self.assertIn("GET", response.headers["Allow"])

    def test_postgres_url_uses_the_installed_psycopg_driver(self):
        self.assertEqual(
            Config.from_mapping({"DATABASE_URL": "postgres://user@host:5432/database"})[
                "DATABASE_URL"
            ],
            "postgresql+psycopg://user@host:5432/database",
        )

    def test_postgresql_url_uses_the_installed_psycopg_driver(self):
        self.assertEqual(
            Config.from_mapping({"DATABASE_URL": "postgresql://user@host:5432/database"})[
                "DATABASE_URL"
            ],
            "postgresql+psycopg://user@host:5432/database",
        )

    def test_signup_retry_replays_the_same_key_without_creating_a_second_app(self):
        redis = SignupRedis()
        key = str(uuid.uuid4())
        signup_app = create_app({
            "TESTING": True,
            "AUTO_CREATE_SCHEMA": True,
            "DATABASE_URL": "sqlite+pysqlite:///:memory:",
            "REDIS_CLIENT": redis,
            "CREDENTIAL_PEPPER": "signup-test-pepper-that-is-long-enough",
            "GUEST_TOKEN_ENCRYPTION_KEY": base64.urlsafe_b64encode(bytes(range(32))).decode(),
        })
        try:
            client = signup_app.test_client()
            body = {"name": "Portfolio Integration", "scopes": ["rides"], "idempotency_key": key}
            first = client.post("/developers/api/apps", json=body)
            retry = client.post("/developers/api/apps", json=body)
            self.assertEqual(first.status_code, 201)
            self.assertEqual(retry.status_code, 201)
            self.assertEqual(first.json["data"]["application_id"], retry.json["data"]["application_id"])
            self.assertEqual(first.json["data"]["api_key"], retry.json["data"]["api_key"])
            self.assertEqual(retry.headers["Idempotent-Replayed"], "true")
            self.assertEqual(sum(redis.counts.values()), 1)
        finally:
            signup_app.extensions["database_engine"].dispose()

    def test_signup_idempotency_key_cannot_be_reused_with_different_inputs(self):
        signup_app = create_app({
            "TESTING": True,
            "AUTO_CREATE_SCHEMA": True,
            "DATABASE_URL": "sqlite+pysqlite:///:memory:",
            "REDIS_CLIENT": SignupRedis(),
            "CREDENTIAL_PEPPER": "signup-test-pepper-that-is-long-enough",
            "GUEST_TOKEN_ENCRYPTION_KEY": base64.urlsafe_b64encode(bytes(range(32))).decode(),
        })
        try:
            client = signup_app.test_client()
            key = str(uuid.uuid4())
            first = client.post("/developers/api/apps", json={"name": "First", "idempotency_key": key})
            changed = client.post("/developers/api/apps", json={"name": "Second", "idempotency_key": key})
            self.assertEqual(first.status_code, 201)
            self.assertEqual(changed.status_code, 409)
            self.assertEqual(changed.json["meta"]["reason"], "idempotency_key_reused")
        finally:
            signup_app.extensions["database_engine"].dispose()

    def test_explicit_psycopg_url_is_preserved(self):
        url = "postgresql+psycopg://user@host:5432/database"
        self.assertEqual(Config.from_mapping({"DATABASE_URL": url})["DATABASE_URL"], url)


if __name__ == "__main__":
    unittest.main()
