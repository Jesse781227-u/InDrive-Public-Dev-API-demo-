import unittest

from bolt_sandbox import create_app
from bolt_sandbox.config import Config
from redis.exceptions import ConnectionError as RedisConnectionError


class HealthyRedis:
    def ping(self):
        return True


class UnavailableRedis:
    def ping(self):
        raise RedisConnectionError("not available")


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
        self.assertEqual(response.json["error"]["code"], "resource_not_found")
        self.assertEqual(
            response.json["error"]["request_id"],
            response.headers["X-Request-Id"],
        )

    def test_method_not_allowed_preserves_allow_header(self):
        response = self.client.post("/health/live")
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.json["error"]["code"], "method_not_allowed")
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

    def test_explicit_psycopg_url_is_preserved(self):
        url = "postgresql+psycopg://user@host:5432/database"
        self.assertEqual(Config.from_mapping({"DATABASE_URL": url})["DATABASE_URL"], url)


if __name__ == "__main__":
    unittest.main()
