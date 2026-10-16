import os
from collections.abc import Mapping
from typing import Any


def _normalize_database_url(url: str) -> str:
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


class Config:
    DATABASE_URL = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://localhost:5432/ride_sandbox",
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
    METRICS_WINDOW_SECONDS = int(os.getenv("METRICS_WINDOW_SECONDS", "3600"))
    TESTING = False

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any] | None = None) -> dict[str, Any]:
        settings = {
            key: value
            for key, value in vars(cls).items()
            if key.isupper() and not key.startswith("_")
        }
        if values:
            settings.update(values)
        settings["DATABASE_URL"] = _normalize_database_url(settings["DATABASE_URL"])
        return settings
