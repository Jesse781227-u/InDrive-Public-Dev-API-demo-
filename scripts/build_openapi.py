"""Emit the OpenAPI document for the public API.

This is the authoring source for openapi.json. The JSON is checked in; this
script exists so the document can be regenerated consistently. The test suite
verifies that the document and the application agree.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The document lives inside the package so that it ships with the code and
# can be served by the application from wherever it is installed.
OUT = ROOT / "src" / "indrive" / "openapi.json"

API = "/api/indrive/v1"


def op(operation_id, summary, tags, responses, **kwargs):
    document = {
        "operationId": operation_id,
        "summary": summary,
        "tags": tags,
        "responses": responses,
    }
    document.update(kwargs)
    return document


def json_body(schema, required=True):
    return {
        "required": required,
        "content": {"application/json": {"schema": schema}},
    }


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


def array_of(name):
    return {"type": "array", "items": ref(name)}


def collection(name):
    return {
        "type": "object",
        "required": ["cursors"],
        "properties": {
            name: array_of(name),
            "cursors": ref("Cursors"),
        },
    }


def error():
    """The error responses every operation can return."""
    return {
        "401": {"$ref": "#/components/responses/Unauthenticated"},
        "403": {"$ref": "#/components/responses/Forbidden"},
        "404": {"$ref": "#/components/responses/NotFound"},
        "409": {"$ref": "#/components/responses/Conflict"},
        "412": {"$ref": "#/components/responses/PreconditionFailed"},
        "422": {"$ref": "#/components/responses/Unprocessable"},
        "429": {"$ref": "#/components/responses/TooManyRequests"},
        "503": {"$ref": "#/components/responses/Unavailable"},
    }


def ok(schema, description="Success"):
    return {
        "200": {
            "description": description,
            "content": {"application/json": {"schema": schema}},
        }
    }


def created(schema, description="Created"):
    return {
        "201": {
            "description": description,
            "content": {"application/json": {"schema": schema}},
        }
    }


def accepted(schema, description="Accepted"):
    return {
        "202": {
            "description": description,
            "content": {"application/json": {"schema": schema}},
        }
    }


def no_content(description="Deleted"):
    return {"204": {"description": description}}


IDEMPOTENCY_BODY = {
    "name": "idempotency_key",
    "in": "body",
    "required": True,
    "description": (
        "A client-generated UUID. A retry with the same key returns the original "
        "response; the same key with a different body is a conflict."
    ),
    "schema": {"type": "string", "format": "uuid"},
}

RIDE_ID = {
    "name": "ride_id",
    "in": "path",
    "required": True,
    "description": "The ride's opaque identifier.",
    "schema": {"type": "string"},
}

EVENT_ID = {
    "name": "event_id",
    "in": "path",
    "required": True,
    "description": "The event's opaque identifier.",
    "schema": {"type": "string"},
}

WEBHOOK_ID = {
    "name": "webhook_id",
    "in": "path",
    "required": True,
    "description": "The webhook endpoint's opaque identifier.",
    "schema": {"type": "string"},
}

CURSOR = {
    "name": "cursor",
    "in": "query",
    "required": False,
    "description": "The page identifier of the last element of the previous page.",
    "schema": {"type": "string"},
}

LIMIT = {
    "name": "limit",
    "in": "query",
    "required": False,
    "description": "How many items to return. The server caps this.",
    "schema": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
}


SCHEMAS = {
    "ApiKey": {
        "type": "object",
        "required": ["id", "name", "environment", "status", "scopes", "created_at"],
        "properties": {
            "id": {"type": "string"}, "name": {"type": "string"},
            "environment": {"type": "string", "enum": ["test", "live"]},
            "status": {"type": "string", "enum": ["active", "revoked"]},
            "scopes": {"type": "array", "items": {"type": "string"}},
            "created_at": {"type": "string", "format": "date-time"},
            "expires_at": {"type": ["string", "null"], "format": "date-time"},
        },
    },
    "NewApiKey": {
        "type": "object",
        "required": ["id", "name", "environment", "api_key", "scopes", "key_warning"],
        "properties": {
            "id": {"type": "string"}, "name": {"type": "string"},
            "environment": {"type": "string"}, "api_key": {"type": "string", "writeOnly": True},
            "scopes": {"type": "array", "items": {"type": "string"}},
            "key_warning": {"type": "string"},
        },
    },
    "Meta": {
        "type": "object",
        "description": (
            "The error envelope. `reason` is the stable machine-readable code; "
            "`debug_id` ties the failure to the server logs."
        ),
        "required": ["code", "reason", "message", "title", "debug_id"],
        "properties": {
            "code": {"type": "integer", "description": "The HTTP status, repeated for convenience."},
            "reason": {"type": "string", "description": "The stable error code. Branch on this."},
            "message": {"type": "string", "description": "A message for a person."},
            "title": {"type": "string", "description": "A short title for the failure."},
            "debug_id": {"type": "string", "description": "The request identifier, for support."},
            "details": {
                "type": "array",
                "description": "Per-field detail, when the failure is about fields.",
                "items": {
                    "type": "object",
                    "properties": {
                        "message": {"type": "string"},
                        "fields": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        },
    },
    "Error": {
        "type": "object",
        "required": ["meta"],
        "properties": {"meta": ref("Meta")},
    },
    "Cursors": {
        "type": "object",
        "description": "Cursor pagination links. `next` is null on the last page.",
        "required": ["prev", "next"],
        "properties": {
            "prev": {"type": ["string", "null"]},
            "next": {"type": ["string", "null"]},
        },
    },
    "Point": {
        "type": "object",
        "description": "A place on the map.",
        "required": ["latitude", "longitude"],
        "properties": {
            "latitude": {"type": "number", "minimum": -90, "maximum": 90},
            "longitude": {"type": "number", "minimum": -180, "maximum": 180},
            "address": {"type": ["string", "null"], "maxLength": 300},
        },
    },
    "Requester": {
        "type": "object",
        "description": "The business contact arranging the ride.",
        "required": ["name"],
        "properties": {
            "name": {"type": "string", "maxLength": 120},
            "email": {"type": ["string", "null"], "maxLength": 254},
            "reference": {"type": ["string", "null"], "maxLength": 120},
        },
    },
    "Passenger": {
        "type": "object",
        "description": "The person riding. The phone number is never returned.",
        "required": ["name", "phone"],
        "properties": {
            "name": {"type": "string", "maxLength": 120},
            "phone": {"type": "string", "description": "E.164. Stored encrypted; never returned."},
            "locale": {"type": ["string", "null"], "maxLength": 20},
        },
    },
    "Fare": {
        "type": "object",
        "description": (
            "The fare. `recommended` is the platform's recommended minimum; "
            "`offered` is what the requester proposed; `agreed` is what was "
            "settled, and is null until it is."
        ),
        "required": ["recommended", "offered", "currency", "source"],
        "properties": {
            "recommended": {"type": "integer", "description": "The recommended minimum, in minor units."},
            "offered": {"type": "integer", "description": "What the requester proposed, in minor units."},
            "agreed": {"type": ["integer", "null"], "description": "What was agreed, in minor units."},
            "currency": {"type": "string", "minLength": 3, "maxLength": 3},
            "source": {"type": "string"},
            "source_version": {"type": ["string", "null"]},
        },
    },
    "Route": {
        "type": "object",
        "description": "The route. Distance and duration are null while no routing source is connected.",
        "required": ["distance_meters", "duration_seconds", "source"],
        "properties": {
            "distance_meters": {"type": ["integer", "null"]},
            "duration_seconds": {"type": ["integer", "null"]},
            "source": {"type": "string"},
        },
    },
    "Dispatch": {
        "type": "object",
        "description": (
            "What is known about the dispatch. The dispatch is simulated, and "
            "the response says so."
        ),
        "required": ["mode", "simulated", "state"],
        "properties": {
            "mode": {"type": "string", "enum": ["simulated"]},
            "simulated": {"type": "boolean", "enum": [True]},
            "state": {
                "type": "string",
                "enum": [
                    "pending",
                    "responded",
                    "assigned",
                    "unconfirmed",
                    "failed",
                    "cancelled",
                ],
            },
            "order_id": {"type": ["string", "null"]},
            "error_code": {"type": ["string", "null"]},
            "started_at": {"type": ["string", "null"], "format": "date-time"},
        },
    },
    "Ride": {
        "type": "object",
        "required": [
            "id",
            "service_type",
            "booking_mode",
            "status",
            "etag",
            "requester",
            "passenger",
            "pickup",
            "dropoff",
            "fare",
            "route",
            "dispatch",
            "environment",
            "created_at",
            "updated_at",
        ],
        "properties": {
            "id": {"type": "string"},
            "service_type": {"type": "string", "enum": ["ride"]},
            "booking_mode": {
                "type": "string",
                "enum": ["on_demand", "scheduled", "flexible_date"],
            },
            "status": {
                "type": "string",
                "description": "Where the ride is. See the lifecycle document.",
                "enum": [
                    "REQUESTED",
                    "FLEXIBLE_BOOKING_OPEN",
                    "FLEXIBLE_TIME_SELECTED",
                    "SCHEDULED",
                    "DISPATCH_WINDOW_OPEN",
                    "OFFERED",
                    "COUNTERED",
                    "SEARCHING",
                    "DRIVER_ASSIGNED",
                    "DRIVER_ARRIVING",
                    "DRIVER_ARRIVED",
                    "TRIP_STARTED",
                    "COMPLETED",
                    "CANCELLED",
                    "EXPIRED",
                    "NO_DRIVERS_AVAILABLE",
                    "FAILED",
                ],
            },
            "etag": {
                "type": "string",
                "description": "The resource version. Return it in If-Match on a PATCH.",
            },
            "requester": ref("Requester"),
            "passenger": ref("Passenger"),
            "pickup": ref("Point"),
            "dropoff": ref("Point"),
            "stops": {"type": "array", "items": ref("Point")},
            "driver_note": {"type": ["string", "null"], "maxLength": 500},
            "expense_note": {"type": ["string", "null"], "maxLength": 500},
            "guest_notification_id": {
                "type": ["string", "null"],
                "description": "The guest invitation, for a flexible-date ride.",
            },
            "pickup_at": {"type": ["string", "null"], "format": "date-time"},
            "booked_local_date": {"type": ["string", "null"], "format": "date"},
            "timezone": {"type": ["string", "null"]},
            "fare": ref("Fare"),
            "route": ref("Route"),
            "dispatch": ref("Dispatch"),
            "environment": {"type": "string", "enum": ["test", "live"]},
            "created_at": {"type": "string", "format": "date-time"},
            "updated_at": {"type": "string", "format": "date-time"},
        },
    },
    "RideEstimate": {
        "type": "object",
        "description": (
            "A priced route. The estimate binds the booking mode and the time, "
            "so a ride created from it cannot change the intent."
        ),
        "required": ["id", "service_type", "booking_mode", "fare", "expires_at", "environment"],
        "properties": {
            "id": {"type": "string"},
            "service_type": {"type": "string", "enum": ["ride"]},
            "booking_mode": {
                "type": "string",
                "enum": ["on_demand", "scheduled", "flexible_date"],
            },
            "pickup_at": {"type": ["string", "null"], "format": "date-time"},
            "booked_local_date": {"type": ["string", "null"], "format": "date"},
            "timezone": {"type": ["string", "null"]},
            "pickup": ref("Point"),
            "dropoff": ref("Point"),
            "stops": {"type": "array", "items": ref("Point")},
            "distance_meters": {"type": ["integer", "null"]},
            "duration_seconds": {"type": ["integer", "null"]},
            "route_source": {"type": "string"},
            "route_source_version": {"type": ["string", "null"]},
            "availability": {"type": "string"},
            "availability_source": {"type": "string"},
            "fare": {
                "type": "object",
                "required": ["recommended", "currency", "source"],
                "properties": {
                    "recommended": {"type": "integer"},
                    "currency": {"type": "string"},
                    "source": {"type": "string"},
                    "source_version": {"type": ["string", "null"]},
                },
            },
            "expires_at": {"type": "string", "format": "date-time"},
            "environment": {"type": "string", "enum": ["test", "live"]},
        },
    },
    "Product": {
        "type": "object",
        "description": "A ride type that can be booked.",
        "required": ["id", "service_type", "display_name", "capabilities", "currency", "environment"],
        "properties": {
            "id": {"type": "string"},
            "service_type": {"type": "string", "enum": ["ride", "delivery"]},
            "display_name": {"type": "string"},
            "capabilities": {"type": "object", "additionalProperties": True},
            "service_area": {
                "type": "object",
                "properties": {"timezone": {"type": "string"}},
            },
            "currency": {"type": "string"},
            "availability": {"type": "string"},
            "availability_source": {"type": "string"},
            "environment": {"type": "string", "enum": ["test", "live"]},
        },
    },
    "RideOffer": {
        "type": "object",
        "description": (
            "A driver's response to the requester's offer. A response at the "
            "same price is an acceptance; a different price is a counter-offer."
        ),
        "required": ["id", "driver_label", "offered_fare", "currency", "status"],
        "properties": {
            "id": {"type": "string"},
            "external_offer_id": {"type": "string"},
            "driver_label": {"type": "string"},
            "driver_rating": {"type": ["number", "null"]},
            "vehicle": {"type": "object", "additionalProperties": True},
            "offered_fare": {"type": "integer", "description": "In minor units."},
            "currency": {"type": "string"},
            "arrival_estimate_seconds": {"type": ["integer", "null"]},
            "distance_meters": {"type": ["integer", "null"]},
            "status": {
                "type": "string",
                "enum": ["pending", "accepted", "declined", "expired"],
            },
            "created_at": {"type": "string", "format": "date-time"},
        },
    },
    "Event": {
        "type": "object",
        "description": "An immutable record of something that happened.",
        "required": ["id", "type", "created_at", "api_version", "environment", "resource_type", "resource_id", "sequence", "data"],
        "properties": {
            "id": {"type": "string"},
            "type": {"type": "string", "description": "Namespaced, for example ride.offered."},
            "created_at": {"type": "string", "format": "date-time"},
            "api_version": {"type": "string"},
            "environment": {"type": "string", "enum": ["test", "live"]},
            "resource_type": {"type": "string", "enum": ["ride", "delivery"]},
            "resource_id": {"type": "string"},
            "sequence": {"type": "integer", "description": "The per-resource sequence."},
            "data": {"type": "object", "additionalProperties": True},
        },
    },
    "WebhookEndpoint": {
        "type": "object",
        "required": ["id", "url", "event_types", "enabled", "environment"],
        "properties": {
            "id": {"type": "string"},
            "url": {"type": "string", "format": "uri", "description": "An HTTPS destination."},
            "description": {"type": ["string", "null"]},
            "event_types": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Exact types, groups such as ride.*, or *.",
            },
            "enabled": {"type": "boolean"},
            "environment": {"type": "string", "enum": ["test", "live"]},
            "created_at": {"type": "string", "format": "date-time"},
            "updated_at": {"type": "string", "format": "date-time"},
            "signing_secret": {
                "type": "string",
                "description": "Shown once, when the endpoint is created.",
            },
            "signing_secret_version": {"type": "integer"},
            "signing_secret_expires_at": {"type": ["string", "null"], "format": "date-time"},
        },
    },
    "WebhookDelivery": {
        "type": "object",
        "required": ["id", "status", "attempt_count"],
        "properties": {
            "id": {"type": "string"},
            "webhook_id": {"type": "string"},
            "event_id": {"type": "string"},
            "resource_id": {"type": "string"},
            "sequence": {"type": "integer"},
            "status": {
                "type": "string",
                "enum": ["pending", "in_progress", "succeeded", "dead_lettered", "cancelled"],
            },
            "attempt_count": {"type": "integer"},
            "next_attempt_at": {"type": "string", "format": "date-time"},
            "deadline_at": {"type": "string", "format": "date-time"},
            "succeeded_at": {"type": ["string", "null"], "format": "date-time"},
            "dead_lettered_at": {"type": ["string", "null"], "format": "date-time"},
            "last_http_status": {"type": ["integer", "null"]},
            "last_error_code": {"type": ["string", "null"]},
            "created_at": {"type": "string", "format": "date-time"},
        },
    },
    "DeliveryCourier": {
        "type": "object",
        "description": "A limited summary of the assigned courier. No identifiers are exposed.",
        "required": ["display_name"],
        "properties": {
            "display_name": {"type": "string"},
            "rating": {"type": ["number", "null"]},
            "vehicle": {"type": "object", "additionalProperties": True},
            "assigned_at": {"type": "string", "format": "date-time"},
            "source": {"type": "string"},
        },
    },
    "DeliveryOffer": {
        "type": "object",
        "description": (
            "A courier's response to the sender's offer. A response at the same "
            "price is an acceptance; a different price is a counter-offer."
        ),
        "required": ["id", "courier_label", "offered_fare", "currency", "status"],
        "properties": {
            "id": {"type": "string"},
            "external_offer_id": {"type": "string"},
            "courier_label": {"type": "string"},
            "courier_rating": {"type": ["number", "null"]},
            "vehicle": {"type": "object", "additionalProperties": True},
            "offered_fare": {"type": "integer", "description": "In minor units."},
            "currency": {"type": "string"},
            "arrival_estimate_seconds": {"type": ["integer", "null"]},
            "status": {
                "type": "string",
                "enum": ["pending", "accepted", "declined", "expired"],
            },
            "created_at": {"type": "string", "format": "date-time"},
        },
    },
    "SimulationSettings": {
        "type": "object",
        "description": "The simulation's pace. The dispatch is simulated, and these are its timings.",
        "required": [
            "dispatch_delay_seconds",
            "offer_window_seconds",
            "progress_delay_seconds",
            "driver_response_count",
        ],
        "properties": {
            "dispatch_delay_seconds": {"type": "integer", "minimum": 0, "maximum": 3600},
            "offer_window_seconds": {"type": "integer", "minimum": 0, "maximum": 86400},
            "progress_delay_seconds": {"type": "integer", "minimum": 0, "maximum": 3600},
            "driver_response_count": {"type": "integer", "minimum": 1, "maximum": 12},
        },
    },
    "Simulation": {
        "type": "object",
        "required": ["simulation"],
        "properties": {"simulation": ref("SimulationSettings")},
    },
    "Package": {
        "type": "object",
        "required": ["dimensions_mm", "weight_grams"],
        "properties": {
            "description": {"type": ["string", "null"]},
            "dimensions_mm": {
                "type": "object",
                "required": ["length", "width", "height"],
                "properties": {
                    "length": {"type": "integer", "minimum": 1, "maximum": 2000},
                    "width": {"type": "integer", "minimum": 1, "maximum": 2000},
                    "height": {"type": "integer", "minimum": 1, "maximum": 2000},
                },
            },
            "weight_grams": {"type": "integer", "minimum": 1, "maximum": 100000},
            "category": {"type": ["string", "null"]},
        },
    },
    "Contact": {
        "type": "object",
        "required": ["name", "phone"],
        "properties": {
            "name": {"type": "string", "maxLength": 120},
            "phone": {"type": "string", "description": "E.164. Stored encrypted; never returned."},
            "locale": {"type": ["string", "null"]},
        },
    },
    "DeliveryQuote": {
        "type": "object",
        "required": ["id", "service_type", "fare", "expires_at", "environment"],
        "properties": {
            "id": {"type": "string"},
            "service_type": {"type": "string", "enum": ["delivery"]},
            "pickup": ref("Point"),
            "dropoff": ref("Point"),
            "package": ref("Package"),
            "distance_meters": {"type": ["integer", "null"]},
            "duration_seconds": {"type": ["integer", "null"]},
            "route_source": {"type": "string"},
            "fare": {
                "type": "object",
                "required": ["recommended", "currency", "source"],
                "properties": {
                    "recommended": {"type": "integer"},
                    "currency": {"type": "string"},
                    "source": {"type": "string"},
                    "source_version": {"type": ["string", "null"]},
                },
            },
            "expires_at": {"type": "string", "format": "date-time"},
            "environment": {"type": "string", "enum": ["test", "live"]},
        },
    },
    "Delivery": {
        "type": "object",
        "required": ["id", "service_type", "status", "requester", "sender", "recipient", "fare", "route", "environment"],
        "properties": {
            "id": {"type": "string"},
            "service_type": {"type": "string", "enum": ["delivery"]},
            "status": {
                "type": "string",
                "enum": ["REQUESTED", "CANCELLED", "FAILED"],
            },
            "requester": ref("Requester"),
            "sender": ref("Contact"),
            "recipient": ref("Contact"),
            "pickup": ref("Point"),
            "dropoff": ref("Point"),
            "package": ref("Package"),
            "fare": ref("Fare"),
            "route": ref("Route"),
            "environment": {"type": "string", "enum": ["test", "live"]},
            "created_at": {"type": "string", "format": "date-time"},
            "updated_at": {"type": "string", "format": "date-time"},
        },
    },
    "LocationReading": {
        "type": "object",
        "description": "One device-reported location reading.",
        "required": ["ride_id", "source", "location", "observed_at", "received_at"],
        "properties": {
            "ride_id": {"type": "string"},
            "source": {"type": "string", "enum": ["driver_device_reported"]},
            "location": {
                "type": "object",
                "required": ["latitude", "longitude", "accuracy_meters"],
                "properties": {
                    "latitude": {"type": "number"},
                    "longitude": {"type": "number"},
                    "accuracy_meters": {"type": "number"},
                },
            },
            "observed_at": {"type": "string", "format": "date-time"},
            "received_at": {"type": "string", "format": "date-time"},
        },
    },
    "DriverSummary": {
        "type": "object",
        "description": "A limited summary of the assigned driver. No identifiers are exposed.",
        "required": ["display_name"],
        "properties": {
            "display_name": {"type": "string"},
            "vehicle": {"type": "object", "additionalProperties": True},
            "assigned_at": {"type": "string", "format": "date-time"},
            "source": {"type": "string"},
        },
    },
    "GuestNotification": {
        "type": "object",
        "description": "The guest invitation for a flexible-date ride.",
        "required": ["notification_id"],
        "properties": {
            "notification_id": {"type": "string"},
            "guest_action_token": {
                "type": "string",
                "description": "The one-time capability. Returned once, on retrieval.",
            },
        },
    },
}


def error_reasons():
    """The error codes the application can actually return.

    The catalogue is derived from the source rather than written by hand, so it
    cannot drift: a code that is removed stops being advertised, and a code
    that is added is advertised the moment it exists.
    """
    import os
    import re

    source_root = ROOT / "src" / "indrive"
    reasons = set()
    for directory, _, filenames in os.walk(source_root):
        if "__pycache__" in directory:
            continue
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            source = (Path(directory) / filename).read_text(encoding="utf-8")
            for match in re.finditer(r'ApiError\(\s*\d+\s*,\s*"([a-z0-9_]+)"', source):
                reasons.add(match.group(1))
    return sorted(reasons)


def route_error_reasons():
    """The error codes each route can return, read from the application.

    The route map decides which routes exist, and the source of each view
    (and of the module helpers it calls) decides which codes it can fail
    with. Nothing here is written by hand, so the catalogue cannot drift.
    """
    import inspect
    import re
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from indrive import create_app

    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "sqlite+pysqlite:///:memory:",
            "REDIS_CLIENT": object(),
            "AUTO_CREATE_SCHEMA": True,
            "CREDENTIAL_PEPPER": "openapi",
            "GUEST_TOKEN_ENCRYPTION_KEY": "b3BlbmFwaS1rZXktMzItYnl0ZXMtaW5ndW0=",
            "WEBHOOK_SECRET_ENCRYPTION_KEY": "b3BlbmFwaS13ZWJob29rLWtleS0zMmJ5dGVz",
            "METRICS_TOKEN": "openapi",
        }
    )
    pattern = re.compile(r'ApiError\(\s*\d+\s*,\s*"([a-z0-9_]+)"')
    results = {}
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith(API):
            continue
        # The view is wrapped by the authentication and mutation decorators;
        # unwrap it to reach the function that actually handles the request.
        view = inspect.unwrap(app.view_functions[rule.endpoint])
        sources = [inspect.getsource(view)]
        for name in set(re.findall(r"\b(_[a-z_][a-z0-9_]*)\(", sources[0])):
            candidate = view.__globals__.get(name)
            if candidate is not None and inspect.isfunction(candidate):
                try:
                    sources.append(inspect.getsource(candidate))
                except OSError:
                    pass
        codes = sorted(set(pattern.findall("\n".join(sources))))
        path = re.sub(r"<[^:>]+:([^>]+)>", r"{\1}", rule.rule[len(API):])
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            results[(path, method.lower())] = codes
    return results


def build():
    paths = {
        "/keys": {
            "get": op(
                "listApiKeys", "List this application's API keys.", ["developers"],
                {**ok({"type": "object", "properties": {"keys": {"type": "array", "items": {"$ref": "#/components/schemas/ApiKey"}}}}), **error()},
                description="Secret values are never returned by this operation. Use keys:read.",
            ),
            "post": op(
                "createApiKey", "Create a scoped API key.", ["developers"],
                {**created({"type": "object", "properties": {"data": {"$ref": "#/components/schemas/NewApiKey"}}}), **error()},
                requestBody=json_body({"type": "object", "required": ["name"], "properties": {
                    "name": {"type": "string", "maxLength": 120},
                    "scopes": {"type": "array", "items": {"type": "string"}, "description": "Must be a subset of the calling key's scopes."},
                    "idempotency_key": {"type": "string", "format": "uuid", "description": "May be supplied here or as the Idempotency-Key header."},
                }}),
                description="The new secret is returned once. Requires keys:write.",
            ),
        },
        "/keys/{key_id}": {
            "delete": op(
                "revokeApiKey", "Revoke an API key belonging to this application.", ["developers"],
                {**ok({"type": "object", "properties": {"data": {"type": "object", "properties": {"id": {"type": "string"}, "status": {"type": "string"}}}}}), **error()},
                parameters=[
                    {"name": "key_id", "in": "path", "required": True, "schema": {"type": "string"}},
                    {"name": "Idempotency-Key", "in": "header", "required": True, "schema": {"type": "string"}, "description": "UUID used to safely retry this mutation."},
                ],
                description="Requires keys:write. A revoked key cannot be restored.",
            ),
        },
        "/usage": {
            "get": op(
                "getApplicationUsage", "Read this application's recent API usage.", ["developers"],
                {**ok({"type": "object", "properties": {"data": {"type": "object", "properties": {
                    "application_id": {"type": "string"}, "environment": {"type": "string"},
                    "period_days": {"type": "integer"}, "requests": {"type": "integer"},
                    "errors": {"type": "integer"}, "rate_limit_per_minute": {"type": "integer"},
                    "endpoints": {"type": "array", "items": {"type": "object"}},
                }}}}), **error()},
                parameters=[{"name": "days", "in": "query", "required": False, "schema": {"type": "integer", "minimum": 1, "maximum": 30}, "description": "Usage window; defaults to 7 days."}],
                description="Requires usage:read. Counts are recorded per app and environment.",
            ),
        },
        "/products": {
            "get": op(
                "listProducts",
                "List the ride types that can be booked.",
                ["products"],
                {
                    **ok(collection("Product")),
                    **error(),
                },
                parameters=[LIMIT, CURSOR],
            )
        },
        "/ride-estimates": {
            "post": op(
                "createRideEstimate",
                "Price a route and publish the recommended minimum fare.",
                ["rides"],
                {
                    **created(ref("RideEstimate")),
                    **error(),
                },
                requestBody=json_body(
                    {
                        "type": "object",
                        "required": ["product_id", "booking_mode", "pickup", "dropoff"],
                        "properties": {
                            "idempotency_key": {"type": "string", "format": "uuid"},
                            "product_id": {"type": "string"},
                            "booking_mode": {
                                "type": "string",
                                "enum": ["on_demand", "scheduled", "flexible_date"],
                            },
                            "pickup": ref("Point"),
                            "dropoff": ref("Point"),
                            "stops": {"type": "array", "items": ref("Point"), "maxItems": 5},
                            "pickup_at": {
                                "type": "string",
                                "format": "date-time",
                                "description": "For a scheduled ride. Required then, and forbidden otherwise.",
                            },
                            "booked_local_date": {
                                "type": "string",
                                "format": "date",
                                "description": "For a flexible-date ride. Required then, and forbidden otherwise.",
                            },
                            "timezone": {
                                "type": "string",
                                "description": "IANA zone. Required for a scheduled or flexible-date ride.",
                            },
                        },
                    },
                    required=False,
                ),
            )
        },
        "/rides": {
            "get": op(
                "listRides",
                "List the rides this application owns, newest first.",
                ["rides"],
                {**ok(collection("Ride")), **error()},
                parameters=[LIMIT, CURSOR],
            ),
            "post": op(
                "createRide",
                "Create a ride from an estimate and put the offer on the table.",
                ["rides"],
                {**accepted(ref("Ride")), **error()},
                requestBody=json_body(
                    {
                        "type": "object",
                        "required": ["estimate_id", "requester", "passenger"],
                        "properties": {
                            "idempotency_key": {"type": "string", "format": "uuid"},
                            "estimate_id": {"type": "string"},
                            "requester": ref("Requester"),
                            "passenger": ref("Passenger"),
                            "offered_fare": {
                                "type": "integer",
                                "description": (
                                    "What the requester proposes, in minor units. Defaults to the "
                                    "recommended minimum, and may not be below it."
                                ),
                            },
                            "driver_note": {"type": "string", "maxLength": 500},
                            "expense_note": {"type": "string", "maxLength": 500},
                            "metadata": {"type": "object", "additionalProperties": True},
                        },
                    }
                ),
            ),
        },
        "/rides/{ride_id}": {
            "parameters": [RIDE_ID],
            "get": op(
                "getRide",
                "Read a ride.",
                ["rides"],
                {**ok(ref("Ride")), **error()},
            ),
            "patch": op(
                "updateRide",
                "Change a ride: accept a counter-offer, make a new offer, reschedule, or cancel.",
                ["rides"],
                {
                    **ok(ref("Ride")),
                    **error(),
                },
                parameters=[
                    {
                        "name": "If-Match",
                        "in": "header",
                        "required": False,
                        "description": "The etag of the ride. A stale version is refused with 412.",
                        "schema": {"type": "string"},
                    }
                ],
                requestBody=json_body(
                    {
                        "type": "object",
                        "properties": {
                            "idempotency_key": {"type": "string", "format": "uuid"},
                            "accepted_offer_id": {
                                "type": "string",
                                "description": "Accept this driver's response.",
                            },
                            "offered_fare": {
                                "type": "integer",
                                "description": "Make a new offer. Not below the recommended minimum.",
                            },
                            "status": {
                                "type": "string",
                                "enum": ["cancelled"],
                                "description": "Cancel the ride.",
                            },
                            "pickup_at": {
                                "type": "string",
                                "format": "date-time",
                                "description": "Move the ride to a different time.",
                            },
                            "booked_local_date": {
                                "type": "string",
                                "format": "date",
                                "description": "Move a flexible-date ride to a different date.",
                            },
                            "timezone": {"type": "string", "description": "IANA zone."},
                        },
                    },
                    required=False,
                ),
            ),
        },
        "/rides/{ride_id}/offers": {
            "parameters": [RIDE_ID],
            "get": op(
                "listRideOffers",
                "List the drivers' responses to the requester's offer.",
                ["rides"],
                {**ok(collection("RideOffer")), **error()},
            ),
        },
        "/rides/{ride_id}/driver": {
            "parameters": [RIDE_ID],
            "get": op(
                "getRideDriver",
                "Read a limited summary of the assigned driver.",
                ["rides"],
                {**ok(ref("DriverSummary")), **error()},
            ),
        },
        "/rides/{ride_id}/location": {
            "parameters": [RIDE_ID],
            "get": op(
                "getRideLocation",
                "Read the latest sufficiently fresh device-reported location.",
                ["rides"],
                {**ok(ref("LocationReading")), **error()},
            ),
            "post": op(
                "reportRideLocation",
                "Report one device-reported location reading for an assigned ride.",
                ["rides"],
                {**created(ref("LocationReading")), **error()},
                security=[{"driverDevice": []}],
                requestBody=json_body(
                    {
                        "type": "object",
                        "required": ["update_id", "latitude", "longitude", "accuracy_meters", "observed_at"],
                        "properties": {
                            "update_id": {
                                "type": "string",
                                "format": "uuid",
                                "description": "Generated by the device. A retry with the same id is safe.",
                            },
                            "latitude": {"type": "number", "minimum": -90, "maximum": 90},
                            "longitude": {"type": "number", "minimum": -180, "maximum": 180},
                            "accuracy_meters": {"type": "number", "exclusiveMinimum": 0},
                            "observed_at": {
                                "type": "string",
                                "format": "date-time",
                                "description": "When the device observed it, not when it sent it.",
                            },
                        },
                    }
                ),
            ),
        },
        "/rides/{ride_id}/status": {
            "parameters": [RIDE_ID],
            "post": op(
                "reportRideStatus",
                "Apply the next allowed lifecycle transition, as the assigned device.",
                ["rides"],
                {**accepted(ref("Ride")), **error()},
                security=[{"driverDevice": []}],
                requestBody=json_body(
                    {
                        "type": "object",
                        "required": ["update_id", "status"],
                        "properties": {
                            "update_id": {"type": "string", "format": "uuid"},
                            "status": {
                                "type": "string",
                                "enum": [
                                    "DRIVER_ARRIVING",
                                    "DRIVER_ARRIVED",
                                    "TRIP_STARTED",
                                    "COMPLETED",
                                ],
                            },
                        },
                    }
                ),
            ),
        },
        "/guest-bookings/select-time": {
            "post": op(
                "selectGuestTime",
                "Redeem a guest capability and choose the pickup time.",
                ["guests"],
                {**ok(ref("Ride")), **error()},
                security=[{"guestAction": []}],
                requestBody=json_body(
                    {
                        "type": "object",
                        "required": ["local_date", "local_time", "timezone"],
                        "properties": {
                            "idempotency_key": {"type": "string", "format": "uuid"},
                            "local_date": {"type": "string", "format": "date"},
                            "local_time": {"type": "string", "description": "An ISO local time."},
                            "timezone": {"type": "string"},
                            "utc_offset": {
                                "type": "string",
                                "description": "Required only when the local time is ambiguous.",
                                "pattern": "^[+-]\\d{2}:\\d{2}$",
                            },
                        },
                    }
                ),
            )
        },
        "/delivery-quotes": {
            "post": op(
                "createDeliveryQuote",
                "Price a parcel movement.",
                ["deliveries"],
                {**created(ref("DeliveryQuote")), **error()},
                requestBody=json_body(
                    {
                        "type": "object",
                        "required": ["product_id", "pickup", "dropoff", "package"],
                        "properties": {
                            "idempotency_key": {"type": "string", "format": "uuid"},
                            "product_id": {"type": "string"},
                            "pickup": ref("Point"),
                            "dropoff": ref("Point"),
                            "package": ref("Package"),
                        },
                    }
                ),
            )
        },
        "/deliveries": {
            "post": op(
                "createDelivery",
                "Create a delivery from a quote.",
                ["deliveries"],
                {**accepted(ref("Delivery")), **error()},
                requestBody=json_body(
                    {
                        "type": "object",
                        "required": ["quote_id", "requester", "sender", "recipient"],
                        "properties": {
                            "idempotency_key": {"type": "string", "format": "uuid"},
                            "quote_id": {"type": "string"},
                            "requester": ref("Requester"),
                            "sender": ref("Contact"),
                            "recipient": ref("Contact"),
                            "offered_fare": {"type": "integer"},
                            "pickup_note": {"type": "string", "maxLength": 500},
                            "dropoff_note": {"type": "string", "maxLength": 500},
                        },
                    }
                ),
            )
        },
        "/deliveries/{delivery_id}": {
            "parameters": [
                {
                    "name": "delivery_id",
                    "in": "path",
                    "required": True,
                    "description": "The delivery's opaque identifier.",
                    "schema": {"type": "string"},
                }
            ],
            "get": op(
                "getDelivery",
                "Read a delivery.",
                ["deliveries"],
                {**ok(ref("Delivery")), **error()},
            ),
            "patch": op(
                "updateDelivery",
                "Cancel a delivery.",
                ["deliveries"],
                {**ok(ref("Delivery")), **error()},
                requestBody=json_body(
                    {
                        "type": "object",
                        "required": ["status"],
                        "properties": {
                            "idempotency_key": {"type": "string", "format": "uuid"},
                            "status": {"type": "string", "enum": ["cancelled"]},
                        },
                    }
                ),
            ),
        },
        "/deliveries/{delivery_id}/courier": {
            "parameters": [
                {
                    "name": "delivery_id",
                    "in": "path",
                    "required": True,
                    "description": "The delivery's opaque identifier.",
                    "schema": {"type": "string"},
                }
            ],
            "get": op(
                "getDeliveryCourier",
                "Read a limited summary of the courier carrying a delivery.",
                ["deliveries"],
                {**ok(ref("DeliveryCourier")), **error()},
            ),
        },
        "/deliveries/{delivery_id}/offers": {
            "parameters": [
                {
                    "name": "delivery_id",
                    "in": "path",
                    "required": True,
                    "description": "The delivery's opaque identifier.",
                    "schema": {"type": "string"},
                }
            ],
            "get": op(
                "listDeliveryOffers",
                "List the couriers' responses to the sender's offer.",
                ["deliveries"],
                {**ok(collection("DeliveryOffer")), **error()},
            ),
        },
        "/events": {
            "get": op(
                "listEvents",
                "Read the event feed.",
                ["events"],
                {**ok(collection("Event")), **error()},
                parameters=[
                    LIMIT,
                    CURSOR,
                    {
                        "name": "resource_type",
                        "in": "query",
                        "required": False,
                        "schema": {"type": "string", "enum": ["ride", "delivery"]},
                    },
                    {
                        "name": "event_type",
                        "in": "query",
                        "required": False,
                        "schema": {"type": "string"},
                    },
                ],
            )
        },
        "/events/{event_id}": {
            "parameters": [EVENT_ID],
            "get": op(
                "getEvent",
                "Read one immutable event.",
                ["events"],
                {**ok(ref("Event")), **error()},
            ),
        },
        "/webhooks": {
            "get": op(
                "listWebhooks",
                "List the event endpoints this application owns.",
                ["webhooks"],
                {**ok(collection("WebhookEndpoint")), **error()},
                parameters=[LIMIT],
            ),
            "post": op(
                "createWebhook",
                "Register an event endpoint. The signing secret is returned once.",
                ["webhooks"],
                {**created(ref("WebhookEndpoint")), **error()},
                requestBody=json_body(
                    {
                        "type": "object",
                        "required": ["url", "event_types"],
                        "properties": {
                            "idempotency_key": {"type": "string", "format": "uuid"},
                            "url": {"type": "string", "format": "uri"},
                            "description": {"type": "string", "maxLength": 160},
                            "event_types": {
                                "type": "array",
                                "minItems": 1,
                                "items": {"type": "string"},
                            },
                        },
                    }
                ),
            ),
        },
        "/webhooks/{webhook_id}": {
            "parameters": [WEBHOOK_ID],
            "get": op(
                "getWebhook",
                "Read an event endpoint.",
                ["webhooks"],
                {**ok(ref("WebhookEndpoint")), **error()},
            ),
            "patch": op(
                "updateWebhook",
                "Change an event endpoint's destination, subscriptions, or state.",
                ["webhooks"],
                {**ok(ref("WebhookEndpoint")), **error()},
                requestBody=json_body(
                    {
                        "type": "object",
                        "properties": {
                            "idempotency_key": {"type": "string", "format": "uuid"},
                            "url": {"type": "string", "format": "uri"},
                            "description": {"type": "string", "maxLength": 160},
                            "event_types": {"type": "array", "items": {"type": "string"}},
                            "enabled": {"type": "boolean"},
                        },
                    },
                    required=False,
                ),
            ),
            "delete": op(
                "deleteWebhook",
                "Disable an event endpoint. The event history is kept.",
                ["webhooks"],
                {**no_content(), **error()},
            ),
        },
        "/webhooks/{webhook_id}/rotate-secret": {
            "parameters": [WEBHOOK_ID],
            "post": op(
                "rotateWebhookSecret",
                "Issue a new signing secret. The previous one stays valid for an overlap.",
                ["webhooks"],
                {**ok(ref("WebhookEndpoint")), **error()},
            ),
        },
        "/webhooks/{webhook_id}/deliveries": {
            "parameters": [WEBHOOK_ID],
            "get": op(
                "listWebhookDeliveries",
                "Inspect the delivery attempts for an event endpoint.",
                ["webhooks"],
                {**ok(collection("WebhookDelivery")), **error()},
                parameters=[
                    LIMIT,
                    {
                        "name": "status",
                        "in": "query",
                        "required": False,
                        "schema": {
                            "type": "string",
                            "enum": ["pending", "in_progress", "succeeded", "dead_lettered", "cancelled"],
                        },
                    },
                ],
            ),
        },
        "/webhooks/{webhook_id}/deliveries/{delivery_id}/replay": {
            "parameters": [
                WEBHOOK_ID,
                {
                    "name": "delivery_id",
                    "in": "path",
                    "required": True,
                    "description": "The delivery's opaque identifier.",
                    "schema": {"type": "string"},
                },
            ],
            "post": op(
                "replayWebhookDelivery",
                "Queue a delivery again. The event identifier and body are preserved.",
                ["webhooks"],
                {**accepted(ref("WebhookDelivery")), **error()},
            ),
        },
        "/simulation": {
            "get": op(
                "getSimulation",
                "Read the simulation's pace.",
                ["simulation"],
                {**ok(ref("Simulation")), **error()},
            ),
            "patch": op(
                "updateSimulation",
                "Change the simulation's pace.",
                ["simulation"],
                {**ok(ref("Simulation")), **error()},
                requestBody=json_body(
                    {
                        "type": "object",
                        "properties": {
                            "idempotency_key": {"type": "string", "format": "uuid"},
                            "dispatch_delay_seconds": {"type": "integer", "minimum": 0, "maximum": 3600},
                            "offer_window_seconds": {"type": "integer", "minimum": 0, "maximum": 86400},
                            "progress_delay_seconds": {"type": "integer", "minimum": 0, "maximum": 3600},
                            "driver_response_count": {"type": "integer", "minimum": 1, "maximum": 12},
                        },
                    },
                    required=False,
                ),
            ),
        },
        "/test/guest-notifications/{notification_id}/retrieve": {
            "parameters": [
                {
                    "name": "notification_id",
                    "in": "path",
                    "required": True,
                    "description": "The guest invitation's identifier.",
                    "schema": {"type": "string"},
                }
            ],
            "post": op(
                "retrieveGuestNotification",
                "Open a guest invitation once and read its one-time capability.",
                ["guests"],
                {**ok(ref("GuestNotification")), **error()},
                requestBody=json_body(
                    {
                        "type": "object",
                        "properties": {"idempotency_key": {"type": "string", "format": "uuid"}},
                    },
                    required=False,
                ),
            ),
        },
    }

    catalogue = route_error_reasons()
    for path, item in paths.items():
        for method, operation in item.items():
            if method in ("parameters", "summary", "description"):
                continue
            operation["x-error-reasons"] = catalogue.get((path, method), [])

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "inDrive Developer API",
            "version": "1.0.0",
            "summary": "inDrive mobility services with peer-to-peer fare negotiation.",
            "description": (
                "Creates and tracks rides whose fare is negotiated: the platform "
                "publishes a recommended minimum, the requester proposes what to "
                "pay, and drivers accept, counter, or decline.\n\n"
                "The dispatch is produced by a local simulation. Every response "
                "that involves a driver, an offer, or a ride's progress is "
                "labelled as simulated, and the product never claims otherwise."
            ),
            "license": {"name": "Proprietary"},
        },
        "servers": [
            {"url": "https://api.example.com/api/indrive/v1", "description": "A deployment."},
            {"url": "http://localhost:5055/api/indrive/v1", "description": "A local deployment."},
        ],
        "tags": [
            {"name": "rides", "description": "Rides, their estimates, and their offers."},
            {"name": "guests", "description": "The guest half of a flexible-date booking."},
            {"name": "deliveries", "description": "Parcel movements: quotes, courier negotiation, and the courier's journey."},
            {"name": "events", "description": "The immutable event feed."},
            {"name": "webhooks", "description": "Event delivery to a subscriber."},
            {"name": "simulation", "description": "The simulation's pace."},
            {"name": "products", "description": "The ride types that can be booked."},
        ],
        "paths": paths,
        "components": {
            "securitySchemes": {
                "bearer": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "An application credential.",
                },
                "driverDevice": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "Authorization",
                    "description": "A ride-bound device credential: `DriverDevice <credential>`.",
                },
                "guestAction": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "Authorization",
                    "description": "A one-time guest capability: `GuestAction <capability>`.",
                },
            },
            "schemas": SCHEMAS,
            "responses": {
                "Unauthenticated": {
                    "description": "The credential is missing, expired, or invalid.",
                    "content": {"application/json": {"schema": ref("Error")}},
                },
                "Forbidden": {
                    "description": "The credential does not grant what this needs.",
                    "content": {"application/json": {"schema": ref("Error")}},
                },
                "NotFound": {
                    "description": "There is no such resource for this caller.",
                    "content": {"application/json": {"schema": ref("Error")}},
                },
                "Conflict": {
                    "description": "The request conflicts with the resource's state.",
                    "content": {"application/json": {"schema": ref("Error")}},
                },
                "PreconditionFailed": {
                    "description": "The resource has changed since it was read.",
                    "content": {"application/json": {"schema": ref("Error")}},
                },
                "Unprocessable": {
                    "description": "The request is well formed but its values are not valid.",
                    "content": {"application/json": {"schema": ref("Error")}},
                },
                "TooManyRequests": {
                    "description": "The request limit has been reached.",
                    "headers": {
                        "Retry-After": {"schema": {"type": "integer"}, "description": "Seconds to wait."}
                    },
                    "content": {"application/json": {"schema": ref("Error")}},
                },
                "Unavailable": {
                    "description": "A dependency is not available. Retry later.",
                    "content": {"application/json": {"schema": ref("Error")}},
                },
            },
        },
        "security": [{"bearer": []}],
        "x-error-reasons": error_reasons(),
    }


if __name__ == "__main__":
    document = build()
    OUT.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
