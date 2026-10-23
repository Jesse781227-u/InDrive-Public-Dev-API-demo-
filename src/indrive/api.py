from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import re
import secrets
import uuid
from datetime import date, datetime, time, timedelta, timezone
from functools import wraps
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from indrive.auth import Principal, credential_digest, enforce_rate_limit, require_device_scope, require_scope
from indrive.crypto import decrypt, encrypt, guest_token_digest
from indrive.db import (
    Delivery,
    DeliveryCourier,
    DeliveryCourierAssignment,
    DeliveryOffer,
    DeliveryQuote,
    DeliveryTransition,
    ApiCredential,
    CredentialScope,
    Driver,
    DriverDeviceCredential,
    Event,
    GuestAction,
    Product,
    Ride,
    RideDriverStatusUpdate,
    RideOffer,
    RideDriverAssignment,
    RideEstimate,
    RideLocationUpdate,
    RideTransition,
    WebhookDelivery,
    WebhookEndpoint,
    utcnow,
)
from indrive.delivery_states import (
    DeliveryActor,
    DeliveryStatus,
    InvalidDeliveryTransition,
    validate_delivery_transition,
)
from indrive.errors import ApiError
from indrive.providers import (
    PricingRequest,
    ProviderError,
    service_product_from_row,
)
from indrive.providers.simulation import recommended_fare_from_capabilities
from indrive.repository import (
    claim_idempotency,
    complete_idempotency,
    consume_quote,
    emit_event,
    new_public_id,
    schedule_job,
)
from indrive.ride_states import (
    InvalidRideTransition,
    RideActor,
    RideMode,
    RideStatus,
    initial_ride_status,
    validate_ride_transition,
)
from indrive.webhook_service import (
    create_endpoint,
    current_secret_version,
    queue_replay,
    rotate_secret,
)

api = Blueprint("api", __name__, url_prefix="/api/indrive/v1")
_PHONE = re.compile(r"^\+[1-9][0-9]{7,14}$")
_RFC3339_INSTANT = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$"
)


@api.get("/keys")
@require_scope("keys:read")
def list_api_keys():
    principal: Principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session:
        credentials = session.scalars(
            select(ApiCredential).where(
                ApiCredential.application_id == principal.application_id,
                ApiCredential.environment == principal.environment,
            ).order_by(ApiCredential.created_at.desc())
        ).all()
        data = []
        for credential in credentials:
            scopes = session.scalars(select(CredentialScope.scope).where(
                CredentialScope.credential_id == credential.id,
                CredentialScope.application_id == principal.application_id,
                CredentialScope.environment == principal.environment,
            )).all()
            data.append({
                "id": credential.public_id,
                "name": credential.name,
                "environment": credential.environment,
                "status": credential.status,
                "scopes": sorted(scopes),
                "created_at": credential.created_at.isoformat(),
                "expires_at": credential.expires_at.isoformat() if credential.expires_at else None,
            })
    return jsonify({"keys": data})


@api.post("/keys")
@require_scope("keys:write")
def create_api_key():
    principal: Principal = g.principal
    body = _json_object()
    name = _required_string(body.get("name"), "name", 120)
    requested_scopes = body.get("scopes", sorted(principal.scopes))
    if not isinstance(requested_scopes, list) or not all(isinstance(scope, str) for scope in requested_scopes):
        raise ApiError(422, "invalid_field", "scopes must be an array of scope names.", field="scopes")
    scopes = frozenset(requested_scopes)
    if not scopes or not scopes.issubset(principal.scopes):
        raise ApiError(422, "invalid_field", "A new key can grant only scopes held by this key.", field="scopes")
    public_id, secret = secrets.token_urlsafe(12), secrets.token_urlsafe(36)
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(
                session, principal, "POST:/v1/keys", _idempotency_key(body), body
            )
            if not is_new:
                if record.response_secret_ciphertext is None:
                    raise ApiError(409, "key_secret_unavailable", "This key creation cannot be replayed; use a new idempotency key.")
                response_body = json.loads(decrypt(record.response_secret_ciphertext))
            else:
                credential = ApiCredential(
                    public_id=public_id,
                    application_id=principal.application_id,
                    environment=principal.environment,
                    name=name,
                    secret_hash=credential_digest(secret, current_app.config["CREDENTIAL_PEPPER"]),
                )
                session.add(credential)
                session.flush()
                session.add_all(CredentialScope(
                    credential_id=credential.id,
                    application_id=principal.application_id,
                    environment=principal.environment,
                    scope=scope,
                ) for scope in scopes)
                response_body = {"data": {
                    "id": public_id,
                    "name": name,
                    "environment": principal.environment,
                    "api_key": f"sk_{principal.environment}_{public_id}.{secret}",
                    "scopes": sorted(scopes),
                    "key_warning": "Copy this key now. Key listings never reveal it; the same idempotency key can replay this response.",
                }}
                try:
                    encrypted_response = encrypt(json.dumps(response_body, separators=(",", ":")))
                except RuntimeError as error:
                    raise ApiError(503, "key_management_unavailable", "Key replay encryption is not configured.") from error
                complete_idempotency(
                    record,
                    201,
                    {"data": {key: value for key, value in response_body["data"].items() if key != "api_key"}},
                    encrypted_secret_response=encrypted_response,
                )
        response = jsonify(response_body)
        response.status_code = 201
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


@api.delete("/keys/<string:key_id>")
@require_scope("keys:write")
def revoke_api_key(key_id: str):
    principal: Principal = g.principal
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(
                session,
                principal,
                f"DELETE:/v1/keys/{key_id}",
                _idempotency_key({}),
                {},
            )
            if not is_new:
                result_body = record.response_body
            else:
                credential = session.scalar(select(ApiCredential).where(
                    ApiCredential.public_id == key_id,
                    ApiCredential.application_id == principal.application_id,
                    ApiCredential.environment == principal.environment,
                ))
                if credential is None:
                    raise ApiError(404, "key_not_found", "The API key was not found.")
                credential.status = "revoked"
                result_body = {"data": {"id": key_id, "status": "revoked"}}
                complete_idempotency(record, 200, result_body)
        response = jsonify(result_body)
        response.status_code = 200
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


@api.get("/usage")
@require_scope("usage:read")
def application_usage():
    from datetime import timedelta
    from sqlalchemy import func
    from indrive.db import RequestObservation

    principal: Principal = g.principal
    try:
        days = int(request.args.get("days", "7"))
    except ValueError as error:
        raise ApiError(400, "invalid_query", "days must be an integer from 1 to 30.", field="days") from error
    if not 1 <= days <= 30:
        raise ApiError(400, "invalid_query", "days must be an integer from 1 to 30.", field="days")
    since = utcnow() - timedelta(days=days)
    with Session(current_app.extensions["database_engine"]) as session:
        rows = session.execute(
            select(RequestObservation.route, RequestObservation.method,
                   func.count(RequestObservation.id),
                   func.sum(case((RequestObservation.status_code >= 400, 1), else_=0)))
            .where(RequestObservation.application_id == principal.application_id,
                   RequestObservation.environment == principal.environment,
                   RequestObservation.occurred_at >= since)
            .group_by(RequestObservation.route, RequestObservation.method)
            .order_by(RequestObservation.route, RequestObservation.method)
        ).all()
    endpoints = [{"route": route, "method": method, "requests": count, "errors": errors or 0} for route, method, count, errors in rows]
    return jsonify({"data": {
        "application_id": principal.application_public_id,
        "environment": principal.environment,
        "period_days": days,
        "requests": sum(row["requests"] for row in endpoints),
        "errors": sum(row["errors"] for row in endpoints),
        "rate_limit_per_minute": int(current_app.config["RATE_LIMIT_PER_MINUTE"]),
        "endpoints": endpoints,
    }})


def _json_object() -> dict[str, Any]:
    if not request.is_json:
        raise ApiError(400, "invalid_json", "A JSON request body is required.")
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise ApiError(400, "invalid_json", "The JSON body must be an object.")
    return value


def _required_string(value: Any, field: str, maximum: int = 500) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ApiError(422, "invalid_field", f"{field} must be a non-empty string.", field=field)
    return value.strip()


def _optional_string(value: Any, field: str, maximum: int = 500) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > maximum:
        raise ApiError(422, "invalid_field", f"{field} must be a string no longer than {maximum} characters.", field=field)
    return value.strip() or None


def _point(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ApiError(422, "invalid_field", f"{field} must be an object.", field=field)
    latitude, longitude = value.get("latitude"), value.get("longitude")
    if (
        isinstance(latitude, bool)
        or isinstance(longitude, bool)
        or not isinstance(latitude, (int, float))
        or not isinstance(longitude, (int, float))
        or not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        raise ApiError(422, "invalid_field", f"{field} coordinates are invalid.", field=field)
    return {
        "latitude": round(float(latitude), 6),
        "longitude": round(float(longitude), 6),
        "address": _optional_string(value.get("address"), f"{field}.address", 300),
    }


def _recommended_fare(product: Product) -> tuple[int, str]:
    """The recommended minimum bidding fare configured for a product."""
    try:
        return recommended_fare_from_capabilities(product.capabilities, product.environment)
    except ProviderError as error:
        raise error.to_api_error() from error


def _providers():
    return current_app.extensions["providers"]


def _require_delivery_surface() -> None:
    """Refuse the parcel-delivery surface when the deployment has taken it out of service."""
    if not current_app.config.get("DELIVERY_SURFACE_ENABLED", True):
        raise ApiError(
            403,
            "delivery_surface_deferred",
            "The parcel-delivery surface is not enabled for this deployment.",
        )


def _get_product(session: Session, public_id: Any, service_type: str, environment: str) -> Product:
    if not isinstance(public_id, str):
        raise ApiError(422, "invalid_field", "product_id is required.", field="product_id")
    product = session.scalar(
        select(Product).where(
            Product.public_id == public_id,
            Product.environment == environment,
            Product.service_type == service_type,
            Product.active.is_(True),
        )
    )
    if product is None:
        raise ApiError(404, "resource_not_found", "The requested product could not be found.", field="product_id")
    return product


def _date(value: Any, field: str) -> date:
    try:
        if not isinstance(value, str):
            raise ValueError()
        return date.fromisoformat(value)
    except ValueError as error:
        raise ApiError(422, "invalid_field", f"{field} must be an ISO date.", field=field) from error


def _zone(value: Any, field: str) -> ZoneInfo:
    try:
        if not isinstance(value, str):
            raise ValueError()
        return ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ApiError(422, "invalid_field", f"{field} must be a valid IANA time zone.", field=field) from error


def _parse_fixed_time(value: Any, timezone_name: Any, product: Product) -> datetime:
    if not isinstance(value, str):
        raise ApiError(422, "invalid_field", "pickup_at must be RFC 3339 with a UTC offset.", field="pickup_at")
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ApiError(422, "invalid_field", "pickup_at must be RFC 3339 with a UTC offset.", field="pickup_at") from error
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ApiError(422, "invalid_field", "pickup_at must include a UTC offset.", field="pickup_at")
    zone = _zone(timezone_name or product.timezone_name, "timezone")
    localized = instant.astimezone(zone)
    if localized.utcoffset() != instant.utcoffset():
        raise ApiError(422, "invalid_field", "pickup_at offset does not match timezone.", field="pickup_at")
    _validate_schedule_window(instant.astimezone(timezone.utc), product)
    return instant.astimezone(timezone.utc)


def _validate_schedule_window(instant: datetime, product: Product) -> None:
    policy = product.capabilities.get("booking_policy", {})
    now = utcnow()
    lead = int(policy.get("min_schedule_lead_minutes", 30))
    horizon = int(policy.get("max_schedule_days", 90))
    if instant < now + timedelta(minutes=lead) or instant > now + timedelta(days=horizon):
        raise ApiError(422, "schedule_out_of_policy", "The requested time is outside the configured synthetic booking window.", field="pickup_at")


def _validate_flexible_date(booked_date: date, timezone_name: str, product: Product) -> None:
    zone = _zone(timezone_name, "timezone")
    local_today = utcnow().astimezone(zone).date()
    horizon = int(product.capabilities.get("booking_policy", {}).get("max_schedule_days", 90))
    if booked_date < local_today or booked_date > local_today + timedelta(days=horizon):
        raise ApiError(422, "schedule_out_of_policy", "The requested date is outside the configured synthetic booking window.", field="booked_local_date")


def _select_local_time(
    requested_date: date,
    local_time_value: Any,
    zone: ZoneInfo,
    utc_offset: Any,
) -> tuple[datetime, int]:
    try:
        local_time = time.fromisoformat(local_time_value)
    except (TypeError, ValueError) as error:
        raise ApiError(422, "invalid_field", "local_time must be an ISO local time.", field="local_time") from error
    if local_time.tzinfo is not None:
        raise ApiError(422, "invalid_field", "local_time must not include an offset; use utc_offset separately.", field="local_time")
    naive = datetime.combine(requested_date, local_time)
    candidates = [
        naive.replace(tzinfo=zone, fold=fold)
        for fold in (0, 1)
        if naive.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) == naive
    ]
    unique_offsets = {candidate.utcoffset() for candidate in candidates}
    if not candidates:
        raise ApiError(422, "nonexistent_local_time", "The local time does not exist in this time zone.", field="local_time")
    if len(unique_offsets) > 1 and utc_offset is None:
        raise ApiError(422, "ambiguous_local_time", "Provide utc_offset to disambiguate this local time.", field="utc_offset")
    selected = candidates[0]
    if utc_offset is not None:
        if not isinstance(utc_offset, str) or not re.fullmatch(r"[+-]\d{2}:\d{2}", utc_offset):
            raise ApiError(422, "invalid_field", "utc_offset must use ±HH:MM.", field="utc_offset")
        sign = 1 if utc_offset[0] == "+" else -1
        hours, minutes = map(int, utc_offset[1:].split(":"))
        offset = timedelta(minutes=sign * (hours * 60 + minutes))
        matches = [candidate for candidate in candidates if candidate.utcoffset() == offset]
        if not matches:
            raise ApiError(422, "invalid_field", "utc_offset does not match the selected time zone.", field="utc_offset")
        selected = matches[0]
    return selected.astimezone(timezone.utc), int(selected.utcoffset().total_seconds())


def _gps_timestamp(value: Any) -> datetime:
    if not isinstance(value, str) or not _RFC3339_INSTANT.fullmatch(value):
        raise ApiError(422, "invalid_location", "observed_at must be RFC 3339 with a UTC offset.", field="observed_at")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ApiError(422, "invalid_location", "observed_at must be RFC 3339 with a UTC offset.", field="observed_at") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ApiError(422, "invalid_location", "observed_at must include a UTC offset.", field="observed_at")
    return parsed.astimezone(timezone.utc)


def _timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _ride_data(ride: Ride, guest_notification_id: str | None = None) -> dict[str, Any]:
    return {
        "id": ride.public_id,
        "service_type": "ride",
        "booking_mode": ride.booking_mode,
        "status": ride.status,
        "etag": str(ride.version),
        "requester": ride.requester,
        "passenger": ride.passenger,
        "pickup": ride.pickup,
        "dropoff": ride.dropoff,
        "stops": ride.stops,
        "driver_note": ride.driver_note,
        "expense_note": ride.expense_note,
        "guest_notification_id": guest_notification_id,
        "pickup_at": _timestamp(ride.pickup_at),
        "booked_local_date": ride.booked_local_date.isoformat() if ride.booked_local_date else None,
        "timezone": ride.timezone_name,
        "fare": {
            "recommended": ride.recommended_fare_minor,
            "offered": ride.offered_fare_minor,
            "agreed": ride.agreed_fare_minor,
            "currency": ride.currency,
            "source": ride.fare_source,
            "source_version": ride.fare_source_version,
        },
        "route": {
            "distance_meters": None,
            "duration_seconds": None,
            "source": ride.routing_source,
        },
        "dispatch": {
            "mode": ride.dispatch_mode,
            "simulated": True,
            "state": ride.dispatch_state,
            "order_id": ride.dispatch_order_id,
            "error_code": ride.dispatch_error_code,
            "started_at": _timestamp(ride.dispatch_started_at),
        },
        "environment": ride.environment,
        "created_at": _timestamp(ride.created_at),
        "updated_at": _timestamp(ride.updated_at),
    }


def _delivery_data(delivery: Delivery) -> dict[str, Any]:
    return {
        "id": delivery.public_id,
        "service_type": "delivery",
        "status": delivery.status,
        "requester": delivery.requester,
        "sender": delivery.sender,
        "recipient": delivery.recipient,
        "pickup": delivery.pickup,
        "dropoff": delivery.dropoff,
        "stops": list(delivery.stops or []),
        "package": delivery.package,
        "fare": {
            "recommended": delivery.recommended_fare_minor,
            "offered": delivery.offered_fare_minor,
            "agreed": delivery.agreed_fare_minor,
            "currency": delivery.currency,
            "source": delivery.fare_source,
            "source_version": delivery.fare_source_version,
        },
        "route": {
            "distance_meters": None,
            "duration_seconds": None,
            "source": delivery.routing_source,
        },
        "dispatch": {
            "mode": delivery.dispatch_mode,
            "simulated": True,
            "state": delivery.dispatch_state,
            "order_id": delivery.dispatch_order_id,
            "error_code": delivery.dispatch_error_code,
            "started_at": _timestamp(delivery.dispatch_started_at),
        },
        "environment": delivery.environment,
        "created_at": _timestamp(delivery.created_at),
        "updated_at": _timestamp(delivery.updated_at),
    }


def _ride_event_data(ride: Ride) -> dict[str, Any]:
    return {
        "id": ride.public_id,
        "service_type": "ride",
        "booking_mode": ride.booking_mode,
        "status": ride.status,
        "pickup_at": _timestamp(ride.pickup_at),
        "booked_local_date": ride.booked_local_date.isoformat() if ride.booked_local_date else None,
        "timezone": ride.timezone_name,
        "environment": ride.environment,
    }


def _delivery_event_data(delivery: Delivery) -> dict[str, Any]:
    return {
        "id": delivery.public_id,
        "service_type": "delivery",
        "status": delivery.status,
        "environment": delivery.environment,
    }


def _response_body(data: dict[str, Any]) -> dict[str, Any]:
    """A single resource is returned at the top level.

    inDrive's guideline shows a resource representation as the body itself,
    with an ``etag`` carrying the version used for conditional updates.
    """
    return data


def _collection(
    resource: str,
    items: list[dict[str, Any]],
    next_cursor: str | None = None,
    previous_cursor: str | None = None,
) -> dict[str, Any]:
    """A collection is returned under its resource name with cursors.

    inDrive's guideline prefers cursor-based pagination over offsets and
    shows the shape as ``{"<resource>": [...], "cursors": {"prev", "next"}}``.
    """
    return {
        resource: items,
        "cursors": {"prev": previous_cursor, "next": next_cursor},
    }


def _idempotency_key(body: dict[str, Any]) -> str | None:
    """Resolve the idempotency key for a mutation.

    inDrive's guideline puts a generated ``idempotency_key`` UUID in the
    request body. The ``Idempotency-Key`` header is accepted as an
    alternative for callers that cannot send a body.
    """
    value = body.get("idempotency_key")
    if value is not None:
        if not isinstance(value, str):
            raise ApiError(
                422,
                "invalid_field",
                "idempotency_key must be a UUID string.",
                field="idempotency_key",
            )
        try:
            uuid.UUID(value)
        except ValueError as error:
            raise ApiError(
                422,
                "invalid_field",
                "idempotency_key must be a UUID.",
                field="idempotency_key",
            ) from error
        return value
    return request.headers.get("Idempotency-Key")


def _encode_event_cursor(
    event: Event,
    resource_type: str | None,
    event_type: str | None,
) -> str:
    payload = json.dumps(
        {
            "application_id": str(event.application_id),
            "environment": event.environment,
            "created_at": _timestamp(event.created_at),
            "id": event.public_id,
            "resource_type": resource_type,
            "event_type": event_type,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    pepper = current_app.config["CREDENTIAL_PEPPER"].encode()
    signature = hmac.new(pepper, payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + signature).decode().rstrip("=")


def _encode_product_cursor(public_id: str, principal: Principal, service_type: str | None) -> str:
    payload = json.dumps(
        {
            "application_id": str(principal.application_id),
            "environment": principal.environment,
            "service_type": service_type,
            "last_id": public_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    signature = hmac.new(current_app.config["CREDENTIAL_PEPPER"].encode(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + signature).decode().rstrip("=")


def _decode_product_cursor(cursor: str, principal: Principal, service_type: str | None) -> str:
    try:
        if len(cursor) > 2048:
            raise ValueError()
        packed = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        payload, signature = packed[:-32], packed[-32:]
        expected = hmac.new(current_app.config["CREDENTIAL_PEPPER"].encode(), payload, hashlib.sha256).digest()
        decoded = json.loads(payload)
        if (
            not hmac.compare_digest(signature, expected)
            or decoded["application_id"] != str(principal.application_id)
            or decoded["environment"] != principal.environment
            or decoded["service_type"] != service_type
            or not isinstance(decoded["last_id"], str)
        ):
            raise ValueError()
        return decoded["last_id"]
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ApiError(400, "invalid_cursor", "The product cursor is invalid for this application or filter.") from error


def _decode_event_cursor(
    cursor: str,
    principal: Principal,
    resource_type: str | None,
    event_type: str | None,
) -> tuple[datetime, str]:
    try:
        if len(cursor) > 2048:
            raise ValueError()
        packed = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        payload, signature = packed[:-32], packed[-32:]
        expected = hmac.new(
            current_app.config["CREDENTIAL_PEPPER"].encode(),
            payload,
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError()
        decoded = json.loads(payload)
        if (
            decoded["application_id"] != str(principal.application_id)
            or decoded["environment"] != principal.environment
            or decoded["resource_type"] != resource_type
            or decoded["event_type"] != event_type
        ):
            raise ValueError()
        timestamp = datetime.fromisoformat(decoded["created_at"].replace("Z", "+00:00"))
        return timestamp, decoded["id"]
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ApiError(400, "invalid_cursor", "The event cursor is invalid for this application.") from error


def _encode_ride_cursor(ride: Ride, principal: Principal) -> str:
    payload = json.dumps(
        {
            "application_id": str(principal.application_id),
            "environment": principal.environment,
            "created_at": _timestamp(ride.created_at),
            "id": ride.public_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    signature = hmac.new(current_app.config["CREDENTIAL_PEPPER"].encode(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + signature).decode().rstrip("=")


def _decode_ride_cursor(cursor: str, principal: Principal) -> tuple[datetime, str]:
    try:
        if len(cursor) > 2048:
            raise ValueError()
        packed = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        payload, signature = packed[:-32], packed[-32:]
        expected = hmac.new(
            current_app.config["CREDENTIAL_PEPPER"].encode(),
            payload,
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError()
        decoded = json.loads(payload)
        if (
            decoded["application_id"] != str(principal.application_id)
            or decoded["environment"] != principal.environment
            or not isinstance(decoded["id"], str)
        ):
            raise ValueError()
        created_at = datetime.fromisoformat(decoded["created_at"].replace("Z", "+00:00"))
        if created_at.tzinfo is None:
            raise ValueError()
        return created_at, decoded["id"]
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ApiError(400, "invalid_cursor", "The ride cursor is invalid for this application.") from error


def _mutation(view=None, *, requires_downstream: bool = True):
    """Guard live mutations.

    A deployment that has no downstream booking system must not appear to
    accept real bookings: the local record would be the only one, and it
    would silently diverge from whatever actually dispatched the ride. Live
    business mutations are therefore only served when a downstream system owns
    the booking.

    Administrative routes - webhook registration, credential management - do
    not create business state and pass ``requires_downstream=False``.
    """

    def decorate(target):
        @wraps(target)
        def wrapped(*args, **kwargs):
            if request.method in {"POST", "PATCH", "DELETE"} and request.blueprint == "api":
                principal = getattr(g, "principal", None) or getattr(
                    g, "device_principal", None
                )
                if principal is not None and principal.environment != "test":
                    if not current_app.config.get("LIVE_MUTATIONS_ENABLED", True):
                        raise ApiError(
                            403,
                            "environment_read_only",
                            "Live mutations are disabled for this deployment.",
                        )
                    if requires_downstream:
                        providers = current_app.extensions.get("providers")
                        if providers is None or not providers.booking_is_external:
                            raise ApiError(
                                403,
                                "environment_read_only",
                                "Live mutations require a connected downstream booking system.",
                            )
            return target(*args, **kwargs)

        return wrapped

    if view is not None:
        return decorate(view)
    return decorate


def _catalogue_availability() -> dict[str, dict[str, str]]:
    """Look up live availability from the downstream catalogue, if connected.

    A failure to reach the catalogue does not fabricate availability: the
    products are reported as unavailable with the failure recorded.
    """
    providers = _providers()
    if providers.name == "sandbox":
        return {}
    try:
        catalogue = providers.catalogue.list_ride_products(current_app.config["ENVIRONMENT"])
    except ProviderError as error:
        current_app.logger.warning("Catalogue lookup failed: %s", error)
        return {}
    return {
        product.external_id: {
            "availability": product.availability,
            "availability_source": product.availability_source,
        }
        for product in catalogue
    }


def _guest_notification_id(session: Session, ride: Ride) -> str | None:
    """The identifier of the guest invitation for a flexible-date ride."""
    if ride.booking_mode != "flexible_date":
        return None
    action = session.scalar(
        select(GuestAction)
        .where(
            GuestAction.ride_id == ride.id,
            GuestAction.revoked_at.is_(None),
        )
        .order_by(GuestAction.created_at.desc())
        .limit(1)
    )
    return action.notification_public_id if action is not None else None


@api.get("/products")
@require_scope("products:read")
def list_products():
    principal = g.principal
    service_type = request.args.get("service_type")
    if service_type not in (None, "ride", "delivery"):
        raise ApiError(422, "invalid_field", "service_type must be ride or delivery.", field="service_type")
    cursor = request.args.get("cursor")
    limit_text = request.args.get("limit", "20")
    try:
        limit = min(max(int(limit_text), 1), 100)
    except ValueError as error:
        raise ApiError(422, "invalid_field", "limit must be an integer.", field="limit") from error
    delivery_enabled = bool(current_app.config.get("DELIVERY_SURFACE_ENABLED", True))
    availability_map = _catalogue_availability()
    with Session(current_app.extensions["database_engine"]) as session:
        query = select(Product).where(
            Product.environment == principal.environment,
            Product.active.is_(True),
        )
        if service_type:
            query = query.where(Product.service_type == service_type)
        elif not delivery_enabled:
            query = query.where(Product.service_type == "ride")
        if cursor:
            last_id = _decode_product_cursor(cursor, principal, service_type)
            query = query.where(Product.public_id > last_id)
        products = session.scalars(query.order_by(Product.public_id).limit(limit + 1)).all()
        has_more = len(products) > limit
        products = products[:limit]
        data = [
            {
                "id": p.public_id,
                "service_type": p.service_type,
                "display_name": p.display_name,
                "capabilities": p.capabilities,
                "service_area": {"timezone": p.timezone_name},
                "currency": p.currency,
                "availability": availability_map.get(
                    p.public_id, {"availability": "unconfigured", "availability_source": "no_dispatch_provider"}
                )["availability"],
                "availability_source": availability_map.get(
                    p.public_id, {"availability": "unconfigured", "availability_source": "no_dispatch_provider"}
                )["availability_source"],
                "environment": p.environment,
            }
            for p in products
        ]
        next_cursor = (
            _encode_product_cursor(products[-1].public_id, principal, service_type)
            if has_more and products
            else None
        )
    return jsonify(_collection("products", data, next_cursor))


@api.get("/events")
@require_scope("events:read")
def list_events():
    principal = g.principal
    limit_text = request.args.get("limit", "20")
    try:
        limit = min(max(int(limit_text), 1), 100)
    except ValueError as error:
        raise ApiError(422, "invalid_field", "limit must be an integer.", field="limit") from error
    resource_type = request.args.get("resource_type")
    if resource_type not in (None, "ride", "delivery"):
        raise ApiError(422, "invalid_field", "resource_type must be ride or delivery.", field="resource_type")
    event_type = request.args.get("event_type")
    with Session(current_app.extensions["database_engine"]) as session:
        query = select(Event).where(
            Event.application_id == principal.application_id,
            Event.environment == principal.environment,
        )
        if resource_type:
            query = query.where(Event.resource_type == resource_type)
        if event_type:
            query = query.where(Event.event_type == event_type)
        cursor = request.args.get("cursor")
        if cursor:
            created_at, public_id = _decode_event_cursor(cursor, principal, resource_type, event_type)
            query = query.where(
                (Event.created_at < created_at)
                | ((Event.created_at == created_at) & (Event.public_id < public_id))
            )
        events = session.scalars(query.order_by(Event.created_at.desc(), Event.public_id.desc()).limit(limit + 1)).all()
        has_more = len(events) > limit
        events = events[:limit]
        data = [
            {
                "id": event.public_id,
                "type": event.event_type,
                "created_at": _timestamp(event.created_at),
                "environment": event.environment,
                "resource_type": event.resource_type,
                "resource_id": event.resource_id,
                "sequence": event.sequence,
                "data": event.data,
            }
            for event in events
        ]
        next_cursor = _encode_event_cursor(events[-1], resource_type, event_type) if has_more and events else None
    return jsonify(_collection("events", data, next_cursor))


@api.get("/events/<string:event_id>")
@require_scope("events:read")
def get_event(event_id: str):
    principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session:
        event = session.scalar(
            select(Event).where(
                Event.public_id == event_id,
                Event.application_id == principal.application_id,
                Event.environment == principal.environment,
            )
        )
        if event is None:
            raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
        from indrive.events import envelope_for_row

        return jsonify(_response_body(envelope_for_row(event)))


@api.post("/ride-estimates")
@require_scope("ride_estimates:write")
@_mutation
def create_ride_estimate():
    body = _json_object()
    if "scenario" in body:
        raise ApiError(422, "invalid_field", "Ride scenarios are test fixtures and are not accepted by the API.", field="scenario")
    product_id = _required_string(body.get("product_id"), "product_id", 64)
    mode_value = body.get("booking_mode")
    try:
        mode = RideMode(mode_value)
    except ValueError as error:
        raise ApiError(422, "invalid_field", "booking_mode is invalid.", field="booking_mode") from error
    pickup, dropoff = _point(body.get("pickup"), "pickup"), _point(body.get("dropoff"), "dropoff")
    stops = body.get("stops", [])
    if not isinstance(stops, list) or len(stops) > 5:
        raise ApiError(422, "invalid_field", "stops must be an array with at most five entries.", field="stops")
    normalized_stops = [_point(stop, f"stops[{index}]") for index, stop in enumerate(stops)]
    if mode == RideMode.ON_DEMAND and any(k in body for k in ("pickup_at", "booked_local_date", "timezone")):
        raise ApiError(422, "invalid_field", "On-demand estimates cannot include schedule fields.", field="booking_mode")
    if mode == RideMode.SCHEDULED and ("booked_local_date" in body or "pickup_at" not in body):
        raise ApiError(422, "invalid_field", "Scheduled estimates require pickup_at, not booked_local_date.", field="pickup_at")
    if mode == RideMode.FLEXIBLE_DATE and ("pickup_at" in body or "booked_local_date" not in body):
        raise ApiError(422, "invalid_field", "Flexible-date estimates require booked_local_date and no pickup_at.", field="booked_local_date")
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            principal = g.principal
            record, is_new = claim_idempotency(
                session,
                principal,
                "POST:/v1/ride-estimates",
                _idempotency_key(body),
                body,
            )
            if not is_new:
                replay = (record.response_status, record.response_body)
            else:
                product = _get_product(session, product_id, "ride", principal.environment)
                if stops and not product.capabilities.get("stops_supported", False):
                    raise ApiError(422, "stops_unavailable", "This configured product does not support stops.", field="stops")
                configured_modes = product.capabilities.get("booking_modes", ["on_demand", "scheduled", "flexible_date"])
                if mode.value not in configured_modes:
                    raise ApiError(422, "booking_mode_unavailable", "This product does not support that booking mode.", field="booking_mode")
                if mode != RideMode.ON_DEMAND and "timezone" not in body:
                    raise ApiError(422, "invalid_field", "Scheduled bookings require an IANA timezone.", field="timezone")
                timezone_name = body.get("timezone", product.timezone_name)
                _zone(timezone_name, "timezone")
                pickup_at = None
                booked_date = None
                if mode == RideMode.SCHEDULED:
                    pickup_at = _parse_fixed_time(body["pickup_at"], timezone_name, product)
                elif mode == RideMode.FLEXIBLE_DATE:
                    booked_date = _date(body["booked_local_date"], "booked_local_date")
                    _validate_flexible_date(booked_date, timezone_name, product)
                try:
                    estimate = _providers().pricing.estimate_ride(
                        PricingRequest(
                            product=service_product_from_row(product),
                            booking_mode=mode.value,
                            pickup=pickup,
                            dropoff=dropoff,
                            stops=normalized_stops,
                            pickup_at=pickup_at,
                            booked_local_date=booked_date.isoformat() if booked_date else None,
                            timezone_name=timezone_name,
                        )
                    )
                except ProviderError as error:
                    raise error.to_api_error() from error
                minimum = estimate.fare.recommended_minor
                fare_source = estimate.fare.source
                quote = RideEstimate(
                    public_id=new_public_id("est"),
                    application_id=principal.application_id,
                    environment=principal.environment,
                    product_id=product.id,
                    booking_mode=mode.value,
                    pickup_at=pickup_at,
                    booked_local_date=booked_date,
                    timezone_name=timezone_name if mode != RideMode.ON_DEMAND else None,
                    pickup=pickup,
                    dropoff=dropoff,
                    stops=normalized_stops,
                    distance_meters=estimate.route.distance_meters,
                    duration_seconds=estimate.route.duration_seconds,
                    recommended_fare_minor=minimum,
                    currency=estimate.fare.currency,
                    fare_source=fare_source,
                    fare_source_version=estimate.fare.source_version,
                    routing_source=estimate.route.source,
                    routing_source_version=estimate.route.source_version,
                    expires_at=utcnow() + timedelta(
                        seconds=int(product.capabilities.get("booking_policy", {}).get("quote_ttl_seconds", 300))
                    ),
                )
                session.add(quote)
                session.flush()
                response = {
                    "id": quote.public_id,
                    "service_type": "ride",
                    "booking_mode": quote.booking_mode,
                    "pickup_at": _timestamp(quote.pickup_at),
                    "booked_local_date": quote.booked_local_date.isoformat() if quote.booked_local_date else None,
                    "timezone": quote.timezone_name,
                    "pickup": quote.pickup,
                    "dropoff": quote.dropoff,
                    "stops": quote.stops,
                    "distance_meters": quote.distance_meters,
                    "duration_seconds": quote.duration_seconds,
                    "route_source": quote.routing_source,
                    "route_source_version": quote.routing_source_version,
                    "availability": estimate.availability,
                    "availability_source": estimate.availability_source,
                    "fare": {
                        "recommended": minimum,
                        "currency": quote.currency,
                        "source": quote.fare_source,
                        "source_version": quote.fare_source_version,
                    },
                    "expires_at": _timestamp(quote.expires_at),
                    "environment": quote.environment,
                }
                response_body = _response_body(response)
                complete_idempotency(record, 201, response_body)
                replay = (201, response_body)
        result = jsonify(replay[1])
        result.status_code = replay[0]
        if not is_new:
            result.headers["Idempotent-Replayed"] = "true"
        return result
    finally:
        session.close()


def _delivery_stops(value: Any) -> list[dict[str, Any]]:
    """The addresses a delivery will be carried to.

    inDrive's business delivery carries up to three addresses with one
    courier, so a delivery is a list of stops rather than a single drop-off.
    """
    if value is None:
        raise ApiError(
            422, "invalid_field", "At least one address is required.", field="stops"
        )
    if not isinstance(value, list) or not value:
        raise ApiError(
            422, "invalid_field", "stops must be a non-empty array.", field="stops"
        )
    if len(value) > 3:
        raise ApiError(
            422,
            "too_many_stops",
            "A courier carries up to three addresses.",
            field="stops",
        )
    return [_point(stop, f"stops[{index}]") for index, stop in enumerate(value)]


@api.post("/delivery-quotes")
@require_scope("delivery_quotes:write")
@_mutation
def create_delivery_quote():
    _require_delivery_surface()
    body = _json_object()
    if "scenario" in body:
        raise ApiError(422, "invalid_field", "Synthetic delivery scenarios are not accepted by the API.", field="scenario")
    product_id = _required_string(body.get("product_id"), "product_id", 64)
    stops = _delivery_stops(body.get("stops"))
    pickup, dropoff = stops[0], stops[-1]
    package = body.get("package")
    if not isinstance(package, dict):
        raise ApiError(422, "invalid_field", "package must be an object.", field="package")
    dimensions = package.get("dimensions_mm")
    if not isinstance(dimensions, dict):
        raise ApiError(422, "invalid_field", "package.dimensions_mm is required.", field="package.dimensions_mm")
    dims = {}
    for dimension in ("length", "width", "height"):
        number = dimensions.get(dimension)
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= 2000:
            raise ApiError(422, "invalid_field", "Package dimensions must be positive millimetres.", field=f"package.dimensions_mm.{dimension}")
        dims[dimension] = number
    weight = package.get("weight_grams")
    if isinstance(weight, bool) or not isinstance(weight, int) or not 1 <= weight <= 100_000:
        raise ApiError(422, "invalid_field", "weight_grams must be a positive integer.", field="package.weight_grams")
    normalized_package = {
        "description": _optional_string(package.get("description"), "package.description", 250),
        "dimensions_mm": dims,
        "weight_grams": weight,
        "category": _optional_string(package.get("category"), "package.category", 80),
    }
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            principal = g.principal
            record, is_new = claim_idempotency(
                session,
                principal,
                "POST:/v1/delivery-quotes",
                _idempotency_key(body),
                body,
            )
            if not is_new:
                replay = (record.response_status, record.response_body)
            else:
                product = _get_product(session, product_id, "delivery", principal.environment)
                constraints = product.capabilities.get("package_constraints", {})
                if any(dims[key] > int(constraints.get(key, 2000)) for key in dims) or weight > int(constraints.get("weight_grams", 100_000)):
                    raise ApiError(422, "package_out_of_policy", "The package exceeds this synthetic product's configured limits.", field="package")
                minimum, fare_source = _recommended_fare(product)
                quote = DeliveryQuote(
                    public_id=new_public_id("dqt"),
                    application_id=principal.application_id,
                    environment=principal.environment,
                    product_id=product.id,
                    pickup=pickup,
                    dropoff=dropoff,
                    stops=stops,
                    package=normalized_package,
                    distance_meters=None,
                    duration_seconds=None,
                    recommended_fare_minor=minimum,
                    currency=product.currency,
                    fare_source=fare_source,
                    routing_source="unconfigured",
                    expires_at=utcnow() + timedelta(
                        seconds=int(product.capabilities.get("booking_policy", {}).get("quote_ttl_seconds", 300))
                    ),
                )
                session.add(quote)
                session.flush()
                response = {
                    "id": quote.public_id,
                    "service_type": "delivery",
                    "pickup": quote.pickup,
                    "dropoff": quote.dropoff,
                    "stops": quote.stops,
                    "package": quote.package,
                    "distance_meters": None,
                    "duration_seconds": None,
                    "route_source": quote.routing_source,
                    "fare": {
                        "recommended": minimum,
                        "currency": quote.currency,
                        "source": quote.fare_source,
                    },
                    "expires_at": _timestamp(quote.expires_at),
                    "environment": quote.environment,
                }
                response_body = _response_body(response)
                complete_idempotency(record, 201, response_body)
                replay = (201, response_body)
        result = jsonify(replay[1])
        result.status_code = replay[0]
        if not is_new:
            result.headers["Idempotent-Replayed"] = "true"
        return result
    finally:
        session.close()


def _validate_contact(value: Any, field: str, *, email: bool = False) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ApiError(422, "invalid_field", f"{field} must be an object.", field=field)
    contact = {"name": _required_string(value.get("name"), f"{field}.name", 120)}
    if email:
        contact["email"] = _optional_string(value.get("email"), f"{field}.email", 254)
        contact["reference"] = _optional_string(value.get("reference"), f"{field}.reference", 120)
    else:
        phone = _required_string(value.get("phone"), f"{field}.phone", 16)
        if not _PHONE.fullmatch(phone):
            raise ApiError(422, "invalid_field", f"{field}.phone must be E.164 formatted.", field=f"{field}.phone")
        contact["locale"] = _optional_string(value.get("locale"), f"{field}.locale", 20)
    return contact


@api.post("/rides")
@require_scope("rides:write")
@_mutation
def create_ride():
    principal = g.principal
    body = _json_object()
    estimate_public_id = _required_string(body.get("estimate_id"), "estimate_id", 64)
    requester = _validate_contact(body.get("requester"), "requester", email=True)
    passenger = _validate_contact(body.get("passenger"), "passenger")
    raw_phone = _required_string(body["passenger"].get("phone"), "passenger.phone", 16)
    metadata = body.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ApiError(422, "invalid_field", "metadata must be an object.", field="metadata")
    offered_fare = body.get("offered_fare")
    if offered_fare is not None and (
        isinstance(offered_fare, bool) or not isinstance(offered_fare, int) or offered_fare <= 0
    ):
        raise ApiError(
            422,
            "invalid_field",
            "offered_fare must be a positive integer in minor currency units.",
            field="offered_fare",
        )
    idempotency_key = _idempotency_key(body)
    if not idempotency_key:
        raise ApiError(
            400,
            "idempotency_key_required",
            "Provide an idempotency_key UUID in the request body.",
        )
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(session, principal, "POST:/v1/rides", idempotency_key, body)
            if not is_new:
                replay = (record.response_status, record.response_body)
            else:
                quote = consume_quote(session, RideEstimate, estimate_public_id, principal)
                if offered_fare is None:
                    # The recommended amount is what the platform pre-fills.
                    offered_fare = quote.recommended_fare_minor
                if offered_fare < quote.recommended_fare_minor:
                    raise ApiError(
                        422,
                        "offered_fare_below_recommended",
                        "The offered fare must not be below the recommended minimum fare.",
                        field="offered_fare",
                    )
                now = utcnow()
                status = initial_ride_status(RideMode(quote.booking_mode))
                flexible_booking_expiry_hours = int(session.get(Product, quote.product_id).capabilities.get("booking_policy", {}).get("flexible_booking_expiry_hours", 24))
                ride = Ride(
                    public_id=new_public_id("ride"),
                    application_id=principal.application_id,
                    environment=principal.environment,
                    estimate_id=quote.id,
                    product_id=quote.product_id,
                    booking_mode=quote.booking_mode,
                    status=status.value,
                    requester=requester,
                    passenger=passenger,
                    passenger_phone_ciphertext=encrypt(raw_phone),
                    pickup=quote.pickup,
                    dropoff=quote.dropoff,
                    stops=quote.stops,
                    driver_note=_optional_string(body.get("driver_note"), "driver_note", 500),
                    expense_note=_optional_string(body.get("expense_note"), "expense_note", 500),
                    metadata_json=metadata,
                    pickup_at=quote.pickup_at,
                    booked_local_date=quote.booked_local_date,
                    timezone_name=quote.timezone_name,
                    booking_expires_at=now + timedelta(hours=flexible_booking_expiry_hours) if quote.booking_mode == "flexible_date" else None,
                    recommended_fare_minor=quote.recommended_fare_minor,
                    offered_fare_minor=offered_fare,
                    currency=quote.currency,
                    fare_source=quote.fare_source,
                    fare_source_version=quote.fare_source_version,
                    routing_source=quote.routing_source,
                    routing_source_version=quote.routing_source_version,
                    dispatch_mode="simulated",
                    dispatch_state="pending",
                )
                session.add(ride)
                session.flush()
                sequence = 1
                notification_id = None
                session.add(RideTransition(ride_id=ride.id, sequence=sequence, from_status=None, to_status=status.value, actor="app", occurred_at=now))
                event_type = {
                    "on_demand": "ride.requested",
                    "scheduled": "ride.scheduled",
                    "flexible_date": "ride.flexible_booking_open",
                }[ride.booking_mode]
                emit_event(session, principal=principal, resource_type="ride", resource_id=ride.public_id, sequence=sequence, event_type=event_type, data=_ride_event_data(ride))
                if ride.booking_mode != "flexible_date":
                    # A flexible-date ride has no pickup time yet. It is
                    # dispatched once the guest has chosen one.
                    schedule_job(
                        session,
                        principal=principal,
                        job_type="simulate_ride_dispatch",
                        payload={
                            "ride_id": ride.public_id,
                            "expected_version": ride.version,
                        },
                        dedupe_key=f"ride:{ride.public_id}:dispatch",
                        run_at=now
                        + timedelta(
                            seconds=_simulation_settings(session)["dispatch_delay_seconds"]
                        ),
                    )
                if ride.booking_mode == "flexible_date":
                    token = secrets.token_urlsafe(36)
                    action = GuestAction(
                        ride_id=ride.id,
                        application_id=principal.application_id,
                        environment=principal.environment,
                        notification_public_id=new_public_id("ntf"),
                        token_hash=guest_token_digest(token),
                        token_ciphertext=encrypt(token),
                        expires_at=ride.booking_expires_at,
                        created_by_generation=ride.schedule_generation,
                        notification_status="pending",
                    )
                    session.add(action)
                    session.flush()
                    notification_id = action.notification_public_id
                    schedule_job(session, principal=principal, job_type="expire_flexible_booking", payload={"ride_id": ride.public_id, "expected_version": ride.version, "expected_generation": ride.schedule_generation}, dedupe_key=f"ride:{ride.public_id}:expire", run_at=ride.booking_expires_at)
                    schedule_job(
                            session,
                            principal=principal,
                            job_type="simulate_guest_notification",
                            payload={
                                "ride_id": ride.public_id,
                                "notification_id": notification_id,
                            },
                            dedupe_key=f"ride:{ride.public_id}:notify:{ride.schedule_generation}",
                        )
                response_data = _ride_data(ride)
                if notification_id is not None:
                    response_data["guest_notification_id"] = notification_id
                    response_data["guest_notification_status"] = (
                        "pending"
                    )
                response_body = _response_body(response_data)
                complete_idempotency(record, 202, response_body)
                replay = (202, response_body)
        response = jsonify(replay[1])
        response.status_code = replay[0]
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


def _simulation_settings(session: Session | None = None) -> dict[str, int]:
    """The simulation's timings: what is persisted, else the configuration."""
    from indrive.dispatch import simulation_settings

    if session is not None:
        return simulation_settings(session, dict(current_app.config))
    with Session(current_app.extensions["database_engine"]) as own:
        return simulation_settings(own, dict(current_app.config))


@api.get("/simulation")
@require_scope("simulation:read")
def get_simulation():
    """Read the simulation's timings."""
    return jsonify(_response_body({"simulation": _simulation_settings()}))


@api.patch("/simulation")
@require_scope("simulation:write")
@_mutation
def update_simulation():
    """Change the simulation's timings.

    The simulation is a product feature, so its pace is an operator's choice
    rather than a deployment constant. The values are bounded so that a
    demonstration cannot be made unwatchable by accident.
    """
    from indrive.dispatch import SETTING_BOUNDS, update_simulation_settings

    body = _json_object()
    values: dict[str, int] = {}
    for key, (low, high) in SETTING_BOUNDS.items():
        if key not in body:
            continue
        value = body[key]
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ApiError(
                422,
                "invalid_field",
                f"{key} must be an integer between {low} and {high}.",
                field=key,
            )
        values[key] = value
    if not values:
        raise ApiError(422, "invalid_field", "No settings were supplied.", field="simulation")
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            updated = update_simulation_settings(session, values)
    finally:
        session.close()
    return jsonify(_response_body({"simulation": updated}))


@api.get("/rides")
@require_scope("rides:read")
def list_rides():
    principal = g.principal
    limit_text = request.args.get("limit", "20")
    try:
        limit = min(max(int(limit_text), 1), 100)
    except ValueError as error:
        raise ApiError(422, "invalid_field", "limit must be an integer.", field="limit") from error
    with Session(current_app.extensions["database_engine"]) as session:
        query = select(Ride).where(
            Ride.application_id == principal.application_id,
            Ride.environment == principal.environment,
        )
        cursor = request.args.get("cursor")
        if cursor:
            created_at, public_id = _decode_ride_cursor(cursor, principal)
            query = query.where(
                (Ride.created_at < created_at)
                | ((Ride.created_at == created_at) & (Ride.public_id < public_id))
            )
        rides = session.scalars(
            query.order_by(Ride.created_at.desc(), Ride.public_id.desc()).limit(limit + 1)
        ).all()
        has_more = len(rides) > limit
        rides = rides[:limit]
        data = [_ride_data(ride) for ride in rides]
        next_cursor = _encode_ride_cursor(rides[-1], principal) if has_more and rides else None
    return jsonify(_collection("rides", data, next_cursor))


@api.get("/rides/<string:ride_id>")
@require_scope("rides:read")
def get_ride(ride_id: str):
    principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session:
        ride = session.scalar(select(Ride).where(
            Ride.public_id == ride_id,
            Ride.application_id == principal.application_id,
            Ride.environment == principal.environment,
        ))
        if ride is None:
            raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
        return jsonify(_response_body(_ride_data(ride, _guest_notification_id(session, ride))))


@api.get("/rides/<string:ride_id>/driver")
@require_scope("rides:read")
def get_ride_driver(ride_id: str):
    principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session:
        ride = session.scalar(
            select(Ride).where(
                Ride.public_id == ride_id,
                Ride.application_id == principal.application_id,
                Ride.environment == principal.environment,
            )
        )
        if ride is None:
            raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
        if RideStatus(ride.status) in {
            RideStatus.COMPLETED,
            RideStatus.CANCELLED,
            RideStatus.EXPIRED,
            RideStatus.NO_DRIVERS_AVAILABLE,
            RideStatus.FAILED,
        }:
            raise ApiError(409, "ride_terminal", "Driver details are unavailable for a terminal ride.")
        assignment = session.scalar(
            select(RideDriverAssignment).where(
                RideDriverAssignment.ride_id == ride.id,
                RideDriverAssignment.application_id == principal.application_id,
                RideDriverAssignment.environment == principal.environment,
            )
        )
        if assignment is None:
            raise ApiError(409, "ride_driver_unassigned", "No driver is assigned to this ride.")
        driver = session.scalar(
            select(Driver).where(
                Driver.id == assignment.driver_id,
                Driver.application_id == principal.application_id,
                Driver.environment == principal.environment,
                Driver.is_test_fixture.is_(False),
            )
        )
        if driver is None:
            raise ApiError(409, "ride_driver_unavailable", "The assigned driver is unavailable.")
        return jsonify(
            _response_body(
                {
                    "display_name": driver.display_name,
                    "vehicle": driver.vehicle_summary,
                    "assigned_at": _timestamp(assignment.assigned_at),
                    "source": driver.source,
                }
            )
        )


@api.get("/rides/<string:ride_id>/location")
@require_scope("rides:read")
def get_ride_location(ride_id: str):
    principal = g.principal
    eligible_statuses = {
        RideStatus.DRIVER_ASSIGNED,
        RideStatus.DRIVER_ARRIVING,
        RideStatus.DRIVER_ARRIVED,
        RideStatus.TRIP_STARTED,
    }
    terminal_statuses = {
        RideStatus.COMPLETED,
        RideStatus.CANCELLED,
        RideStatus.EXPIRED,
        RideStatus.NO_DRIVERS_AVAILABLE,
        RideStatus.FAILED,
    }
    with Session(current_app.extensions["database_engine"]) as session:
        ride = session.scalar(
            select(Ride).where(
                Ride.public_id == ride_id,
                Ride.application_id == principal.application_id,
                Ride.environment == principal.environment,
            )
        )
        if ride is None:
            raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
        status = RideStatus(ride.status)
        if status in terminal_statuses:
            raise ApiError(409, "ride_terminal", "Location is unavailable for a terminal ride.")
        assignment_id = session.scalar(
            select(RideDriverAssignment.id).where(
                RideDriverAssignment.ride_id == ride.id,
                RideDriverAssignment.application_id == principal.application_id,
                RideDriverAssignment.environment == principal.environment,
            )
        )
        if assignment_id is None:
            raise ApiError(409, "ride_driver_unassigned", "No driver is assigned to this ride.")
        if status not in eligible_statuses:
            raise ApiError(
                409,
                "ride_location_unavailable",
                "Device-reported location is not available in the ride's current state.",
            )
        location = session.scalar(
            select(RideLocationUpdate)
            .where(
                RideLocationUpdate.ride_id == ride.id,
                RideLocationUpdate.application_id == principal.application_id,
                RideLocationUpdate.environment == principal.environment,
                RideLocationUpdate.assignment_id == assignment_id,
            )
            .order_by(RideLocationUpdate.observed_at.desc(), RideLocationUpdate.received_at.desc())
            .limit(1)
        )
        if location is None:
            raise ApiError(409, "ride_location_unavailable", "No device-reported location is available.")
        observed_at = location.observed_at
        if observed_at.tzinfo is None:
            observed_at = observed_at.replace(tzinfo=timezone.utc)
        age = (utcnow() - observed_at).total_seconds()
        if (
            age > current_app.config["DRIVER_LOCATION_MAX_AGE_SECONDS"]
            or age < -current_app.config["DRIVER_LOCATION_FUTURE_SKEW_SECONDS"]
        ):
            raise ApiError(409, "ride_location_unavailable", "No current device-reported location is available.")
        return jsonify(
            _response_body(
                {
                    "ride_id": ride.public_id,
                    "location": {
                        "latitude": float(location.latitude),
                        "longitude": float(location.longitude),
                        "accuracy_meters": float(location.accuracy_meters),
                    },
                    "source": location.source,
                    "observed_at": _timestamp(location.observed_at),
                    "received_at": _timestamp(location.received_at),
                }
            )
        )


@api.post("/rides/<string:ride_id>/location")
@require_device_scope("rides:location:write")
@_mutation(requires_downstream=False)
def post_ride_location(ride_id: str):
    device = g.device_principal
    body = _json_object()
    try:
        update_id = uuid.UUID(_required_string(body.get("update_id"), "update_id", 36))
    except ValueError as error:
        raise ApiError(422, "invalid_location", "update_id must be a UUID.", field="update_id") from error
    latitude, longitude, accuracy = (
        body.get("latitude"),
        body.get("longitude"),
        body.get("accuracy_meters"),
    )
    if (
        isinstance(latitude, bool)
        or isinstance(longitude, bool)
        or isinstance(accuracy, bool)
        or not isinstance(latitude, (int, float))
        or not isinstance(longitude, (int, float))
        or not isinstance(accuracy, (int, float))
        or not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not math.isfinite(accuracy)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
        or not 0 < accuracy <= current_app.config["DRIVER_LOCATION_MAX_ACCURACY_METERS"]
    ):
        raise ApiError(422, "invalid_location", "Coordinates or accuracy are outside accepted bounds.")
    latitude = round(float(latitude), 6)
    longitude = round(float(longitude), 6)
    accuracy = round(float(accuracy), 2)
    if accuracy <= 0:
        raise ApiError(422, "invalid_location", "accuracy_meters must be greater than zero.")
    observed_at = _gps_timestamp(body.get("observed_at"))
    now = utcnow()
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            ride = session.scalar(
                select(Ride)
                .where(
                    Ride.id == device.ride_id,
                    Ride.public_id == ride_id,
                    Ride.application_id == device.application_id,
                    Ride.environment == device.environment,
                )
                .with_for_update()
            )
            if ride is None:
                raise ApiError(403, "device_ride_mismatch", "This device is not authorized for the requested ride.")
            credential = session.scalar(
                select(DriverDeviceCredential)
                .where(
                    DriverDeviceCredential.id == device.credential_id,
                    DriverDeviceCredential.assignment_id == device.assignment_id,
                    DriverDeviceCredential.application_id == device.application_id,
                    DriverDeviceCredential.environment == device.environment,
                )
                .with_for_update()
            )
            if (
                credential is None
                or credential.revoked_at is not None
                or _as_utc(credential.expires_at) <= now
            ):
                raise ApiError(401, "invalid_device_credential", "The device credential is invalid or revoked.")
            assignment = session.scalar(
                select(RideDriverAssignment).where(
                    RideDriverAssignment.id == device.assignment_id,
                    RideDriverAssignment.ride_id == ride.id,
                    RideDriverAssignment.application_id == device.application_id,
                    RideDriverAssignment.environment == device.environment,
                )
            )
            if assignment is None:
                raise ApiError(403, "device_ride_mismatch", "This device is not authorized for the requested ride.")
            existing = session.scalar(
                select(RideLocationUpdate).where(
                    RideLocationUpdate.device_credential_id == credential.id,
                    RideLocationUpdate.update_id == update_id,
                )
            )
            if existing is not None:
                matches = (
                    existing.ride_id == ride.id
                    and float(existing.latitude) == float(latitude)
                    and float(existing.longitude) == float(longitude)
                    and float(existing.accuracy_meters) == float(accuracy)
                    and _as_utc(existing.observed_at) == observed_at
                )
                if not matches:
                    raise ApiError(409, "idempotency_conflict", "update_id was already used for a different location.")
                result = _location_update_data(ride.public_id, existing)
                replayed = True
            else:
                age = (now - observed_at).total_seconds()
                if age > current_app.config["DRIVER_LOCATION_MAX_AGE_SECONDS"]:
                    raise ApiError(422, "stale_location_update", "observed_at is too old to accept.")
                if age < -current_app.config["DRIVER_LOCATION_FUTURE_SKEW_SECONDS"]:
                    raise ApiError(422, "invalid_location_timestamp", "observed_at is too far in the future.")
                status = RideStatus(ride.status)
                if status in {
                    RideStatus.COMPLETED,
                    RideStatus.CANCELLED,
                    RideStatus.EXPIRED,
                    RideStatus.NO_DRIVERS_AVAILABLE,
                    RideStatus.FAILED,
                }:
                    raise ApiError(409, "ride_terminal", "Location updates are not accepted for a terminal ride.")
                if status not in {
                    RideStatus.DRIVER_ASSIGNED,
                    RideStatus.DRIVER_ARRIVING,
                    RideStatus.DRIVER_ARRIVED,
                    RideStatus.TRIP_STARTED,
                }:
                    raise ApiError(409, "ride_location_unavailable", "The ride is not eligible for location updates.")
                latest = session.scalar(
                    select(RideLocationUpdate)
                    .where(
                        RideLocationUpdate.ride_id == ride.id,
                        RideLocationUpdate.application_id == device.application_id,
                        RideLocationUpdate.environment == device.environment,
                    )
                    .order_by(RideLocationUpdate.observed_at.desc(), RideLocationUpdate.received_at.desc())
                    .limit(1)
                )
                if latest is not None and observed_at <= _as_utc(latest.observed_at):
                    raise ApiError(409, "out_of_order_location_update", "observed_at must be newer than the last accepted update.")
                update = RideLocationUpdate(
                    update_id=update_id,
                    ride_id=ride.id,
                    assignment_id=assignment.id,
                    device_credential_id=credential.id,
                    application_id=device.application_id,
                    environment=device.environment,
                    latitude=latitude,
                    longitude=longitude,
                    accuracy_meters=accuracy,
                    source="driver_device_reported",
                    observed_at=observed_at,
                    received_at=now,
                )
                session.add(update)
                session.flush()
                result = _location_update_data(ride.public_id, update)
                replayed = False
        response = jsonify(_response_body(result))
        response.status_code = 200 if replayed else 201
        if replayed:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


@api.post("/rides/<string:ride_id>/status")
@require_device_scope("rides:lifecycle:write")
@_mutation(requires_downstream=False)
def post_ride_status(ride_id: str):
    device = g.device_principal
    body = _json_object()
    try:
        update_id = uuid.UUID(_required_string(body.get("update_id"), "update_id", 36))
        target = RideStatus(_required_string(body.get("status"), "status", 32))
    except (ValueError, TypeError) as error:
        raise ApiError(422, "invalid_field", "Provide a valid update_id UUID and ride status.") from error
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            ride = session.scalar(
                select(Ride)
                .where(
                    Ride.id == device.ride_id,
                    Ride.public_id == ride_id,
                    Ride.application_id == device.application_id,
                    Ride.environment == device.environment,
                )
                .with_for_update()
            )
            if ride is None:
                raise ApiError(403, "device_ride_mismatch", "This device is not authorized for the requested ride.")
            credential = session.scalar(
                select(DriverDeviceCredential).where(
                    DriverDeviceCredential.id == device.credential_id,
                    DriverDeviceCredential.assignment_id == device.assignment_id,
                    DriverDeviceCredential.application_id == device.application_id,
                    DriverDeviceCredential.environment == device.environment,
                    DriverDeviceCredential.revoked_at.is_(None),
                ).with_for_update()
            )
            if credential is None or _as_utc(credential.expires_at) <= utcnow():
                raise ApiError(401, "invalid_device_credential", "The device credential is invalid or revoked.")
            assignment = session.scalar(
                select(RideDriverAssignment).where(
                    RideDriverAssignment.id == device.assignment_id,
                    RideDriverAssignment.ride_id == ride.id,
                    RideDriverAssignment.application_id == device.application_id,
                    RideDriverAssignment.environment == device.environment,
                )
            )
            if assignment is None:
                raise ApiError(403, "device_ride_mismatch", "This device is not authorized for the requested ride.")
            duplicate = session.scalar(
                select(RideDriverStatusUpdate).where(
                    RideDriverStatusUpdate.device_credential_id == credential.id,
                    RideDriverStatusUpdate.update_id == update_id,
                )
            )
            if duplicate is not None:
                if duplicate.ride_id != ride.id or duplicate.target_status != target.value:
                    raise ApiError(409, "idempotency_conflict", "update_id was already used for a different status.")
                replayed = True
            else:
                current = RideStatus(ride.status)
                try:
                    validate_ride_transition(
                        RideMode(ride.booking_mode),
                        current,
                        target,
                        RideActor.DRIVER_DEVICE,
                    )
                except InvalidRideTransition as error:
                    raise ApiError(409, "ride_transition_not_allowed", str(error)) from error
                now = utcnow()
                ride.status = target.value
                ride.version += 1
                ride.event_sequence += 1
                ride.status_changed_at = now
                ride.updated_at = now
                if target in {
                    RideStatus.COMPLETED,
                    RideStatus.CANCELLED,
                    RideStatus.EXPIRED,
                    RideStatus.NO_DRIVERS_AVAILABLE,
                    RideStatus.FAILED,
                }:
                    ride.terminal_at = now
                session.add(
                    RideDriverStatusUpdate(
                        update_id=update_id,
                        ride_id=ride.id,
                        assignment_id=device.assignment_id,
                        device_credential_id=credential.id,
                        application_id=device.application_id,
                        environment=device.environment,
                        target_status=target.value,
                        occurred_at=now,
                    )
                )
                session.add(
                    RideTransition(
                        ride_id=ride.id,
                        sequence=ride.event_sequence,
                        from_status=current.value,
                        to_status=target.value,
                        actor=RideActor.DRIVER_DEVICE.value,
                        occurred_at=now,
                    )
                )
                emit_event(
                    session,
                    principal=Principal(device.application_id, "", None, device.environment, frozenset()),
                    resource_type="ride",
                    resource_id=ride.public_id,
                    sequence=ride.event_sequence,
                    event_type=f"ride.{target.value.lower()}",
                    data=_ride_event_data(ride),
                )
                replayed = False
            result = _ride_data(ride)
        response = jsonify(_response_body(result))
        response.status_code = 200 if replayed else 202
        if replayed:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _location_update_data(ride_public_id: str, update: RideLocationUpdate) -> dict[str, Any]:
    return {
        "ride_id": ride_public_id,
        "source": update.source,
        "location": {
            "latitude": float(update.latitude),
            "longitude": float(update.longitude),
            "accuracy_meters": float(update.accuracy_meters),
        },
        "observed_at": _timestamp(update.observed_at),
        "received_at": _timestamp(update.received_at),
    }


def _check_if_match(ride) -> None:
    """Honour a conditional update.

    inDrive's guideline requires ``PATCH`` to carry the resource ``etag``
    back in ``If-Match``, and to answer ``412 Precondition Failed`` when the
    version no longer matches.
    """
    supplied = request.headers.get("If-Match")
    if not supplied:
        return
    candidate = supplied.strip().strip('"')
    if candidate != str(ride.version):
        raise ApiError(
            412,
            "precondition_failed",
            "The resource has changed since it was read.",
        )


def _apply_ride_cancellation(session: Session, principal, ride, body) -> dict[str, Any]:
    """Cancel a ride at the requester's request."""
    try:
        validate_ride_transition(
            RideMode(ride.booking_mode), RideStatus(ride.status), RideStatus.CANCELLED, RideActor.APP
        )
    except InvalidRideTransition as error:
        raise ApiError(409, "ride_not_cancellable", str(error)) from error
    old_status = ride.status
    now = utcnow()
    ride.status, ride.status_changed_at, ride.updated_at = RideStatus.CANCELLED.value, now, now
    ride.terminal_at = now
    ride.version += 1
    ride.event_sequence += 1
    providers = _providers()
    if providers.booking_is_external:
        # The local record reflects the requester's intent; the owning system
        # is told separately and durably.
        ride.dispatch_state = "cancelling"
        schedule_job(
            session,
            principal=principal,
            job_type="cancel_ride_booking",
            payload={"ride_id": ride.public_id, "expected_version": ride.version},
            dedupe_key=f"ride:{ride.public_id}:booking-cancel",
        )
    session.query(GuestAction).filter(
        GuestAction.ride_id == ride.id,
        GuestAction.consumed_at.is_(None),
        GuestAction.revoked_at.is_(None),
    ).update({"revoked_at": now}, synchronize_session=False)
    session.add(
        RideTransition(
            ride_id=ride.id,
            sequence=ride.event_sequence,
            from_status=old_status,
            to_status=ride.status,
            actor="app",
            occurred_at=now,
        )
    )
    data = _ride_data(ride)
    emit_event(
        session,
        principal=principal,
        resource_type="ride",
        resource_id=ride.public_id,
        sequence=ride.event_sequence,
        event_type="ride.cancelled",
        data=_ride_event_data(ride),
    )
    return data


def _apply_ride_reschedule(session: Session, principal, ride, body) -> dict[str, Any]:
    """Move a ride to a different time."""
    mode = RideMode(ride.booking_mode)
    current = RideStatus(ride.status)
    product = session.get(Product, ride.product_id)
    now = utcnow()
    event_type = "ride.rescheduled"
    notification_id = None
    if current == RideStatus.FLEXIBLE_BOOKING_OPEN and mode == RideMode.FLEXIBLE_DATE:
        try:
            validate_ride_transition(mode, current, current, RideActor.APP, reschedule=True)
        except InvalidRideTransition as error:
            raise ApiError(409, "ride_not_reschedulable", str(error)) from error
        booked_date = _date(body.get("booked_local_date"), "booked_local_date")
        timezone_name = _required_string(body.get("timezone"), "timezone", 80)
        zone = _zone(timezone_name, "timezone")
        _validate_flexible_date(booked_date, timezone_name, product)
        old_actions = session.scalars(
            select(GuestAction).where(
                GuestAction.ride_id == ride.id,
                GuestAction.consumed_at.is_(None),
                GuestAction.revoked_at.is_(None),
            ).with_for_update()
        ).all()
        for action in old_actions:
            action.revoked_at = now
        expiry_hours = int(
            product.capabilities.get("booking_policy", {}).get("flexible_booking_expiry_hours", 24)
        )
        ride.booked_local_date = booked_date
        ride.timezone_name = zone.key
        ride.pickup_at = None
        ride.booking_expires_at = now + timedelta(hours=expiry_hours)
        token = secrets.token_urlsafe(36)
        new_action = GuestAction(
            ride_id=ride.id,
            application_id=principal.application_id,
            environment=principal.environment,
            notification_public_id=new_public_id("ntf"),
            token_hash=guest_token_digest(token),
            token_ciphertext=encrypt(token),
            expires_at=ride.booking_expires_at,
            created_by_generation=ride.schedule_generation + 1,
            notification_status="pending",
        )
        session.add(new_action)
        session.flush()
        notification_id = new_action.notification_public_id
        event_type = "ride.flexible_booking_rescheduled"
        if _providers().notifications_are_external:
            schedule_job(
                session,
                principal=principal,
                job_type="simulate_guest_notification",
                payload={
                    "ride_id": ride.public_id,
                    "notification_id": notification_id,
                },
                dedupe_key=f"ride:{ride.public_id}:notify:{ride.schedule_generation + 1}",
            )
    elif current == RideStatus.SCHEDULED and mode == RideMode.SCHEDULED:
        try:
            validate_ride_transition(mode, current, current, RideActor.APP, reschedule=True)
        except InvalidRideTransition as error:
            raise ApiError(409, "ride_not_reschedulable", str(error)) from error
        timezone_name = _required_string(body.get("timezone"), "timezone", 80)
        ride.pickup_at = _parse_fixed_time(body.get("pickup_at"), timezone_name, product)
        ride.timezone_name = timezone_name
    elif mode == RideMode.FLEXIBLE_DATE and current in {
        RideStatus.FLEXIBLE_TIME_SELECTED,
        RideStatus.SCHEDULED,
        RideStatus.DISPATCH_WINDOW_OPEN,
    }:
        try:
            validate_ride_transition(mode, current, RideStatus.SCHEDULED, RideActor.APP, reschedule=True)
        except InvalidRideTransition as error:
            raise ApiError(409, "ride_not_reschedulable", str(error)) from error
        timezone_name = _required_string(body.get("timezone"), "timezone", 80)
        pickup_at = _parse_fixed_time(body.get("pickup_at"), timezone_name, product)
        ride.pickup_at = pickup_at
        ride.timezone_name = timezone_name
        ride.booked_local_date = pickup_at.astimezone(_zone(timezone_name, "timezone")).date()
        ride.booking_expires_at = None
        ride.status = RideStatus.SCHEDULED.value
        old_actions = session.scalars(
            select(GuestAction).where(
                GuestAction.ride_id == ride.id,
                GuestAction.consumed_at.is_(None),
                GuestAction.revoked_at.is_(None),
            ).with_for_update()
        ).all()
        for action in old_actions:
            action.revoked_at = now
    else:
        raise ApiError(
            409,
            "ride_not_reschedulable",
            "Rescheduling is allowed only before dispatch search starts.",
        )

    ride.schedule_generation += 1
    ride.version += 1
    ride.event_sequence += 1
    ride.updated_at = now
    ride.status_changed_at = now if ride.status != current.value else ride.status_changed_at
    providers = _providers()
    if providers.booking_is_external and ride.pickup_at is not None:
        # The owning system has to be told about the new time.
        schedule_job(
            session,
            principal=principal,
            job_type="reschedule_ride_booking",
            payload={
                "ride_id": ride.public_id,
                "expected_version": ride.version,
                "pickup_at": _timestamp(ride.pickup_at),
            },
            dedupe_key=f"ride:{ride.public_id}:booking-reschedule:{ride.schedule_generation}",
        )
    session.add(
        RideTransition(
            ride_id=ride.id,
            sequence=ride.event_sequence,
            from_status=current.value,
            to_status=ride.status,
            actor=RideActor.APP.value,
            occurred_at=now,
        )
    )
    data = _ride_event_data(ride)
    emit_event(
        session,
        principal=principal,
        resource_type="ride",
        resource_id=ride.public_id,
        sequence=ride.event_sequence,
        event_type=event_type,
        data=data,
    )
    if ride.status == RideStatus.FLEXIBLE_BOOKING_OPEN.value:
        schedule_job(
            session,
            principal=principal,
            job_type="expire_flexible_booking",
            payload={
                "ride_id": ride.public_id,
                "expected_version": ride.version,
                "expected_generation": ride.schedule_generation,
            },
            dedupe_key=f"ride:{ride.public_id}:expire:{ride.schedule_generation}",
            run_at=ride.booking_expires_at,
        )
    if notification_id is not None:
        data["guest_notification_id"] = notification_id
        data["guest_notification_status"] = (
            "pending"
        )
    return _ride_data(ride)


def _apply_ride_offer_acceptance(session: Session, principal, ride, body) -> dict[str, Any]:
    """Accept one driver's counter-offer."""
    offer_public_id = _required_string(body.get("accepted_offer_id"), "accepted_offer_id", 64)
    offer = session.scalar(
        select(RideOffer).where(
            RideOffer.ride_id == ride.id,
            (RideOffer.public_id == offer_public_id) | (RideOffer.external_offer_id == offer_public_id),
        )
    )
    if offer is None:
        raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
    if offer.status != "pending":
        raise ApiError(409, "ride_offer_not_available", "That offer is no longer available.")
    current = RideStatus(ride.status)
    if current not in {RideStatus.OFFERED, RideStatus.COUNTERED}:
        raise ApiError(
            409,
            "ride_offer_not_acceptable",
            "An offer can only be accepted while the fare is still being negotiated.",
        )
    if offer.currency != ride.currency:
        raise ApiError(
            409,
            "ride_offer_currency_mismatch",
            "The driver's offer currency does not match the ride currency.",
        )
    if offer.offered_fare_minor < ride.recommended_fare_minor:
        raise ApiError(
            409,
            "ride_offer_below_recommended",
            "The driver's offer is below the recommended minimum fare.",
        )
    now = utcnow()
    offer.status = "accepted"
    offer.updated_at = now
    for other in session.scalars(
        select(RideOffer).where(
            RideOffer.ride_id == ride.id,
            RideOffer.id != offer.id,
            RideOffer.status == "pending",
        )
    ).all():
        other.status = "declined"
        other.updated_at = now
    ride.agreed_fare_minor = offer.offered_fare_minor
    ride.version += 1
    ride.event_sequence += 1
    ride.updated_at = now
    session.add(
        RideTransition(
            ride_id=ride.id,
            sequence=ride.event_sequence,
            from_status=current.value,
            to_status=RideStatus.DRIVER_ASSIGNED.value,
            actor=RideActor.APP.value,
            occurred_at=now,
        )
    )
    _assign_driver_from_offer(session, ride, offer, now)
    ride.status = RideStatus.DRIVER_ASSIGNED.value
    ride.status_changed_at = now
    emit_event(
        session,
        principal=principal,
        resource_type="ride",
        resource_id=ride.public_id,
        sequence=ride.event_sequence,
        event_type="ride.driver_assigned",
        data=_ride_event_data(ride),
    )
    return _ride_data(ride)


def _assign_driver_from_offer(session: Session, ride, offer, now) -> None:
    """Bind the driver who made the accepted offer."""
    existing = session.scalar(
        select(RideDriverAssignment.id).where(RideDriverAssignment.ride_id == ride.id)
    )
    if existing is not None:
        return
    driver = Driver(
        application_id=ride.application_id,
        environment=ride.environment,
        display_name=offer.driver_label[:80],
        vehicle_summary=offer.vehicle_summary or {},
        source="simulation",
    )
    session.add(driver)
    session.flush()
    session.add(
        RideDriverAssignment(
            ride_id=ride.id,
            driver_id=driver.id,
            application_id=ride.application_id,
            environment=ride.environment,
            assigned_at=now,
        )
    )


def _apply_ride_offer_change(session: Session, principal, ride, body) -> dict[str, Any]:
    """Make a new fare offer instead of accepting a counter-offer."""
    offered = body.get("offered_fare")
    if isinstance(offered, bool) or not isinstance(offered, int) or offered <= 0:
        raise ApiError(
            422,
            "invalid_field",
            "offered_fare must be a positive integer in minor currency units.",
            field="offered_fare",
        )
    if offered < ride.recommended_fare_minor:
        raise ApiError(
            422,
            "offered_fare_below_recommended",
            "The offered fare must not be below the recommended minimum fare.",
            field="offered_fare",
        )
    current = RideStatus(ride.status)
    if current not in {RideStatus.OFFERED, RideStatus.COUNTERED}:
        raise ApiError(
            409,
            "ride_offer_not_changeable",
            "The fare cannot be changed once it has been agreed.",
        )
    if current == RideStatus.COUNTERED:
        try:
            validate_ride_transition(
                RideMode(ride.booking_mode),
                current,
                RideStatus.OFFERED,
                RideActor.APP,
            )
        except InvalidRideTransition as error:
            raise ApiError(409, "ride_offer_not_changeable", str(error)) from error
    now = utcnow()
    ride.offered_fare_minor = offered
    ride.version += 1
    ride.event_sequence += 1
    ride.updated_at = now
    if current == RideStatus.COUNTERED:
        ride.status = RideStatus.OFFERED.value
        ride.status_changed_at = now
        session.add(
            RideTransition(
                ride_id=ride.id,
                sequence=ride.event_sequence,
                from_status=current.value,
                to_status=ride.status,
                actor=RideActor.APP.value,
                occurred_at=now,
            )
        )
    for offer in session.scalars(
        select(RideOffer).where(
            RideOffer.ride_id == ride.id,
            RideOffer.status == "pending",
        )
    ).all():
        offer.status = "expired"
        offer.updated_at = now
    emit_event(
        session,
        principal=principal,
        resource_type="ride",
        resource_id=ride.public_id,
        sequence=ride.event_sequence,
        event_type="ride.offer_changed",
        data=_ride_event_data(ride),
    )
    return _ride_data(ride)


@api.patch("/rides/<string:ride_id>")
@require_scope("rides:write")
@_mutation
def update_ride(ride_id: str):
    """Update a ride.

    One resource, one method. The operation is selected by the body rather
    than by a verb in the path, which is inDrive's convention.
    """
    principal = g.principal
    body = _json_object()
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(
                session,
                principal,
                f"PATCH:/v1/rides/{ride_id}",
                _idempotency_key(body),
                body,
            )
            if not is_new:
                result = (record.response_status, record.response_body)
            else:
                ride = session.scalar(
                    select(Ride)
                    .where(
                        Ride.public_id == ride_id,
                        Ride.application_id == principal.application_id,
                        Ride.environment == principal.environment,
                    )
                    .with_for_update()
                )
                if ride is None:
                    raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
                _check_if_match(ride)
                if body.get("status") == "cancelled":
                    data = _apply_ride_cancellation(session, principal, ride, body)
                elif "accepted_offer_id" in body:
                    data = _apply_ride_offer_acceptance(session, principal, ride, body)
                elif "offered_fare" in body:
                    data = _apply_ride_offer_change(session, principal, ride, body)
                else:
                    data = _apply_ride_reschedule(session, principal, ride, body)
                body_out = _response_body(data)
                complete_idempotency(record, 200, body_out)
                result = (200, body_out)
        response = jsonify(result[1])
        response.status_code = result[0]
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


@api.get("/rides/<string:ride_id>/offers")
@require_scope("rides:read")
def list_ride_offers(ride_id: str):
    """List the drivers' responses to the rider's fare offer."""
    principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session:
        ride = session.scalar(
            select(Ride).where(
                Ride.public_id == ride_id,
                Ride.application_id == principal.application_id,
                Ride.environment == principal.environment,
            )
        )
        if ride is None:
            raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
        offers = session.scalars(
            select(RideOffer)
            .where(
                RideOffer.ride_id == ride.id,
                RideOffer.application_id == principal.application_id,
                RideOffer.environment == principal.environment,
            )
            .order_by(RideOffer.offered_fare_minor.asc(), RideOffer.created_at.asc())
        ).all()
        data = [
            {
                "id": offer.public_id,
                "external_offer_id": offer.external_offer_id,
                "driver_label": offer.driver_label,
                "driver_rating": float(offer.driver_rating) if offer.driver_rating is not None else None,
                "vehicle": offer.vehicle_summary,
                "offered_fare": offer.offered_fare_minor,
                "currency": offer.currency,
                "arrival_estimate_seconds": offer.arrival_estimate_seconds,
                "distance_meters": offer.distance_meters,
                "status": offer.status,
                "created_at": _timestamp(offer.created_at),
            }
            for offer in offers
        ]
    return jsonify(_collection("offers", data))


@api.post("/deliveries")
@require_scope("deliveries:write")
@_mutation
def create_delivery():
    _require_delivery_surface()
    principal = g.principal
    body = _json_object()
    quote_public_id = _required_string(body.get("quote_id"), "quote_id", 64)
    requester = _validate_contact(body.get("requester"), "requester", email=True)
    sender = _validate_contact(body.get("sender"), "sender")
    recipient = _validate_contact(body.get("recipient"), "recipient")
    sender_phone = _required_string(body["sender"].get("phone"), "sender.phone", 16)
    recipient_phone = _required_string(body["recipient"].get("phone"), "recipient.phone", 16)
    offered_fare = body.get("offered_fare")
    if offered_fare is not None and (
        isinstance(offered_fare, bool) or not isinstance(offered_fare, int) or offered_fare <= 0
    ):
        raise ApiError(
            422,
            "invalid_field",
            "offered_fare must be a positive integer in minor currency units.",
            field="offered_fare",
        )
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(session, principal, "POST:/v1/deliveries", _idempotency_key(body), body)
            if not is_new:
                result = (record.response_status, record.response_body)
            else:
                quote = consume_quote(session, DeliveryQuote, quote_public_id, principal)
                if offered_fare is None:
                    offered_fare = quote.recommended_fare_minor
                if offered_fare < quote.recommended_fare_minor:
                    raise ApiError(
                        422,
                        "offered_fare_below_recommended",
                        "The offered fare must not be below the recommended minimum fare.",
                        field="offered_fare",
                    )
                delivery = Delivery(
                    public_id=new_public_id("del"),
                    application_id=principal.application_id,
                    environment=principal.environment,
                    quote_id=quote.id,
                    product_id=quote.product_id,
                    status=DeliveryStatus.REQUESTED.value,
                    requester=requester,
                    sender=sender,
                    sender_phone_ciphertext=encrypt(sender_phone),
                    recipient=recipient,
                    recipient_phone_ciphertext=encrypt(recipient_phone),
                    pickup=quote.pickup,
                    dropoff=quote.dropoff,
                    stops=list(quote.stops or []),
                    package=quote.package,
                    pickup_note=_optional_string(body.get("pickup_note"), "pickup_note", 500),
                    dropoff_note=_optional_string(body.get("dropoff_note"), "dropoff_note", 500),
                    recommended_fare_minor=quote.recommended_fare_minor,
                    offered_fare_minor=offered_fare,
                    currency=quote.currency,
                    fare_source=quote.fare_source,
                    routing_source=quote.routing_source,
                )
                session.add(delivery)
                session.flush()
                now = utcnow()
                session.add(DeliveryTransition(delivery_id=delivery.id, sequence=1, from_status=None, to_status=delivery.status, actor="app", occurred_at=now))
                data = _delivery_data(delivery)
                emit_event(session, principal=principal, resource_type="delivery", resource_id=delivery.public_id, sequence=1, event_type="delivery.requested", data=_delivery_event_data(delivery))
                schedule_job(
                    session,
                    principal=principal,
                    job_type="simulate_delivery_dispatch",
                    payload={
                        "delivery_id": delivery.public_id,
                        "expected_version": delivery.version,
                    },
                    dedupe_key=f"delivery:{delivery.public_id}:dispatch",
                    run_at=utcnow()
                    + timedelta(
                        seconds=int(
                            current_app.config.get("SIMULATION_DISPATCH_DELAY_SECONDS", 6)
                        )
                    ),
                )
                body_out = _response_body(data)
                complete_idempotency(record, 202, body_out)
                result = (202, body_out)
        response = jsonify(result[1])
        response.status_code = result[0]
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


@api.get("/deliveries/<string:delivery_id>")
@require_scope("deliveries:read")
def get_delivery(delivery_id: str):
    _require_delivery_surface()
    principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session:
        delivery = session.scalar(select(Delivery).where(
            Delivery.public_id == delivery_id,
            Delivery.application_id == principal.application_id,
            Delivery.environment == principal.environment,
        ))
        if delivery is None:
            raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
        return jsonify(_response_body(_delivery_data(delivery)))


def _schedule_delivery_progress(session, delivery) -> None:
    """Start the delivery's journey once a courier has been chosen."""
    from indrive.delivery_dispatch import schedule_next_step

    delay = int(current_app.config.get("SIMULATION_PROGRESS_DELAY_SECONDS", 8))
    schedule_next_step(
        session,
        delivery,
        delay_seconds=delay,
        generation=delivery.event_sequence,
    )


def _accept_courier_offer(session, principal, delivery, body) -> dict[str, Any]:
    """The sender accepts a courier's response."""
    from indrive.delivery_dispatch import accept_courier

    offer_public_id = _required_string(
        body.get("accepted_offer_id"), "accepted_offer_id", 64
    )
    offer = session.scalar(
        select(DeliveryOffer).where(
            DeliveryOffer.delivery_id == delivery.id,
            (DeliveryOffer.public_id == offer_public_id)
            | (DeliveryOffer.external_offer_id == offer_public_id),
        )
    )
    if offer is None:
        raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
    if offer.status != "pending":
        raise ApiError(
            409, "delivery_offer_not_available", "That courier response is no longer available."
        )
    if offer.currency != delivery.currency:
        raise ApiError(
            409,
            "delivery_offer_currency_mismatch",
            "The courier response currency does not match the delivery currency.",
        )
    if offer.offered_fare_minor < delivery.recommended_fare_minor:
        raise ApiError(
            409,
            "delivery_offer_below_recommended",
            "The courier response is below the recommended minimum fare.",
        )
    if DeliveryStatus(delivery.status) not in {
        DeliveryStatus.OFFERED,
        DeliveryStatus.COUNTERED,
    }:
        raise ApiError(
            409,
            "delivery_offer_not_acceptable",
            "A courier can only be chosen while the price is still being negotiated.",
        )
    accept_courier(session, delivery, offer)
    _schedule_delivery_progress(session, delivery)
    return _delivery_data(delivery)


def _reoffer_delivery(session, principal, delivery, body) -> dict[str, Any]:
    """The sender makes a new offer instead of accepting a counter-offer."""
    from indrive.delivery_dispatch import _transition  # local import: same package

    offered = body.get("offered_fare")
    if isinstance(offered, bool) or not isinstance(offered, int) or offered <= 0:
        raise ApiError(
            422,
            "invalid_field",
            "offered_fare must be a positive integer in minor currency units.",
            field="offered_fare",
        )
    if offered < delivery.recommended_fare_minor:
        raise ApiError(
            422,
            "offered_fare_below_recommended",
            "The offered fare must not be below the recommended minimum fare.",
            field="offered_fare",
        )
    if DeliveryStatus(delivery.status) not in {
        DeliveryStatus.OFFERED,
        DeliveryStatus.COUNTERED,
    }:
        raise ApiError(
            409,
            "delivery_offer_not_changeable",
            "The price cannot be changed once a courier has been chosen.",
        )
    now = utcnow()
    for offer in session.scalars(
        select(DeliveryOffer).where(
            DeliveryOffer.delivery_id == delivery.id,
            DeliveryOffer.status == "pending",
        )
    ).all():
        offer.status = "expired"
        offer.updated_at = now
    delivery.offered_fare_minor = offered
    if DeliveryStatus(delivery.status) is DeliveryStatus.COUNTERED:
        _transition(
            session, delivery, DeliveryStatus.OFFERED, DeliveryActor.APP
        )
    else:
        delivery.version += 1
        delivery.event_sequence += 1
        delivery.updated_at = now
        emit_event(
            session,
            principal=principal,
            resource_type="delivery",
            resource_id=delivery.public_id,
            sequence=delivery.event_sequence,
            event_type="delivery.offer_changed",
            data=_delivery_event_data(delivery),
        )
    return _delivery_data(delivery)


@api.patch("/deliveries/<string:delivery_id>")
@require_scope("deliveries:write")
@_mutation
def update_delivery(delivery_id: str):
    """Update a delivery. The operation is selected by the body, not the path."""
    _require_delivery_surface()
    principal = g.principal
    body = _json_object() if request.data else {}
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(session, principal, f"PATCH:/v1/deliveries/{delivery_id}", _idempotency_key(body), body)
            if not is_new:
                result = (record.response_status, record.response_body)
            else:
                delivery = session.scalar(select(Delivery).where(
                    Delivery.public_id == delivery_id,
                    Delivery.application_id == principal.application_id,
                    Delivery.environment == principal.environment,
                ).with_for_update())
                if delivery is None:
                    raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
                if body.get("status") == "cancelled":
                    try:
                        validate_delivery_transition(
                            DeliveryStatus(delivery.status),
                            DeliveryStatus.CANCELLED,
                            DeliveryActor.APP,
                        )
                    except InvalidDeliveryTransition as error:
                        raise ApiError(409, "delivery_not_cancellable", str(error)) from error
                    old_status = delivery.status
                    now = utcnow()
                    delivery.status, delivery.status_changed_at, delivery.updated_at = (
                        DeliveryStatus.CANCELLED.value,
                        now,
                        now,
                    )
                    delivery.version += 1
                    delivery.event_sequence += 1
                    delivery.dispatch_state = "cancelled"
                    session.add(
                        DeliveryTransition(
                            delivery_id=delivery.id,
                            sequence=delivery.event_sequence,
                            from_status=old_status,
                            to_status=delivery.status,
                            actor="app",
                            occurred_at=now,
                        )
                    )
                    emit_event(
                        session,
                        principal=principal,
                        resource_type="delivery",
                        resource_id=delivery.public_id,
                        sequence=delivery.event_sequence,
                        event_type="delivery.cancelled",
                        data=_delivery_event_data(delivery),
                    )
                    data = _delivery_data(delivery)
                elif body.get("accepted_offer_id"):
                    data = _accept_courier_offer(session, principal, delivery, body)
                elif body.get("offered_fare") is not None:
                    data = _reoffer_delivery(session, principal, delivery, body)
                else:
                    raise ApiError(
                        422,
                        "unsupported_delivery_change",
                        "A delivery can be cancelled, a courier can be accepted, "
                        "or a new offer can be made.",
                        field="status",
                    )
                body_out = _response_body(data)
                complete_idempotency(record, 200, body_out)
                result = (200, body_out)
        response = jsonify(result[1])
        response.status_code = result[0]
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


@api.get("/deliveries/<string:delivery_id>/courier")
@require_scope("deliveries:read")
def get_delivery_courier(delivery_id: str):
    """Read a limited summary of the courier carrying a delivery."""
    _require_delivery_surface()
    principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session:
        delivery = session.scalar(
            select(Delivery).where(
                Delivery.public_id == delivery_id,
                Delivery.application_id == principal.application_id,
                Delivery.environment == principal.environment,
            )
        )
        if delivery is None:
            raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
        assignment = session.scalar(
            select(DeliveryCourierAssignment).where(
                DeliveryCourierAssignment.delivery_id == delivery.id,
                DeliveryCourierAssignment.application_id == principal.application_id,
                DeliveryCourierAssignment.environment == principal.environment,
            )
        )
        if assignment is None:
            raise ApiError(
                409, "delivery_courier_unassigned", "No courier is assigned to this delivery."
            )
        courier = session.scalar(
            select(DeliveryCourier).where(
                DeliveryCourier.id == assignment.courier_id,
                DeliveryCourier.application_id == principal.application_id,
                DeliveryCourier.environment == principal.environment,
            )
        )
        if courier is None:
            raise ApiError(409, "delivery_courier_unavailable", "The courier is unavailable.")
        return jsonify(
            _response_body(
                {
                    "display_name": courier.display_name,
                    "rating": float(courier.rating) if courier.rating is not None else None,
                    "vehicle": courier.vehicle_summary,
                    "assigned_at": _timestamp(assignment.assigned_at),
                    "source": courier.source,
                }
            )
        )


@api.get("/deliveries/<string:delivery_id>/offers")
@require_scope("deliveries:read")
def list_delivery_offers(delivery_id: str):
    """List the couriers' responses to the sender's offer."""
    _require_delivery_surface()
    principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session:
        delivery = session.scalar(
            select(Delivery).where(
                Delivery.public_id == delivery_id,
                Delivery.application_id == principal.application_id,
                Delivery.environment == principal.environment,
            )
        )
        if delivery is None:
            raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
        offers = session.scalars(
            select(DeliveryOffer)
            .where(
                DeliveryOffer.delivery_id == delivery.id,
                DeliveryOffer.application_id == principal.application_id,
                DeliveryOffer.environment == principal.environment,
            )
            .order_by(DeliveryOffer.offered_fare_minor.asc(), DeliveryOffer.created_at.asc())
        ).all()
        data = [
            {
                "id": offer.public_id,
                "external_offer_id": offer.external_offer_id,
                "courier_label": offer.courier_label,
                "courier_rating": float(offer.courier_rating)
                if offer.courier_rating is not None
                else None,
                "vehicle": offer.vehicle_summary,
                "offered_fare": offer.offered_fare_minor,
                "currency": offer.currency,
                "arrival_estimate_seconds": offer.arrival_estimate_seconds,
                "status": offer.status,
                "created_at": _timestamp(offer.created_at),
            }
            for offer in offers
        ]
    return jsonify(_collection("offers", data))


@api.post("/guest-bookings/select-time")
@_mutation
def select_guest_time():
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("GuestAction "):
        raise ApiError(401, "invalid_guest_action", "The guest action is invalid or expired.")
    token = authorization[len("GuestAction "):]
    if len(token) < 32:
        raise ApiError(401, "invalid_guest_action", "The guest action is invalid or expired.")
    body = _json_object()
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            action = session.scalar(select(GuestAction).where(GuestAction.token_hash == guest_token_digest(token)).with_for_update())
            if action is None:
                raise ApiError(401, "invalid_guest_action", "The guest action is invalid or expired.")
            principal = Principal(action.application_id, "", None, action.environment, frozenset())
            enforce_rate_limit(principal)
            record, is_new = claim_idempotency(session, principal, "POST:/v1/guest-bookings/select-time", _idempotency_key(body), body)
            if not is_new:
                result = (record.response_status, record.response_body)
            else:
                expires_at = action.expires_at
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if action.consumed_at is not None or action.revoked_at is not None or expires_at <= utcnow():
                    raise ApiError(401, "invalid_guest_action", "The guest action is invalid or expired.")
                ride = session.scalar(select(Ride).where(Ride.id == action.ride_id).with_for_update())
                if ride is None or ride.status != RideStatus.FLEXIBLE_BOOKING_OPEN.value:
                    raise ApiError(409, "booking_not_selectable", "This flexible booking is no longer selectable.")
                if action.created_by_generation != ride.schedule_generation:
                    raise ApiError(401, "invalid_guest_action", "The guest action is invalid or expired.")
                selected_date = _date(body.get("local_date"), "local_date")
                if selected_date != ride.booked_local_date:
                    raise ApiError(422, "date_mismatch", "Select a time on the booked local date.", field="local_date")
                zone = _zone(body.get("timezone"), "timezone")
                if zone.key != ride.timezone_name:
                    raise ApiError(422, "timezone_mismatch", "Use the booking's configured time zone.", field="timezone")
                instant, offset_seconds = _select_local_time(selected_date, body.get("local_time"), zone, body.get("utc_offset"))
                _validate_schedule_window(instant, session.get(Product, ride.product_id))
                old_status = ride.status
                now = utcnow()
                ride.status = RideStatus.FLEXIBLE_TIME_SELECTED.value
                ride.pickup_at = instant
                ride.selected_local_time = time.fromisoformat(body["local_time"])
                ride.selected_utc_offset_seconds = offset_seconds
                ride.status_changed_at = now
                ride.updated_at = now
                ride.version += 1
                ride.event_sequence += 1
                action.consumed_at = now
                session.add(RideTransition(ride_id=ride.id, sequence=ride.event_sequence, from_status=old_status, to_status=ride.status, actor="guest_capability", occurred_at=now))
                data = _ride_data(ride)
                emit_event(session, principal=principal, resource_type="ride", resource_id=ride.public_id, sequence=ride.event_sequence, event_type="ride.flexible_time_selected", data=_ride_event_data(ride))
                schedule_job(
                    session,
                    principal=principal,
                    job_type="schedule_flexible_ride",
                    payload={
                        "ride_id": ride.public_id,
                        "expected_version": ride.version,
                        "expected_generation": ride.schedule_generation,
                    },
                    dedupe_key=f"ride:{ride.public_id}:schedule:{ride.version}",
                )
                body_out = _response_body(data)
                complete_idempotency(record, 200, body_out)
                result = (200, body_out)
        response = jsonify(result[1])
        response.status_code = result[0]
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


@api.post("/test/guest-notifications/<string:notification_id>/retrieve")
@require_scope("rides:read")
def retrieve_guest_notification(notification_id: str):
    principal = g.principal
    if principal.environment != "test":
        raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(
                session,
                principal,
                f"POST:/v1/test/guest-notifications/{notification_id}/retrieve",
                _idempotency_key(_json_object()),
                _json_object(),
            )
            if not is_new:
                if record.response_secret_ciphertext is None:
                    raise ApiError(409, "notification_already_retrieved", "The test notification cannot be retrieved again.")
                response_body = json.loads(decrypt(record.response_secret_ciphertext))
                response = jsonify(response_body)
                response.status_code = record.response_status
                response.headers["Idempotent-Replayed"] = "true"
                return response
            action = session.scalar(select(GuestAction).where(
                GuestAction.notification_public_id == notification_id,
                GuestAction.application_id == principal.application_id,
                GuestAction.environment == principal.environment,
            ).with_for_update())
            if action is None or action.retrieved_at is not None:
                raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
            expires_at = action.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= utcnow():
                raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
            token = decrypt(action.token_ciphertext)
            action.token_ciphertext = encrypt("")
            action.retrieved_at = utcnow()
            response_body = {"notification_id": notification_id, "guest_action_token": token}
            safe_body = {"notification_id": notification_id}
            complete_idempotency(
                record,
                200,
                safe_body,
                encrypted_secret_response=encrypt(json.dumps(response_body, separators=(",", ":"))),
            )
        return jsonify(response_body)
    finally:
        session.close()

# --- Webhook endpoints -----------------------------------------------------

_WEBHOOK_EVENT_TYPES = frozenset(
    {
        "ride.requested",
        "ride.scheduled",
        "ride.flexible_booking_open",
        "ride.flexible_time_selected",
        "ride.flexible_booking_rescheduled",
        "ride.rescheduled",
        "ride.searching",
        "ride.driver_assigned",
        "ride.driver_arriving",
        "ride.driver_arrived",
        "ride.trip_started",
        "ride.completed",
        "ride.cancelled",
        "ride.expired",
        "ride.no_drivers_available",
        "ride.failed",
        "ride.booking_submitted",
        "ride.booking_reconciled",
        "delivery.requested",
        "delivery.cancelled",
    }
)


def _validate_event_types(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ApiError(422, "invalid_field", "event_types must be a non-empty array.", field="event_types")
    if len(value) > 32:
        raise ApiError(422, "invalid_field", "event_types must contain at most 32 entries.", field="event_types")
    normalized: list[str] = []
    for entry in value:
        if not isinstance(entry, str) or not entry:
            raise ApiError(422, "invalid_field", "event_types entries must be strings.", field="event_types")
        if entry == "*":
            normalized.append(entry)
            continue
        if entry.endswith(".*"):
            prefix = entry[:-1]
            if not any(known.startswith(prefix) for known in _WEBHOOK_EVENT_TYPES):
                raise ApiError(422, "invalid_field", "event_types contains an unknown event group.", field="event_types")
            normalized.append(entry)
            continue
        if entry not in _WEBHOOK_EVENT_TYPES:
            raise ApiError(422, "invalid_field", "event_types contains an unknown event type.", field="event_types")
        normalized.append(entry)
    return sorted(set(normalized))


def _webhook_data(endpoint: WebhookEndpoint) -> dict[str, Any]:
    return {
        "id": endpoint.public_id,
        "url": endpoint.url,
        "description": endpoint.description,
        "event_types": list(endpoint.event_types or []),
        "enabled": endpoint.enabled,
        "environment": endpoint.environment,
        "created_at": _timestamp(endpoint.created_at),
        "updated_at": _timestamp(endpoint.updated_at),
    }


def _webhook_delivery_data(delivery: WebhookDelivery, endpoint_public_id: str) -> dict[str, Any]:
    return {
        "id": delivery.public_id,
        "webhook_id": endpoint_public_id,
        "event_id": delivery.event_id.hex,
        "resource_id": delivery.resource_id,
        "sequence": delivery.sequence,
        "status": delivery.status,
        "attempt_count": delivery.attempt_count,
        "next_attempt_at": _timestamp(delivery.next_attempt_at),
        "deadline_at": _timestamp(delivery.deadline_at),
        "succeeded_at": _timestamp(delivery.succeeded_at),
        "dead_lettered_at": _timestamp(delivery.dead_lettered_at),
        "last_http_status": delivery.last_http_status,
        "last_error_code": delivery.last_error_code,
        "created_at": _timestamp(delivery.created_at),
    }


def _get_webhook_endpoint(session: Session, principal: Principal, webhook_id: str) -> WebhookEndpoint:
    endpoint = session.scalar(
        select(WebhookEndpoint).where(
            WebhookEndpoint.public_id == webhook_id,
            WebhookEndpoint.application_id == principal.application_id,
            WebhookEndpoint.environment == principal.environment,
        )
    )
    if endpoint is None:
        raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
    return endpoint


@api.post("/webhooks")
@require_scope("webhooks:write")
@_mutation(requires_downstream=False)
def create_webhook():
    principal = g.principal
    body = _json_object()
    url = _required_string(body.get("url"), "url", 512)
    description = _optional_string(body.get("description"), "description", 160)
    event_types = _validate_event_types(body.get("event_types"))
    if not current_app.config.get("WEBHOOK_ENABLED", True):
        raise ApiError(503, "webhooks_unavailable", "Webhook delivery is not enabled for this deployment.")
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(
                session,
                principal,
                "POST:/v1/webhooks",
                _idempotency_key(body),
                body,
            )
            if not is_new:
                if record.response_secret_ciphertext is None:
                    raise ApiError(409, "request_in_progress", "A request with this key is still in progress.")
                replay = (record.response_status, json.loads(decrypt(record.response_secret_ciphertext)))
            else:
                endpoint, secret = create_endpoint(
                    session,
                    application_id=principal.application_id,
                    environment=principal.environment,
                    url=url,
                    description=description,
                    event_types=event_types,
                )
                payload = _webhook_data(endpoint)
                payload["signing_secret"] = secret
                response_body = _response_body(payload)
                complete_idempotency(
                    record,
                    201,
                    _response_body(_webhook_data(endpoint)),
                    encrypted_secret_response=encrypt(json.dumps(response_body, separators=(",", ":"))),
                )
                replay = (201, response_body)
        response = jsonify(replay[1])
        response.status_code = replay[0]
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


@api.get("/webhooks")
@require_scope("webhooks:read")
def list_webhooks():
    principal = g.principal
    limit_text = request.args.get("limit", "20")
    try:
        limit = min(max(int(limit_text), 1), 100)
    except ValueError as error:
        raise ApiError(422, "invalid_field", "limit must be an integer.", field="limit") from error
    with Session(current_app.extensions["database_engine"]) as session:
        endpoints = session.scalars(
            select(WebhookEndpoint)
            .where(
                WebhookEndpoint.application_id == principal.application_id,
                WebhookEndpoint.environment == principal.environment,
            )
            .order_by(WebhookEndpoint.created_at.desc(), WebhookEndpoint.public_id.desc())
            .limit(limit + 1)
        ).all()
        endpoints = endpoints[:limit]
        data = [_webhook_data(endpoint) for endpoint in endpoints]
    return jsonify(_collection("webhooks", data))


@api.get("/webhooks/<string:webhook_id>")
@require_scope("webhooks:read")
def get_webhook(webhook_id: str):
    principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session:
        endpoint = _get_webhook_endpoint(session, principal, webhook_id)
        version = current_secret_version(session, endpoint.id)
        payload = _webhook_data(endpoint)
        payload["signing_secret_version"] = version.version if version is not None else None
        payload["signing_secret_expires_at"] = _timestamp(version.accept_until) if version is not None else None
    return jsonify(_response_body(payload))


@api.patch("/webhooks/<string:webhook_id>")
@require_scope("webhooks:write")
@_mutation(requires_downstream=False)
def update_webhook(webhook_id: str):
    principal = g.principal
    body = _json_object()
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(
                session,
                principal,
                f"PATCH:/v1/webhooks/{webhook_id}",
                _idempotency_key(body),
                body,
            )
            if not is_new:
                replay = (record.response_status, record.response_body)
            else:
                endpoint = _get_webhook_endpoint(session, principal, webhook_id)
                if "url" in body:
                    endpoint.url = _required_string(body.get("url"), "url", 512)
                if "description" in body:
                    endpoint.description = _optional_string(body.get("description"), "description", 160)
                if "event_types" in body:
                    endpoint.event_types = _validate_event_types(body.get("event_types"))
                if "enabled" in body:
                    enabled = body.get("enabled")
                    if not isinstance(enabled, bool):
                        raise ApiError(422, "invalid_field", "enabled must be a boolean.", field="enabled")
                    endpoint.enabled = enabled
                    endpoint.disabled_at = None if enabled else utcnow()
                endpoint.updated_at = utcnow()
                session.flush()
                body_out = _response_body(_webhook_data(endpoint))
                complete_idempotency(record, 200, body_out)
                replay = (200, body_out)
        response = jsonify(replay[1])
        response.status_code = replay[0]
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


@api.delete("/webhooks/<string:webhook_id>")
@require_scope("webhooks:write")
@_mutation(requires_downstream=False)
def delete_webhook(webhook_id: str):
    principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session, session.begin():
        endpoint = _get_webhook_endpoint(session, principal, webhook_id)
        endpoint.enabled = False
        endpoint.disabled_at = utcnow()
        endpoint.updated_at = utcnow()
    return "", 204


@api.post("/webhooks/<string:webhook_id>/rotate-secret")
@require_scope("webhooks:write")
@_mutation(requires_downstream=False)
def rotate_webhook_secret(webhook_id: str):
    principal = g.principal
    body = _json_object() if request.data else {}
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(
                session,
                principal,
                f"POST:/v1/webhooks/{webhook_id}/rotate-secret",
                _idempotency_key(body),
                body,
            )
            if not is_new:
                if record.response_secret_ciphertext is None:
                    raise ApiError(409, "request_in_progress", "A request with this key is still in progress.")
                replay = (record.response_status, json.loads(decrypt(record.response_secret_ciphertext)))
            else:
                endpoint = _get_webhook_endpoint(session, principal, webhook_id)
                version, secret = rotate_secret(session, endpoint=endpoint)
                payload = {
                    "id": endpoint.public_id,
                    "signing_secret": secret,
                    "signing_secret_version": version.version,
                    "previous_secret_accepted_until": _timestamp(version.accept_until),
                }
                response_body = _response_body(payload)
                complete_idempotency(
                    record,
                    200,
                    _response_body({"id": endpoint.public_id, "signing_secret_version": version.version}),
                    encrypted_secret_response=encrypt(json.dumps(response_body, separators=(",", ":"))),
                )
                replay = (200, response_body)
        response = jsonify(replay[1])
        response.status_code = replay[0]
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()


@api.get("/webhooks/<string:webhook_id>/deliveries")
@require_scope("webhooks:read")
def list_webhook_deliveries(webhook_id: str):
    principal = g.principal
    limit_text = request.args.get("limit", "20")
    try:
        limit = min(max(int(limit_text), 1), 100)
    except ValueError as error:
        raise ApiError(422, "invalid_field", "limit must be an integer.", field="limit") from error
    status_filter = request.args.get("status")
    with Session(current_app.extensions["database_engine"]) as session:
        endpoint = _get_webhook_endpoint(session, principal, webhook_id)
        query = select(WebhookDelivery).where(
            WebhookDelivery.endpoint_id == endpoint.id,
            WebhookDelivery.application_id == principal.application_id,
            WebhookDelivery.environment == principal.environment,
        )
        if status_filter:
            query = query.where(WebhookDelivery.status == status_filter)
        deliveries = session.scalars(
            query.order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.public_id.desc()).limit(limit + 1)
        ).all()
        deliveries = deliveries[:limit]
        data = [_webhook_delivery_data(delivery, endpoint.public_id) for delivery in deliveries]
    return jsonify(_collection("deliveries", data))


@api.post("/webhooks/<string:webhook_id>/deliveries/<string:delivery_id>/replay")
@require_scope("webhooks:write")
@_mutation(requires_downstream=False)
def replay_webhook_delivery(webhook_id: str, delivery_id: str):
    principal = g.principal
    body = _json_object() if request.data else {}
    session = Session(current_app.extensions["database_engine"])
    try:
        with session.begin():
            record, is_new = claim_idempotency(
                session,
                principal,
                f"POST:/v1/webhooks/{webhook_id}/deliveries/{delivery_id}/replay",
                _idempotency_key(body),
                body,
            )
            if not is_new:
                replay = (record.response_status, record.response_body)
            else:
                endpoint = _get_webhook_endpoint(session, principal, webhook_id)
                delivery = session.scalar(
                    select(WebhookDelivery).where(
                        WebhookDelivery.public_id == delivery_id,
                        WebhookDelivery.endpoint_id == endpoint.id,
                        WebhookDelivery.application_id == principal.application_id,
                        WebhookDelivery.environment == principal.environment,
                    )
                )
                if delivery is None:
                    raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
                queue_replay(session, delivery)
                body_out = _response_body(_webhook_delivery_data(delivery, endpoint.public_id))
                complete_idempotency(record, 202, body_out)
                replay = (202, body_out)
        response = jsonify(replay[1])
        response.status_code = replay[0]
        if not is_new:
            response.headers["Idempotent-Replayed"] = "true"
        return response
    finally:
        session.close()
