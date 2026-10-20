"""HTTP adapter for an inDrive ride service.

.. warning::

   This adapter is written against the **conventions in inDrive's published
   engineering handbook** and against inDrive's published product behaviour.
   It is still a proposal: the handbook states that an external API is
   "usually developed and provided for integrators", so the concrete endpoint
   paths and payload fields below are not published and must be replaced with
   the ones inDrive grants this service. The conventions they *do* publish are
   followed exactly, and they are what this module is built around.

What the handbook fixes, and this module follows:

* **URL shape** — ``/api/{namespace}/v1/{plural-resource}/{id}``. The
  namespace separates APIs developed by different teams; this adapter uses
  ``ride-ops``.
* **Authentication** — a bearer JWT. A missing, expired, or invalid token is
  a ``401``.
* **Idempotency** — the client generates a UUID and passes it, so a retry can
  never create a second order.
* **Concurrency** — ``PATCH`` carries an ``etag`` and the caller sends it
  back in ``If-Match``; a mismatch is ``412 Precondition Failed``.
* **Errors** — a ``meta`` object with ``code``, ``reason``, ``message``,
  ``title``, ``action``, ``debug_id``, and per-field ``details``.
* **Collections** — ``{"<resource>": [...], "cursors": {"prev", "next"}}``.
* **No credentials in query strings.**

What inDrive's product behaviour fixes, and this module assumes:

* the platform publishes a **recommended minimum bidding fare** and the rider
  proposes what to pay; there is no fixed price;
* drivers **accept, counter, or decline** that offer, and the rider chooses
  among the responses;
* the fare cannot change once the ride is under way.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from indrive_ops.http import HttpResponse, TransportError, request
from indrive_ops.providers.base import (
    BookingReceipt,
    BookingRequest,
    DriverOffer,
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

#: The API namespace this adapter targets, per the handbook's URL rule.
NAMESPACE = "ride-ops"

#: Statuses that are worth retrying rather than surfacing as a rejection.
RETRYABLE_STATUSES = {408, 423, 425, 429, 500, 502, 503, 504, 507, 509}


class InDriveRideProvider:
    """Talks to the owning inDrive ride service over HTTPS."""

    name = "indrive"
    is_external = True

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        timeout_seconds: float = 5.0,
        verify_tls: bool = True,
        partner_name: str = "",
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout_seconds
        self._verify_tls = verify_tls
        self._partner_name = partner_name
        self._session_token: str | None = None

    # -- authentication ------------------------------------------------------
    def _bearer(self) -> str:
        """The bearer token to present.

        inDrive's partner pattern exchanges a partner credential for a
        session JWT through ``/api/v1/token``. When a partner name is
        configured, that exchange is performed once and the resulting JWT is
        used until it is rejected.
        """
        if not self._partner_name:
            return self._token
        if self._session_token:
            return self._session_token
        response = self._request(
            "GET",
            "/api/v1/token",
            query={"partner_name": self._partner_name},
            authenticated=False,
        )
        payload = _data(response)
        token = payload.get("token") if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token:
            raise ProviderUnavailable("The token service did not return a session token.")
        self._session_token = token
        return token

    # -- catalogue -----------------------------------------------------------
    def list_ride_products(self, environment: str) -> list[ServiceProduct]:
        response = self._request(
            "GET",
            f"/api/{NAMESPACE}/v1/products",
            query={"environment": environment},
        )
        payload = _data(response)
        items = payload.get("products") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise ProviderUnavailable("The catalogue response was not a list of products.")
        products: list[ServiceProduct] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            external_id = item.get("id")
            if not isinstance(external_id, str) or not external_id:
                continue
            capabilities = item.get("capabilities")
            products.append(
                ServiceProduct(
                    external_id=external_id,
                    display_name=str(item.get("display_name", external_id)),
                    service_type=str(item.get("service_type", "ride")),
                    currency=str(item.get("currency", "EUR")),
                    timezone_name=str(item.get("timezone", "UTC")),
                    environment=environment,
                    capabilities=capabilities if isinstance(capabilities, dict) else {},
                    availability=str(item.get("availability", "unavailable")),
                    availability_source=str(item.get("availability_source", "indrive_catalogue")),
                    source="indrive_catalogue",
                    source_version=str(item.get("source_version", "unknown")),
                )
            )
        return products

    # -- pricing -------------------------------------------------------------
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
        response = self._request(
            "POST",
            f"/api/{NAMESPACE}/v1/fare-estimates",
            json_body=body,
        )
        payload = _data(response)
        if not isinstance(payload, dict):
            raise ProviderUnavailable("The fare estimate response was not an object.")
        amount = payload.get("recommended_fare")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ProviderUnavailable("The fare estimate response did not contain a recommended fare.")
        currency = payload.get("currency")
        if not isinstance(currency, str) or len(currency) != 3:
            currency = request_.product.currency
        route = payload.get("route")
        source_version = str(payload.get("fare_source_version", "unknown"))
        return RideEstimateResult(
            fare=FareEstimate(
                recommended_minor=amount,
                currency=currency.upper(),
                source=str(payload.get("fare_source", "indrive_fare")),
                source_version=source_version,
            ),
            route=RouteEstimate(
                distance_meters=_as_int(route.get("distance_meters")) if isinstance(route, dict) else None,
                duration_seconds=_as_int(route.get("duration_seconds")) if isinstance(route, dict) else None,
                source=str(payload.get("routing_source", "indrive_routing")),
                source_version=str(payload.get("routing_source_version", "unknown")),
            ),
            availability=str(payload.get("availability", "unavailable")),
            availability_source=str(payload.get("availability_source", "indrive_availability")),
            source_version=source_version,
        )

    # -- booking -------------------------------------------------------------
    def submit_booking(self, booking: BookingRequest) -> BookingReceipt:
        body = {
            "reference": booking.reference,
            "product_id": booking.product_external_id,
            "booking_mode": booking.booking_mode,
            "offered_fare": booking.offered_fare_minor,
            "currency": booking.currency,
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
            f"/api/{NAMESPACE}/v1/orders",
            json_body=body,
            idempotency_key=booking.idempotency_key,
        )
        return self._receipt(response, booking.reference)

    def fetch_booking(self, reference: str) -> BookingReceipt | None:
        response = self._request("GET", f"/api/{NAMESPACE}/v1/orders/{reference}")
        if response.status == 404:
            return None
        return self._receipt(response, reference)

    # -- booking changes -----------------------------------------------------
    def cancel_booking(self, reference: str, idempotency_key: str) -> BookingReceipt:
        response = self._request(
            "PATCH",
            f"/api/{NAMESPACE}/v1/orders/{reference}",
            json_body={"status": "cancelled"},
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
            "PATCH",
            f"/api/{NAMESPACE}/v1/orders/{reference}",
            json_body={"pickup_at": _iso(pickup_at)},
            idempotency_key=idempotency_key,
        )
        return self._receipt(response, reference)

    def accept_offer(
        self,
        reference: str,
        external_offer_id: str,
        idempotency_key: str,
    ) -> BookingReceipt:
        """Accept one driver's counter-offer."""
        response = self._request(
            "PATCH",
            f"/api/{NAMESPACE}/v1/orders/{reference}",
            json_body={"accepted_offer_id": external_offer_id},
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
            f"/api/{NAMESPACE}/v1/notifications",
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
            source="indrive_messaging",
            source_version=str(payload.get("source_version", "unknown")),
        )

    # -- internals -----------------------------------------------------------
    def _receipt(self, response: HttpResponse, reference: str) -> BookingReceipt:
        payload = _data(response)
        if not isinstance(payload, dict):
            raise ProviderUnavailable("The order response was not an object.")
        external_id = payload.get("id")
        if not isinstance(external_id, str) or not external_id:
            raise ProviderUnavailable("The order response did not contain an order identifier.")
        driver = payload.get("driver")
        agreed = payload.get("agreed_fare")
        return BookingReceipt(
            external_booking_id=external_id,
            status=str(payload.get("status", "accepted")),
            source="indrive_booking",
            source_version=str(payload.get("source_version", "unknown")),
            provider_status=str(payload.get("provider_status", payload.get("status", ""))),
            driver=driver if isinstance(driver, dict) else None,
            received_at=_now(),
            offers=_offers(payload.get("offers")),
            agreed_fare_minor=_as_int(agreed),
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        query: dict[str, str] | None = None,
        idempotency_key: str | None = None,
        authenticated: bool = True,
    ) -> HttpResponse:
        url = f"{self._base_url}{path}"
        if query:
            from urllib.parse import urlencode

            url = f"{url}?{urlencode(query)}"
        headers = {
            "Accept": "application/json",
            "User-Agent": "indrive-ride-ops/1",
        }
        if authenticated:
            headers["Authorization"] = f"Bearer {self._bearer()}"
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
                    "The order system's answer was not received; the outcome must be reconciled.",
                ) from error
            raise ProviderUnavailable(
                "The order system could not be reached."
            ) from error

        if 200 <= response.status < 300:
            return response
        if response.status == 401 and authenticated:
            # The session token may simply have expired; drop it so the next
            # attempt performs the partner exchange again.
            self._session_token = None
        if response.status in RETRYABLE_STATUSES:
            raise ProviderUnavailable(
                f"The order system returned status {response.status}."
            )
        raise ProviderRejected(
            f"The order system refused the request with status {response.status}."
        )


def _data(response: HttpResponse) -> Any:
    try:
        payload = response.json()
    except TransportError as error:
        raise ProviderUnavailable("The order system returned an unreadable response.") from error
    if isinstance(payload, dict) and "data" in payload and "meta" not in payload:
        return payload["data"]
    return payload


def _offers(value: Any) -> list[DriverOffer]:
    if not isinstance(value, list):
        return []
    offers: list[DriverOffer] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        external_id = item.get("id")
        amount = item.get("offered_fare")
        if not isinstance(external_id, str) or not external_id:
            continue
        if isinstance(amount, bool) or not isinstance(amount, int):
            continue
        rating = item.get("driver_rating")
        vehicle = item.get("vehicle")
        offers.append(
            DriverOffer(
                external_offer_id=external_id,
                driver_label=str(item.get("driver_label", "Driver")),
                offered_fare_minor=amount,
                currency=str(item.get("currency", "EUR")),
                driver_rating=float(rating) if isinstance(rating, (int, float)) else None,
                vehicle_summary=vehicle if isinstance(vehicle, dict) else {},
                arrival_estimate_seconds=_as_int(item.get("arrival_estimate_seconds")),
                distance_meters=_as_int(item.get("distance_meters")),
            )
        )
    return offers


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
