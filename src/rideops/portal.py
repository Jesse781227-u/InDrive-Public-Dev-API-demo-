"""The developer portal: the pages a developer reads before the first call.

The portal is the front door of the concept. It explains what the API is for,
walks a developer to a first ride, hands out a sandbox key, and lists the
events a webhook can receive. Every page carries the personal-project
statement, and so does the sandbox key's response.
"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, render_template, request, send_from_directory
from redis.exceptions import RedisError

from rideops.concept import CONCEPT_NOTICE, CONCEPT_STATEMENT, PRODUCT_NAME
from rideops.errors import ApiError
from rideops.event_catalogue import EVENT_CATALOGUE
from rideops.sandbox import issue_sandbox_key

portal = Blueprint("portal", __name__)

#: Photographs free under the Unsplash License, each chosen to show what it
#: stands for. They are served by Unsplash, as its guidelines ask, and
#: credited where they appear and on /about.
PHOTOS = {
    "airport": {
        "id": "1646300863564-e3999d45d113",
        "alt": "A traveller with two suitcases at an airport",
        "by": "Kagou Dicko",
        "page": "https://unsplash.com/photos/_LBkpOjQ1eU",
    },
    "passenger": {
        "id": "1536139414673-1b479272ea38",
        "alt": "A smiling passenger sitting in a car",
        "by": "Joshua Oluwagbemiga",
        "page": "https://unsplash.com/photos/xpTsS9PJMXQ",
    },
    "driver": {
        "id": "1562101074-ddc04071bdc8",
        "alt": "A smiling driver at the wheel of a car",
        "by": "Qim Manifester",
        "page": "https://unsplash.com/photos/r3ASCx8xuso",
    },
    "courier": {
        "id": "1659484789150-7d9e164cf8a7",
        "alt": "A dispatch rider with a delivery box on a motorcycle",
        "by": "Habila Mazawaje",
        "page": "https://unsplash.com/photos/079sJy679Zw",
    },
    "hotel": {
        "id": "1758193783649-13371d7fb8dd",
        "alt": "A hotel lobby with a reception desk",
        "by": "Aalo Lens",
        "page": "https://unsplash.com/photos/Accg0bUgp7k",
    },
    "store": {
        "id": "1705579609365-5e0b857bd038",
        "alt": "A seller checking a packaged order",
        "by": "ThisisEngineering",
        "page": "https://unsplash.com/photos/-NWgJiCkO5U",
    },
    "restaurant": {
        "id": "1687422808248-f807f4ea2a2e",
        "alt": "A cook in an apron taking an order on his phone",
        "by": "Ali Mkumbwa",
        "page": "https://unsplash.com/photos/uk3ey_vhDKA",
    },
    "shop": {
        "id": "1687422808311-a776f467a468",
        "alt": "A shopkeeper at the counter of her shop",
        "by": "Ali Mkumbwa",
        "page": "https://unsplash.com/photos/EOkN2pRjFsg",
    },
    "parcels": {
        "id": "1781276532606-12957bd9a930",
        "alt": "A courier on a scooter carrying parcels",
        "by": "Sushanta Rokka",
        "page": "https://unsplash.com/photos/8KeNG7-kqtU",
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


@portal.get("/favicon.ico")
def favicon():
    """Browsers ask for /favicon.ico on their own, whatever a page links."""
    return send_from_directory(current_app.static_folder + "/brand", "favicon.ico", max_age=604800)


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
