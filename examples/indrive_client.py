"""Small standard-library client for the inDrive sandbox API.

Use this from a server-side app. Do not place API keys in browser JavaScript.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from typing import Any


class InDriveError(RuntimeError):
    def __init__(self, status: int, payload: dict[str, Any]):
        meta = payload.get("meta", {})
        self.status = status
        self.reason = meta.get("reason", "request_failed")
        self.debug_id = meta.get("debug_id")
        super().__init__(meta.get("message", f"inDrive returned HTTP {status}"))


class InDriveClient:
    def __init__(self, base_url: str, api_key: str, *, timeout: float = 10):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
    ):
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if method.upper() in {"POST", "PATCH", "PUT", "DELETE"}:
            headers["Idempotency-Key"] = idempotency_key or str(uuid.uuid4())
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            headers=headers,
            method=method.upper(),
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            try:
                details = json.loads(error.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                details = {}
            raise InDriveError(error.code, details) from error

    def create_on_demand_ride(self, product_id: str, offered_fare_minor: int | None = None):
        """Example of the estimate-then-create flow using Lagos locations."""
        estimate = self.request("POST", "/ride-estimates", {
            "product_id": product_id,
            "booking_mode": "on_demand",
            "pickup": {"latitude": 6.5244, "longitude": 3.3792, "address": "Lagos Island"},
            "dropoff": {"latitude": 6.6018, "longitude": 3.3515, "address": "Ikeja"},
        })
        fare = offered_fare_minor if offered_fare_minor is not None else estimate["fare"]["recommended"]
        return self.request("POST", "/rides", {
            "estimate_id": estimate["id"],
            "requester": {"name": "Example business", "email": "integrations@example.test"},
            "passenger": {"name": "Example passenger", "phone": "+2348012345678"},
            "offered_fare": fare,
        })


def verify_webhook(
    secret: str,
    timestamp: str,
    raw_body: bytes,
    signature: str,
    *,
    tolerance_seconds: int = 300,
    now: int | None = None,
) -> bool:
    """Verify the raw request body and reject timestamps outside the replay window."""
    try:
        parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed_timestamp.tzinfo is None or parsed_timestamp.utcoffset() is None:
            return False
        timestamp_bytes = timestamp.encode("ascii")
    except (ValueError, UnicodeEncodeError):
        return False
    current_time = int(time.time()) if now is None else now
    if abs(current_time - parsed_timestamp.timestamp()) > tolerance_seconds:
        return False
    digest = hmac.new(
        secret.encode("utf-8"),
        timestamp_bytes + b"." + raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature, "v1=" + digest)


if __name__ == "__main__":
    import os

    client = InDriveClient(
        os.getenv("INDRIVE_API_URL", "http://localhost:5055/api/indrive/v1"),
        os.environ["INDRIVE_API_KEY"],
    )
    try:
        print(json.dumps(client.request("GET", "/products?service_type=ride"), indent=2))
    except InDriveError as error:
        print(f"inDrive {error.status} {error.reason}: {error} (debug_id={error.debug_id})")
