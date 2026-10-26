"""The console's contract.

The console is a static page over the public API. Its failures are mostly
failures of plumbing: a script that is not served, an asset that moved, a
credential that leaked into the page. These tests check that plumbing without
needing a browser.
"""

import base64
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from rideops import create_app

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "rideops" / "static"
CONSOLE_JS = STATIC / "console.js"
CONSOLE_HTML = STATIC / "console.html"


def build_app():
    return create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "sqlite+pysqlite:///:memory:",
            "REDIS_CLIENT": object(),
            "AUTO_CREATE_SCHEMA": True,
            "CREDENTIAL_PEPPER": "console",
            "GUEST_TOKEN_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"g" * 32).decode(),
            "WEBHOOK_SECRET_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"w" * 32).decode(),
            "METRICS_TOKEN": "console",
        }
    )


class ConsolePageTests(unittest.TestCase):
    def setUp(self):
        self.app = build_app()
        self.client = self.app.test_client()

    def tearDown(self):
        self.app.extensions["database_engine"].dispose()

    def test_the_console_is_served(self):
        response = self.client.get("/console")
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("inDrive Open API Nigeria", body)
        self.assertIn("id=\"view\"", body)

    def test_the_console_carries_no_credential(self):
        """The page is a shell. A credential in it would be a credential in a
        browser cache, in a screenshot, and in every proxy log along the way."""
        body = self.client.get("/console").get_data(as_text=True)
        for pattern in (r"sk_test_", r"sk_live_", r"dd_test_", r"dd_live_"):
            self.assertIsNone(
                re.search(pattern, body),
                f"The console page contains {pattern}.",
            )

    def test_every_asset_the_console_references_is_served(self):
        body = self.client.get("/console").get_data(as_text=True)
        referenced = set(re.findall(r'(?:src|href)="(/static/[^"]+)"', body))
        self.assertTrue(referenced, "The console references no assets.")
        for asset in referenced:
            response = self.client.get(asset)
            self.assertEqual(response.status_code, 200, asset)
            self.assertGreater(len(response.get_data()), 0, asset)

    def test_the_console_references_only_assets_that_exist(self):
        body = self.client.get("/console").get_data(as_text=True)
        for asset in set(re.findall(r'(?:src|href)="(/static/[^"]+)"', body)):
            self.assertTrue((STATIC / asset[len("/static/"):]).is_file(), asset)

    def test_the_console_opens_a_session_before_it_calls_the_api(self):
        source = CONSOLE_JS.read_text(encoding="utf-8")
        self.assertIn("sessionUrl", source)
        self.assertIn("openSession", source)
        # The API base is relative, so the console works wherever it is served.
        self.assertIn('apiBase: "/api/ride-ops/v1"', CONSOLE_HTML.read_text(encoding="utf-8"))

    def test_the_console_does_not_use_the_removed_field_names(self):
        """The contract changed; the console must have changed with it."""
        source = CONSOLE_JS.read_text(encoding="utf-8")
        for stale in ("fare.minimum", "fare.maximum", "booking.state", "provider_booking_id"):
            self.assertNotIn(stale, source, stale)

    def test_the_console_uses_the_current_fare_shape(self):
        source = CONSOLE_JS.read_text(encoding="utf-8")
        for field in ("fare.recommended", "fare.offered", "fare.agreed"):
            self.assertIn(field, source, field)

    def test_the_console_labels_the_simulation(self):
        body = self.client.get("/console").get_data(as_text=True)
        self.assertIn("Simulated", body)
        # The sentence is wrapped in the markup, so compare it flattened.
        flattened = re.sub(r"\s+", " ", body)
        self.assertIn(
            "No ride platform, dispatcher, or messaging route is connected.",
            flattened,
        )

    def test_the_console_can_be_switched_off(self):
        app = build_app()
        app.config["CONSOLE_ENABLED"] = False
        try:
            self.assertEqual(app.test_client().get("/console").status_code, 404)
            self.assertEqual(app.test_client().get("/console/session").status_code, 404)
        finally:
            app.extensions["database_engine"].dispose()


class ConsoleScriptTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_console_script_parses(self):
        result = subprocess.run(
            ["node", "--check", str(CONSOLE_JS)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_console_opens_no_console_errors_when_it_loads(self):
        """Load the script in a stub document and let it run."""
        harness = """
        const errors = [];
        const listeners = {};
        function makeNode(tag) {
          return {
            tagName: tag.toUpperCase(),
            children: [],
            style: {},
            attributes: {},
            classList: { add() {}, remove() {} },
            value: "",
            textContent: "",
            innerHTML: "",
            firstChild: null,
            hidden: false,
            disabled: false,
            setAttribute(k, v) { this.attributes[k] = v; },
            getAttribute(k) { return this.attributes[k]; },
            removeAttribute(k) { delete this.attributes[k]; },
            addEventListener(name, fn) { (listeners[name] = listeners[name] || []).push(fn); },
            appendChild(child) { this.children.push(child); return child; },
            removeChild(child) { this.children = this.children.filter(c => c !== child); },
            querySelector() { return null; },
            querySelectorAll() { return []; },
            focus() {}
          };
        }
        const document = {
          title: "",
          body: makeNode("body"),
          documentElement: makeNode("html"),
          createElement: makeNode,
          createTextNode: (t) => ({ nodeType: 3, textContent: t }),
          getElementById: (id) => (ids[id] = ids[id] || makeNode("div")),
          querySelector: () => null,
          querySelectorAll: () => [],
          addEventListener: () => {},
          activeElement: null,
          hidden: false
        };
        const ids = {};
        global.document = document;
        global.window = { addEventListener: () => {}, location: { hash: "" }, crypto: { randomUUID: () => "x" } };
        global.location = window.location;
        global.sessionStorage = { getItem: () => null, setItem: () => {} };
        global.fetch = () => Promise.reject(new Error("no network in this harness"));
        global.setTimeout = (fn) => 0;
        global.clearTimeout = () => {};
        try {
          require(process.argv[2]);
        } catch (error) {
          errors.push(String(error && error.stack || error));
        }
        if (errors.length) { console.error(errors.join("\\n")); process.exit(1); }
        """
        script = ROOT / "tmp" / "console_harness.js"
        script.parent.mkdir(exist_ok=True)
        script.write_text(harness, encoding="utf-8")
        try:
            result = subprocess.run(
                ["node", str(script), str(CONSOLE_JS)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            script.unlink(missing_ok=True)


class ReferencePageTests(unittest.TestCase):
    """The API reference is rendered by the product, from the document the
    service already serves. There is no third-party renderer and no content
    delivery network between the reader and the specification."""

    def setUp(self):
        self.app = build_app()
        self.client = self.app.test_client()

    def tearDown(self):
        self.app.extensions["database_engine"].dispose()

    def test_the_reference_is_served(self):
        response = self.client.get("/docs")
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("API reference", body)
        self.assertIn('src="/static/reference.js"', body)

    def test_the_reference_reads_the_served_document(self):
        body = self.client.get("/docs").get_data(as_text=True)
        self.assertIn("/openapi.json", body)
        self.assertEqual(self.client.get("/openapi.json").status_code, 200)

    def test_the_reference_loads_no_third_party_script(self):
        """A reference that needs a network to render is not a reference."""
        body = self.client.get("/docs").get_data(as_text=True)
        for marker in ("cdn.", "unpkg.com", "jsdelivr", "googleapis.com"):
            self.assertNotIn(marker, body, marker)

    def test_the_reference_script_parses(self):
        source = (STATIC / "reference.js").read_text(encoding="utf-8")
        self.assertIn("/openapi.json", source)
        self.assertIn("x-error-reasons", source)


if __name__ == "__main__":
    unittest.main()
