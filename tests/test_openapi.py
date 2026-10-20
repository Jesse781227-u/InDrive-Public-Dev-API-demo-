"""The OpenAPI document and the application must agree.

A specification that describes an API other than the one in the repository is
worse than no specification, because it is believed. These tests check the
document against the running application: the routes, the operations, and the
error codes each operation can actually return.
"""

import base64
import inspect
import json
import re
import unittest
from pathlib import Path

from sqlalchemy.orm import Session

from rideops import create_app
from rideops.db import (
    ApiCredential,
    Application,
    ApplicationEnvironment,
    ApplicationScope,
    CredentialScope,
    Product,
)
from rideops.auth import credential_digest

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "src" / "rideops" / "openapi.json"
API_PREFIX = "/api/ride-ops/v1"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def load_spec():
    with SPEC_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def openapi_path(rule: str) -> str:
    """Turn a Flask rule into an OpenAPI path."""
    return re.sub(r"<[^:>]+:([^>]+)>", r"{\1}", rule)


class OpenApiDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = load_spec()
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite+pysqlite:///:memory:",
                "REDIS_CLIENT": object(),
                "AUTO_CREATE_SCHEMA": True,
                "CREDENTIAL_PEPPER": "openapi",
                "GUEST_TOKEN_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"g" * 32).decode(),
                "WEBHOOK_SECRET_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"w" * 32).decode(),
                "METRICS_TOKEN": "openapi",
            }
        )

    # -- structure ---------------------------------------------------------
    def test_the_document_declares_openapi_31(self):
        self.assertEqual(self.spec["openapi"], "3.1.0")
        self.assertIn("title", self.spec["info"])
        self.assertIn("version", self.spec["info"])
        self.assertTrue(self.spec["paths"])
        self.assertTrue(self.spec["components"]["schemas"])

    def test_every_reference_resolves(self):
        document = self.spec
        for location, reference in self._references(document):
            target = document
            for part in reference.lstrip("#/").split("/"):
                self.assertIn(part, target, f"{location} references {reference}")
                target = target[part]

    def test_operation_identifiers_are_unique(self):
        seen = set()
        for path, item in self.spec["paths"].items():
            for method, operation in item.items():
                if method not in HTTP_METHODS:
                    continue
                operation_id = operation["operationId"]
                self.assertNotIn(operation_id, seen, operation_id)
                seen.add(operation_id)

    def test_every_response_status_is_a_valid_status(self):
        for path, item in self.spec["paths"].items():
            for method, operation in item.items():
                if method not in HTTP_METHODS:
                    continue
                for status in operation["responses"]:
                    self.assertRegex(status, r"^[1-5]\d\d$", f"{method} {path}")

    def test_every_operation_declares_a_summary_and_responses(self):
        for path, item in self.spec["paths"].items():
            for method, operation in item.items():
                if method not in HTTP_METHODS:
                    continue
                self.assertTrue(operation["summary"], f"{method} {path}")
                self.assertTrue(operation["responses"], f"{method} {path}")

    # -- drift -------------------------------------------------------------
    def test_the_document_describes_every_public_route(self):
        documented = set()
        for path, item in self.spec["paths"].items():
            for method in item:
                if method in HTTP_METHODS:
                    documented.add((method, path))

        implemented = set()
        for rule in self.app.url_map.iter_rules():
            if not rule.rule.startswith(API_PREFIX):
                continue
            for method in rule.methods - {"HEAD", "OPTIONS"}:
                implemented.add((method.lower(), openapi_path(rule.rule[len(API_PREFIX):])))

        self.assertEqual(
            sorted(documented),
            sorted(implemented),
            "The document and the application describe different routes.",
        )

    def test_the_error_catalogue_matches_the_code(self):
        self.assertEqual(
            sorted(self.spec["x-error-reasons"]),
            sorted(self._all_codes_in_the_source()),
        )

    def test_each_operation_lists_only_known_error_codes(self):
        known = set(self.spec["x-error-reasons"])
        for path, item in self.spec["paths"].items():
            for method, operation in item.items():
                if method not in HTTP_METHODS:
                    continue
                for reason in operation.get("x-error-reasons", []):
                    self.assertIn(reason, known, f"{method} {path}")

    def test_each_operation_lists_the_codes_it_can_actually_return(self):
        for path, item in self.spec["paths"].items():
            for method, operation in item.items():
                if method not in HTTP_METHODS:
                    continue
                self.assertEqual(
                    sorted(operation.get("x-error-reasons", [])),
                    sorted(self._codes_by_operation().get((path, method), [])),
                    f"{method} {path}",
                )

    # -- helpers -----------------------------------------------------------
    def _references(self, node, location="$"):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "$ref" and isinstance(value, str):
                    yield location, value
                else:
                    yield from self._references(value, f"{location}.{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                yield from self._references(value, f"{location}[{index}]")

    def _all_codes_in_the_source(self):
        """Every error code anywhere in the application source."""
        pattern = re.compile(r'ApiError\(\s*\d+\s*,\s*"([a-z0-9_]+)"')
        codes = set()
        for path in (ROOT / "src" / "rideops").rglob("*.py"):
            codes.update(pattern.findall(path.read_text(encoding="utf-8")))
        return codes

    def _codes_by_operation(self):
        """The error codes each route can return, from the route's own source."""
        pattern = re.compile(r'ApiError\(\s*\d+\s*,\s*"([a-z0-9_]+)"')
        by_operation = {}
        for rule in self.app.url_map.iter_rules():
            if not rule.rule.startswith(API_PREFIX):
                continue
            view = inspect.unwrap(self.app.view_functions[rule.endpoint])
            sources = [inspect.getsource(view)]
            for name in set(re.findall(r"\b(_[a-z_][a-z0-9_]*)\(", sources[0])):
                candidate = view.__globals__.get(name)
                if candidate is not None and inspect.isfunction(candidate):
                    try:
                        sources.append(inspect.getsource(candidate))
                    except OSError:
                        pass
            codes = sorted(set(pattern.findall("\n".join(sources))))
            path = openapi_path(rule.rule[len(API_PREFIX):])
            for method in rule.methods - {"HEAD", "OPTIONS"}:
                by_operation[(path, method.lower())] = codes
        return by_operation


class OpenApiServingTests(unittest.TestCase):
    def test_the_document_is_served(self):
        app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": "sqlite+pysqlite:///:memory:",
                "REDIS_CLIENT": object(),
                "AUTO_CREATE_SCHEMA": True,
                "CREDENTIAL_PEPPER": "openapi",
                "GUEST_TOKEN_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"g" * 32).decode(),
                "WEBHOOK_SECRET_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"w" * 32).decode(),
                "METRICS_TOKEN": "openapi",
            }
        )
        response = app.test_client().get("/openapi.json")
        self.assertEqual(response.status_code, 200)
        served = json.loads(response.get_data(as_text=True))
        self.assertEqual(served["openapi"], "3.1.0")
        self.assertEqual(served, load_spec())
        app.extensions["database_engine"].dispose()


if __name__ == "__main__":
    unittest.main()
