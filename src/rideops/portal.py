"""The developer portal: the pages a developer reads before the first call.

The portal is the front door of the concept. It explains what the API is for,
walks a developer to a first ride, hands out a sandbox key, and lists the
events a webhook can receive. Every page carries the personal-project
statement, and so does the sandbox key's response.
"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, render_template, request
from redis.exceptions import RedisError

from rideops.concept import CONCEPT_NOTICE, CONCEPT_STATEMENT, PRODUCT_NAME
from rideops.errors import ApiError
from rideops.event_catalogue import EVENT_CATALOGUE
from rideops.sandbox import issue_sandbox_key

portal = Blueprint("portal", __name__)

#: Photographs from Nigerian photographers, free under the Unsplash License.
#: They are served by Unsplash, as its guidelines ask, and credited where
#: they appear and on /about.
PHOTOS = {
    "hero": {
        "id": "1618434772352-4e2ac5d9d0a4",
        "alt": "A man with a backpack standing beside a yellow car",
        "by": "Ayoola Salako",
        "page": "https://unsplash.com/photos/l62A4-H566Y",
    },
    "rides": {
        "id": "1618434772075-47936b9f2840",
        "alt": "A man in a red jacket beside a yellow car",
        "by": "Ayoola Salako",
        "page": "https://unsplash.com/photos/xBzQWdpfDEU",
    },
    "delivery": {
        "id": "1542990725-319ce3f87c0c",
        "alt": "A man riding a motorcycle",
        "by": "Adeboro Odunlami",
        "page": "https://unsplash.com/photos/-gcjqiwbZdM",
    },
    "shop": {
        "id": "1660583165282-546329047b15",
        "alt": "People standing outside a shop",
        "by": "Fahd Aminu",
        "page": "https://unsplash.com/photos/qbRxe2XYx3k",
    },
    "parcels": {
        "id": "1579998120084-16688be7b6d1",
        "alt": "A woman standing beside cardboard boxes",
        "by": "Mary",
        "page": "https://unsplash.com/photos/gIAQHllMI2k",
    },
    "street": {
        "id": "1697578878473-230ac9f2fc5b",
        "alt": "A person riding a motorcycle down a street",
        "by": "Francis Tokede",
        "page": "https://unsplash.com/photos/Y7bSUin_bWo",
    },
    "van": {
        "id": "1636063448667-a42a681a7847",
        "alt": "A man driving a yellow van down a street",
        "by": "Ben Iwara",
        "page": "https://unsplash.com/photos/FHo82ziqAaQ",
    },
    "city": {
        "id": "1654762550505-7c58277e0fac",
        "alt": "People riding bikes down a street",
        "by": "Francis Tokede",
        "page": "https://unsplash.com/photos/G1c8iGBCC4g",
    },
}

#: The sections of the API reference, each with its own page under /docs.
API_SECTIONS = (
    ("products", "Products", "What can be booked here, its currency, and its time zone."),
    ("rides", "Rides", "Estimates, rides, offers, counter-offers, and the trip."),
    ("guests", "Guests", "Let a guest choose the time of a flexible-date ride."),
    ("deliveries", "Deliveries", "Parcels to up to three addresses with one courier."),
    ("events", "Events", "The ordered, immutable record of everything that happened."),
    ("webhooks", "Webhooks", "Signed, retried delivery of events to your endpoint."),
    ("simulation", "Simulation", "The pace of the sandbox: slow it down or speed it up."),
)

def _operation_count() -> int:
    """How many operations the API description documents."""
    import json
    from pathlib import Path

    document = json.loads((Path(__file__).parent / "openapi.json").read_text(encoding="utf-8"))
    methods = {"get", "post", "put", "patch", "delete"}
    return sum(1 for item in document["paths"].values() for method in item if method in methods)


OPERATION_COUNT = _operation_count()

#: path -> (template, page title, navigation key)
_PAGES = {
    "/": ("portal/index.html", "Build on inDrive in Nigeria", "home"),
    "/about": ("portal/about.html", "About this project", "about"),
    "/developers/quickstart": ("portal/quickstart.html", "Quickstart", "quickstart"),
    "/developers/keys": ("portal/keys.html", "Get a sandbox key", "keys"),
    "/developers/webhooks": ("portal/webhooks.html", "Webhooks", "webhooks"),
}


def _page(path: str):
    template, title, nav = _PAGES[path]

    def view():
        return render_template(
            template,
            title=title,
            nav=nav,
            product_name=PRODUCT_NAME,
            concept_notice=CONCEPT_NOTICE,
            concept_statement=CONCEPT_STATEMENT,
            photos=PHOTOS,
            api_sections=API_SECTIONS,
            event_count=len(EVENT_CATALOGUE),
            operation_count=OPERATION_COUNT,
        )

    view.__name__ = f"page_{nav}"
    return view


for _path in _PAGES:
    portal.add_url_rule(_path, view_func=_page(_path), methods=["GET"])


@portal.get("/developers/event-types")
def event_types():
    """The webhook event catalogue, as the API enforces it."""
    return jsonify(
        {
            "event_types": [
                {"type": name, "description": description}
                for name, description in EVENT_CATALOGUE
            ]
        }
    )


@portal.post("/developers/sandbox-keys")
def create_sandbox_key():
    """Issue a sandbox key to anyone who asks, at a bounded rate.

    The caller has to acknowledge that this is a personal concept and not an
    inDrive service before a key is issued, so nobody leaves with a key
    believing it reaches a real platform.
    """
    if not current_app.config.get("SANDBOX_KEYS_ENABLED", True):
        raise ApiError(404, "sandbox_keys_disabled", "Self-serve sandbox keys are not enabled here.")
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ApiError(400, "invalid_json", "A JSON request body is required.")
    app_name = body.get("app_name")
    if not isinstance(app_name, str) or not app_name.strip() or len(app_name.strip()) > 80:
        raise ApiError(422, "invalid_field", "app_name must be 1-80 characters.", field="app_name")
    if body.get("acknowledge_concept") is not True:
        raise ApiError(
            422,
            "concept_not_acknowledged",
            "Confirm that you understand this is a personal concept, not an inDrive service.",
            field="acknowledge_concept",
        )
    _limit_by_caller()
    key = issue_sandbox_key(
        current_app.extensions["database_engine"],
        pepper=current_app.config["CREDENTIAL_PEPPER"],
        display_name=app_name.strip(),
        key_name="Portal sandbox key",
        lifetime_days=int(current_app.config["SANDBOX_KEY_LIFETIME_DAYS"]),
    )
    return jsonify(
        {
            "data": {
                "application_id": key.application_id,
                "api_key": key.api_key,
                "environment": "test",
                "scopes": list(key.scopes),
                "expires_at": key.expires_at.isoformat().replace("+00:00", "Z")
                if key.expires_at
                else None,
                "base_url": request.host_url.rstrip("/") + "/api/ride-ops/v1",
            },
            "notice": f"{PRODUCT_NAME}: {CONCEPT_STATEMENT}",
        }
    ), 201


def _limit_by_caller() -> None:
    limit = int(current_app.config["SANDBOX_KEYS_PER_HOUR"])
    redis = current_app.extensions["redis_client"]
    key = f"portal:sandbox-keys:{request.remote_addr or 'unknown'}"
    script = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], 3600) end
return count
"""
    try:
        count = int(redis.eval(script, 1, key))
        retry_after = max(1, int(redis.ttl(key)))
    except RedisError as error:
        current_app.logger.exception("Redis check for sandbox keys failed")
        raise ApiError(503, "rate_limit_unavailable", "Sandbox keys are temporarily unavailable.") from error
    if count > limit:
        raise ApiError(
            429,
            "rate_limit_exceeded",
            "Too many sandbox keys from this address. Try again later.",
            error_type="rate_limit_error",
            retry_after=retry_after,
        )
