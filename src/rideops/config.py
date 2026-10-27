import base64
import os
from collections.abc import Mapping
from typing import Any

_TRUTHY = {"1", "true", "yes", "on"}
_FALSEY = {"0", "false", "no", "off"}


def normalize_database_url(url: str) -> str:
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in _TRUTHY:
        return True
    if normalized in _FALSEY:
        return False
    raise RuntimeError(f"{name} must be a boolean value, not {raw!r}.")


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise RuntimeError(f"{name} must be an integer, not {raw!r}.") from error


def env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError as error:
        raise RuntimeError(f"{name} must be a number, not {raw!r}.") from error


class Config:
    DATABASE_URL = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://localhost:5432/ride_ops",
    )
    REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    ENVIRONMENT = os.getenv("APP_ENVIRONMENT", "test")
    CREDENTIAL_PEPPER = os.getenv("CREDENTIAL_PEPPER", "")
    GUEST_TOKEN_ENCRYPTION_KEY = os.getenv("GUEST_TOKEN_ENCRYPTION_KEY", "")
    AUTO_CREATE_SCHEMA = False
    RATE_LIMIT_PER_MINUTE = 120
    DRIVER_LOCATION_MAX_AGE_SECONDS = int(os.getenv("DRIVER_LOCATION_MAX_AGE_SECONDS", "120"))
    DRIVER_LOCATION_FUTURE_SKEW_SECONDS = int(os.getenv("DRIVER_LOCATION_FUTURE_SKEW_SECONDS", "30"))
    DRIVER_LOCATION_MAX_ACCURACY_METERS = float(os.getenv("DRIVER_LOCATION_MAX_ACCURACY_METERS", "500"))
    METRICS_TOKEN = os.getenv("METRICS_TOKEN", "")
    # How many proxies sit in front of the service (1 on Render). Their
    # X-Forwarded-For and X-Forwarded-Proto headers are then trusted for the
    # caller's address and scheme. 0 trusts none.
    TRUSTED_PROXY_COUNT = env_int("TRUSTED_PROXY_COUNT", 0)
    METRICS_WINDOW_SECONDS = int(os.getenv("METRICS_WINDOW_SECONDS", "3600"))
    TESTING = False

    # --- The delivery surface --------------------------------------------------
    # Parcel delivery is a first-class surface, modelled on inDrive's business
    # delivery: up to three addresses with one courier, and a price the sender
    # offers rather than a price the platform sets. Set this to false to take
    # the delivery routes and delivery products out of service.
    DELIVERY_SURFACE_ENABLED = env_flag("DELIVERY_SURFACE_ENABLED", True)

    # --- The operations console ----------------------------------------------
    # The console is an operator surface. It mints a short-lived, console-scoped
    # credential for the browser. Set CONSOLE_ACCESS_TOKEN to require one.
    CONSOLE_ENABLED = env_flag("CONSOLE_ENABLED", True)
    CONSOLE_ACCESS_TOKEN = os.getenv("CONSOLE_ACCESS_TOKEN", "")

    # --- The developer portal ------------------------------------------------
    # Anyone can create a sandbox key from /developers/keys. A sandbox key only
    # reaches the simulation, expires on its own, and is limited per caller.
    SANDBOX_KEYS_ENABLED = env_flag("SANDBOX_KEYS_ENABLED", True)
    SANDBOX_KEYS_PER_HOUR = env_int("SANDBOX_KEYS_PER_HOUR", 5)
    SANDBOX_KEY_LIFETIME_DAYS = env_int("SANDBOX_KEY_LIFETIME_DAYS", 30)

    # --- The local simulation ------------------------------------------------
    # Rides, driver responses, and ride progress are produced by a simulation
    # inside this process. There is no outside ride platform, no dispatch
    # engine, and no passenger messaging route.
    SIMULATION_DISPATCH_DELAY_SECONDS = env_int("SIMULATION_DISPATCH_DELAY_SECONDS", 6)
    SIMULATION_OFFER_WINDOW_SECONDS = env_int("SIMULATION_OFFER_WINDOW_SECONDS", 120)
    SIMULATION_PROGRESS_DELAY_SECONDS = env_int("SIMULATION_PROGRESS_DELAY_SECONDS", 8)
    SIMULATION_DRIVER_RESPONSE_COUNT = env_int("SIMULATION_DRIVER_RESPONSE_COUNT", 3)

    # --- Webhook delivery ------------------------------------------------------
    WEBHOOK_ENABLED = env_flag("WEBHOOK_ENABLED", True)
    WEBHOOK_TIMEOUT_SECONDS = env_float("WEBHOOK_TIMEOUT_SECONDS", "10")
    WEBHOOK_MAX_ATTEMPTS = env_int("WEBHOOK_MAX_ATTEMPTS", 8)
    WEBHOOK_RETRY_BASE_SECONDS = env_int("WEBHOOK_RETRY_BASE_SECONDS", 60)
    WEBHOOK_RETRY_MAX_SECONDS = env_int("WEBHOOK_RETRY_MAX_SECONDS", 3600)
    WEBHOOK_DEADLINE_HOURS = env_int("WEBHOOK_DEADLINE_HOURS", 72)
    WEBHOOK_SECRET_OVERLAP_SECONDS = env_int("WEBHOOK_SECRET_OVERLAP_SECONDS", 3600)
    WEBHOOK_SECRET_ENCRYPTION_KEY = os.getenv("WEBHOOK_SECRET_ENCRYPTION_KEY", "")
    # Delivery targets are validated as public HTTPS endpoints. This escape
    # hatch exists only for a local integration harness and must not be enabled
    # in a live deployment.
    WEBHOOK_ALLOW_PRIVATE_TARGETS = env_flag("WEBHOOK_ALLOW_PRIVATE_TARGETS", False)

    # --- Retention -------------------------------------------------------------
    # Windows are named after the retention policies they drive. They are the
    # deployment's approved retention schedule; changing one changes what the
    # service is permitted to keep.
    RETENTION_ENABLED = env_flag("RETENTION_ENABLED", True)
    RETENTION_RUN_INTERVAL_SECONDS = env_int("RETENTION_RUN_INTERVAL_SECONDS", 3600)
    RETENTION_GUEST_ACTIONS_DAYS = env_int("RETENTION_GUEST_ACTIONS_DAYS", 7)
    RETENTION_IDEMPOTENCY_RECORDS_DAYS = env_int("RETENTION_IDEMPOTENCY_RECORDS_DAYS", 30)
    RETENTION_REQUEST_OBSERVATIONS_DAYS = env_int("RETENTION_REQUEST_OBSERVATIONS_DAYS", 30)
    RETENTION_RIDE_LOCATION_UPDATES_DAYS = env_int("RETENTION_RIDE_LOCATION_UPDATES_DAYS", 90)
    RETENTION_EVENT_SNAPSHOTS_DAYS = env_int("RETENTION_EVENT_SNAPSHOTS_DAYS", 365)
    RETENTION_API_CREDENTIALS_DAYS = env_int("RETENTION_API_CREDENTIALS_DAYS", 30)

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any] | None = None) -> dict[str, Any]:
        settings = {
            key: value
            for key, value in vars(cls).items()
            if key.isupper() and not key.startswith("_")
        }
        if values:
            settings.update(values)
        settings["DATABASE_URL"] = normalize_database_url(settings["DATABASE_URL"])
        return settings


class ConfigurationError(RuntimeError):
    """Raised when a deployment configuration cannot start the service safely."""


def current_config() -> dict:
    """The configuration of the running application.

    The worker and the dispatch engine both need it, and neither of them
    should import the other. Outside an application context the defaults are
    used, so the worker is not dependent on being called from a request.
    """
    from flask import current_app, has_app_context

    if has_app_context():
        return dict(current_app.config)
    return Config.from_mapping()


def _check_redis_url(url: str) -> None:
    """Explain a malformed REDIS_URL in words, without echoing it: the value
    usually carries a password."""
    if url.startswith(("redis://", "rediss://", "unix://")):
        return
    stripped = url.strip().strip("\"'")
    if stripped.startswith(("redis://", "rediss://")):
        hint = "it has surrounding spaces or quotes; remove them."
    elif "redis-cli" in url:
        hint = "it is a redis-cli command; use only the URL after -u."
    elif url.startswith(("https://", "http://")):
        hint = (
            "it is an HTTP URL, which is Upstash's REST URL. Use the Redis (TCP) URL "
            "instead: rediss://default:<password>@<endpoint>.upstash.io:6379."
        )
    elif not url:
        hint = "it is empty."
    else:
        hint = "it does not start with redis:// or rediss://."
    raise ConfigurationError(f"REDIS_URL is not a Redis connection URL: {hint}")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ConfigurationError(message)


def _decode_key(value: str, name: str) -> bytes:
    try:
        decoded = base64.urlsafe_b64decode(value.encode())
    except (ValueError, TypeError) as error:
        raise ConfigurationError(f"{name} must be URL-safe base64.") from error
    _require(len(decoded) == 32, f"{name} must decode to exactly 32 bytes.")
    return decoded


def validate_configuration(settings: Mapping[str, Any]) -> None:
    """Fail closed when a deployment cannot serve traffic safely.

    The live environment is validated strictly: a deployment that is missing a
    secret, or that is pointed at an unencrypted destination, is refused at
    startup instead of degrading into fabricated success at request time. The
    test environment is a development convenience and is not validated as a
    deployment.
    """
    environment = str(settings.get("ENVIRONMENT", "test"))
    if environment not in {"test", "live"}:
        raise ConfigurationError("APP_ENVIRONMENT must be 'test' or 'live'.")
    if not settings.get("REDIS_CLIENT"):
        _check_redis_url(str(settings.get("REDIS_URL", "")))
    if environment != "live":
        return

    database_url = str(settings.get("DATABASE_URL", ""))
    _require(bool(database_url), "DATABASE_URL must be configured.")
    _require(
        database_url.startswith("postgresql+psycopg://"),
        "The live environment requires a PostgreSQL DATABASE_URL.",
    )

    _require(bool(settings.get("REDIS_URL")), "REDIS_URL must be configured.")

    pepper = str(settings.get("CREDENTIAL_PEPPER", ""))
    _require(bool(pepper), "CREDENTIAL_PEPPER must be configured.")
    _require(
        len(pepper) >= 32,
        "CREDENTIAL_PEPPER must be at least 32 characters in the live environment.",
    )

    encryption_key = str(settings.get("GUEST_TOKEN_ENCRYPTION_KEY", ""))
    _require(bool(encryption_key), "GUEST_TOKEN_ENCRYPTION_KEY must be configured.")
    _decode_key(encryption_key, "GUEST_TOKEN_ENCRYPTION_KEY")

    _require(bool(settings.get("METRICS_TOKEN")), "METRICS_TOKEN must be configured.")

    _require(
        int(settings.get("SIMULATION_DISPATCH_DELAY_SECONDS", 6)) >= 0,
        "SIMULATION_DISPATCH_DELAY_SECONDS must not be negative.",
    )
    _require(
        int(settings.get("SIMULATION_DRIVER_RESPONSE_COUNT", 3)) > 0,
        "SIMULATION_DRIVER_RESPONSE_COUNT must be greater than zero.",
    )

    if settings.get("WEBHOOK_ENABLED"):
        webhook_key = str(settings.get("WEBHOOK_SECRET_ENCRYPTION_KEY", ""))
        _require(bool(webhook_key), "WEBHOOK_SECRET_ENCRYPTION_KEY must be configured when webhooks are enabled.")
        _decode_key(webhook_key, "WEBHOOK_SECRET_ENCRYPTION_KEY")
        _require(
            int(settings.get("WEBHOOK_MAX_ATTEMPTS", 8)) > 0,
            "WEBHOOK_MAX_ATTEMPTS must be greater than zero.",
        )
        _require(
            not bool(settings.get("WEBHOOK_ALLOW_PRIVATE_TARGETS", False)),
            "WEBHOOK_ALLOW_PRIVATE_TARGETS must be disabled in the live environment.",
        )

    if settings.get("RETENTION_ENABLED"):
        for policy in (
            "RETENTION_GUEST_ACTIONS_DAYS",
            "RETENTION_IDEMPOTENCY_RECORDS_DAYS",
            "RETENTION_REQUEST_OBSERVATIONS_DAYS",
            "RETENTION_RIDE_LOCATION_UPDATES_DAYS",
            "RETENTION_EVENT_SNAPSHOTS_DAYS",
        ):
            _require(
                int(settings.get(policy, 0)) > 0,
                f"{policy} must be greater than zero when retention is enabled.",
            )
