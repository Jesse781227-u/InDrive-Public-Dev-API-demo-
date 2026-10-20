"""HTTP adapter for an approved Bolt ride service.

.. warning::

   This adapter is written against the *proposed* contract recorded in
   ``docs/bolt-integration-contract.md``. No Bolt API contract has been
   approved, no Bolt endpoint has been integrated, and this module must not be
   pointed at a production Bolt service until a Bolt owner signs off on the
   field-level contract. The request and response shapes below are the
   repository's proposal and are expected to change.

Behaviour that matters for correctness, independent of the exact field names:

* every write carries a caller-supplied idempotency key so a retry cannot
  create a second booking;
* a timeout is reported as an *uncertain* outcome, never as a clean failure,
  because the peer may have committed the booking before the response was
  lost;
* a 4xx that is not a rate limit or a timeout is a rejection and is not
  retried;
* every response is bounded, and redirects are never followed.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from bolt_sandbox.http import HttpResponse, TransportError, request
from bolt_sandbox.providers.base import (
    BookingReceipt,
    BookingRequest,
    FareEstimate,
    NotificationReceipt,
    NotificationRequest,
    PricingRequest,
    ProviderOutcomeUncertain,
    ProviderRejected,
    ProviderUnavailable,
    RideEstimateResult,
    RouteEstimate,
    ServiceProduct,
)

RETRYABLE_STATUSES = {408, 423, 425, 429, 500, 502, 503, 504, 507, 509}


class BoltRideProvider:
    """Talks to the owning Bolt ride service over HTTPS."""

    name = "bolt"
    is_external = True

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        timeout_seconds: float = 5.0,
        verify_tls: bool = True,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout_seconds
        self._verify_tls = verify_tls

    # -- catalogue ----------------------------------------------------------
    def list_ride_products(self, environment: str) -> list[ServiceProduct]:
        response = self._request(
            "GET",
            "/ride-products",
            query={"environment": environment},
        )
        payload = _data(response)
        items = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise ProviderUnavailable("The catalogue response was not a list of products.")
        products: list[ServiceProduct] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            external_id = item.get("id")
            if not isinstance(external_id, str) or not external_id:
                continue
            products.append(
                ServiceProduct(
                    external_id=external_id,
                    display_name=str(item.get("display_name", external_id)),
                    service_type=str(item.get("service_type", "ride")),
                    currency=str(item.get("currency", "EUR")),
                    timezone_name=str(item.get("timezone", "UTC")),
                    environment=environment,
                    capabilities=item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {},
                    availability=str(item.get("availability", "unavailable")),
                    availability_source=str(item.get("availability_source", "bolt_catalogue")),
                    source="bolt_catalogue",
                    source_version=str(item.get("source_version", "unknown")),
                )
            )
        return products

    # -- pricing ------------------------------------------------------------
    def estimate_ride(self, request_: PricingRequest) -> RideEstimateResult:
        body = {
            "product_id": request_.product.external_id,
            "booking_mode": request_.booking_mode,
            "pickup": request_.pickup,
            "dropoff": request_.dropoff,
            "stops": request_.stops,
            "pickup_at": _iso(request_.pickup_at),
            "booked_local_date": request_.booked_local_date,
            "timezone": request_.timezone_name,
        }
        response = self._request("POST", "/ride-estimates", json_body=body)
        payload = _data(response)
        fare = payload.get("fare") if isinstance(payload, dict) else None
        route = payload.get("route") if isinstance(payload, dict) else None
        if not isinstance(fare, dict):
            raise ProviderUnavailable("The estimate response did not contain a fare.")
        minimum = _as_int(fare.get("minimum"))
        maximum = _as_int(fare.get("maximum"))
        if minimum is None or maximum is None or minimum < 0 or maximum < minimum:
            raise ProviderUnavailable("The estimate response contained an invalid fare range.")
        currency = fare.get("currency")
        if not isinstance(currency, str) or len(currency) != 3:
            currency = request_.product.currency
        source_version = str(payload.get("pricing_source_version", "unknown"))
        return RideEstimateResult(
            fare=FareEstimate(
                minimum_minor=minimum,
                maximum_minor=maximum,
                currency=currency.upper(),
                source=str(payload.get("pricing_source", "bolt_pricing")),
                source_version=source_version,
            ),
            route=RouteEstimate(
                distance_meters=_as_int(route.get("distance_meters")) if isinstance(route, dict) else None,
                duration_seconds=_as_int(route.get("duration_seconds")) if isinstance(route, dict) else None,
                source=str(payload.get("routing_source", "bolt_routing")),
                source_version=str(payload.get("routing_source_version", "unknown")),
            ),
            availability=str(payload.get("availability", "unavailable")),
            availability_source=str(payload.get("availability_source", "bolt_availability")),
            source_version=source_version,
        )

    # -- booking ------------------------------------------------------------
    def submit_booking(self, booking: BookingRequest) -> BookingReceipt:
        body = {
            "reference": booking.reference,
            "product_id": booking.product_external_id,
            "booking_mode": booking.booking_mode,
            "pickup": booking.pickup,
            "dropoff": booking.dropoff,
            "stops": booking.stops,
            "pickup_at": _iso(booking.pickup_at),
            "booked_local_date": booking.booked_local_date,
            "timezone": booking.timezone_name,
            "requester": booking.requester,
            "passenger": booking.passenger,
            "driver_note": booking.driver_note,
            "expense_note": booking.expense_note,
        }
        response = self._request(
            "POST",
            "/bookings",
            json_body=body,
            idempotency_key=booking.idempotency_key,
        )
        return self._receipt(response, booking.reference)

    def fetch_booking(self, reference: str) -> BookingReceipt | None:
        response = self._request("GET", f"/bookings/{reference}")
        if response.status == 404:
            return None
        return self._receipt(response, reference)

    # -- booking changes ----------------------------------------------------
    def cancel_booking(self, reference: str, idempotency_key: str) -> BookingReceipt:
        response = self._request(
            "POST",
            f"/bookings/{reference}/cancel",
            json_body={"reference": reference},
            idempotency_key=idempotency_key,
        )
        return self._receipt(response, reference)

    def reschedule_booking(
        self,
        reference: str,
        pickup_at: datetime,
        idempotency_key: str,
    ) -> BookingReceipt:
        response = self._request(
            "POST",
            f"/bookings/{reference}/reschedule",
            json_body={"reference": reference, "pickup_at": _iso(pickup_at)},
            idempotency_key=idempotency_key,
        )
        return self._receipt(response, reference)

    # -- notifications -------------------------------------------------------
    def send_notification(self, message: NotificationRequest) -> NotificationReceipt:
        body = {
            "reference": message.reference,
            "channel": message.channel,
            "template_key": message.template_key,
            "recipient_phone": message.recipient_phone,
            "locale": message.locale,
            "variables": message.variables,
        }
        response = self._request(
            "POST",
            "/notifications",
            json_body=body,
            idempotency_key=f"notification:{message.reference}",
        )
        payload = _data(response)
        if not isinstance(payload, dict):
            raise ProviderUnavailable("The notification response was not an object.")
        external_id = payload.get("id")
        if not isinstance(external_id, str) or not external_id:
            raise ProviderUnavailable("The notification response did not contain a message identifier.")
        return NotificationReceipt(
            external_message_id=external_id,
            status=str(payload.get("status", "accepted")),
            source="bolt_messaging",
            source_version=str(payload.get("source_version", "unknown")),
        )

    # -- internals ----------------------------------------------------------
    def _receipt(self, response: HttpResponse, reference: str) -> BookingReceipt:
        payload = _data(response)
        if not isinstance(payload, dict):
            raise ProviderUnavailable("The booking response was not an object.")
        external_id = payload.get("id")
        if not isinstance(external_id, str) or not external_id:
            raise ProviderUnavailable("The booking response did not contain a booking identifier.")
        driver = payload.get("driver")
        return BookingReceipt(
            external_booking_id=external_id,
            status=str(payload.get("status", "accepted")),
            source="bolt_booking",
            source_version=str(payload.get("source_version", "unknown")),
            provider_status=str(payload.get("provider_status", payload.get("status", ""))),
            driver=driver if isinstance(driver, dict) else None,
            received_at=_now(),
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        query: dict[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> HttpResponse:
        url = f"{self._base_url}{path}"
        if query:
            from urllib.parse import urlencode

            url = f"{url}?{urlencode(query)}"
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
            "User-Agent": "bolt-ride-ops/0.1",
        }
        body = None
        if json_body is not None:
            body = json.dumps(json_body, separators=(",", ":"), sort_keys=True).encode()
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        try:
            response = request(
                url,
                method=method,
                headers=headers,
                body=body,
                timeout_seconds=self._timeout,
                verify_tls=self._verify_tls,
            )
        except TransportError as error:
            if error.uncertain:
                raise ProviderOutcomeUncertain(
                    "The booking system's answer was not received; the outcome must be reconciled.",
                ) from error
            raise ProviderUnavailable(
                "The booking system could not be reached."
            ) from error

        if 200 <= response.status < 300:
            return response
        if response.status in RETRYABLE_STATUSES:
            raise ProviderUnavailable(
                f"The booking system returned status {response.status}."
            )
        raise ProviderRejected(
            f"The booking system refused the request with status {response.status}."
        )


def _data(response: HttpResponse) -> Any:
    try:
        payload = response.json()
    except TransportError as error:
        raise ProviderUnavailable("The booking system returned an unreadable response.") from error
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _now() -> datetime:
    return datetime.now(timezone.utc)
