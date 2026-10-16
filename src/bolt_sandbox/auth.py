from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps

from flask import current_app, g, request
from sqlalchemy import select
from sqlalchemy.orm import Session
from redis.exceptions import RedisError

from bolt_sandbox.db import (
    ApiCredential,
    Application,
    ApplicationEnvironment,
    ApplicationScope,
    CredentialScope,
    DriverDeviceCredential,
    Ride,
    RideDriverAssignment,
)
from bolt_sandbox.errors import ApiError

_KEY_PATTERN = re.compile(r"^sk_(test|live)_([A-Za-z0-9_-]{8,64})\.([A-Za-z0-9_-]{32,128})$")
_DEVICE_KEY_PATTERN = re.compile(r"^dd_(test|live)_([A-Za-z0-9_-]{8,64})\.([A-Za-z0-9_-]{32,128})$")


@dataclass(frozen=True)
class Principal:
    application_id: object
    application_public_id: str
    credential_id: object
    environment: str
    scopes: frozenset[str]


@dataclass(frozen=True)
class DriverDevicePrincipal:
    application_id: object
    environment: str
    credential_id: object
    assignment_id: object
    ride_id: object
    scopes: frozenset[str]


def credential_digest(secret: str, pepper: str) -> bytes:
    if not pepper:
        raise RuntimeError("CREDENTIAL_PEPPER must be configured before issuing credentials.")
    return hmac.new(pepper.encode(), secret.encode(), hashlib.sha256).digest()


def authenticate() -> Principal:
    if getattr(g, "principal", None):
        return g.principal

    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        raise ApiError(401, "authentication_required", "Provide a sandbox bearer credential.")
    credential = authorization[7:]
    match = _KEY_PATTERN.fullmatch(credential)
    if match is None:
        raise ApiError(401, "invalid_credential", "The credential is invalid or revoked.")

    environment, public_id, secret = match.groups()
    pepper = current_app.config["CREDENTIAL_PEPPER"]
    if not pepper:
        current_app.logger.error("Credential authentication is not configured")
        raise ApiError(503, "authentication_unavailable", "Authentication is temporarily unavailable.")

    with Session(current_app.extensions["database_engine"]) as session:
        row = session.execute(
            select(ApiCredential, Application)
            .join(Application, Application.id == ApiCredential.application_id)
            .join(
                ApplicationEnvironment,
                (ApplicationEnvironment.application_id == ApiCredential.application_id)
                & (ApplicationEnvironment.environment == ApiCredential.environment),
            )
            .where(
                ApiCredential.public_id == public_id,
                ApiCredential.environment == environment,
                ApiCredential.status == "active",
                Application.status == "active",
                ApplicationEnvironment.enabled.is_(True),
            )
        ).first()
        if row is None:
            raise ApiError(401, "invalid_credential", "The credential is invalid or revoked.")
        stored_credential, application = row
        if stored_credential.expires_at:
            expires_at = stored_credential.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= datetime.now(timezone.utc):
                raise ApiError(401, "invalid_credential", "The credential is invalid or revoked.")
        candidate = credential_digest(secret, pepper)
        if not hmac.compare_digest(stored_credential.secret_hash, candidate):
            raise ApiError(401, "invalid_credential", "The credential is invalid or revoked.")
        scopes = frozenset(
            session.scalars(
                select(CredentialScope.scope)
                .join(
                    ApplicationScope,
                    (ApplicationScope.application_id == CredentialScope.application_id)
                    & (ApplicationScope.environment == CredentialScope.environment)
                    & (ApplicationScope.scope == CredentialScope.scope),
                )
                .where(
                    CredentialScope.credential_id == stored_credential.id,
                    CredentialScope.application_id == stored_credential.application_id,
                    CredentialScope.environment == stored_credential.environment,
                )
            ).all()
        )
        g.principal = Principal(
            stored_credential.application_id,
            application.public_id,
            stored_credential.id,
            environment,
            scopes,
        )
        return g.principal


def require_scope(scope: str):
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            principal = authenticate()
            if scope not in principal.scopes:
                raise ApiError(
                    403,
                    "insufficient_scope",
                    f"The credential does not grant {scope}.",
                    error_type="permission_error",
                )
            enforce_rate_limit(principal)
            g.principal = principal
            return view(*args, **kwargs)

        return wrapped

    return decorate


def authenticate_driver_device() -> DriverDevicePrincipal:
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("DriverDevice "):
        raise ApiError(401, "device_authentication_required", "Provide an authorized driver-device credential.")
    match = _DEVICE_KEY_PATTERN.fullmatch(authorization[len("DriverDevice "):])
    if match is None:
        raise ApiError(401, "invalid_device_credential", "The device credential is invalid or revoked.")
    environment, public_id, secret = match.groups()
    pepper = current_app.config["CREDENTIAL_PEPPER"]
    if not pepper:
        current_app.logger.error("Driver device authentication is not configured")
        raise ApiError(503, "authentication_unavailable", "Authentication is temporarily unavailable.")
    with Session(current_app.extensions["database_engine"]) as session:
        row = session.execute(
            select(DriverDeviceCredential, RideDriverAssignment, Ride, Application)
            .join(
                RideDriverAssignment,
                (RideDriverAssignment.id == DriverDeviceCredential.assignment_id)
                & (RideDriverAssignment.application_id == DriverDeviceCredential.application_id)
                & (RideDriverAssignment.environment == DriverDeviceCredential.environment),
            )
            .join(
                Ride,
                (Ride.id == RideDriverAssignment.ride_id)
                & (Ride.application_id == RideDriverAssignment.application_id)
                & (Ride.environment == RideDriverAssignment.environment),
            )
            .join(Application, Application.id == DriverDeviceCredential.application_id)
            .join(
                ApplicationEnvironment,
                (ApplicationEnvironment.application_id == DriverDeviceCredential.application_id)
                & (ApplicationEnvironment.environment == DriverDeviceCredential.environment),
            )
            .where(
                DriverDeviceCredential.public_id == public_id,
                DriverDeviceCredential.environment == environment,
                DriverDeviceCredential.revoked_at.is_(None),
                Application.status == "active",
                ApplicationEnvironment.enabled.is_(True),
            )
        ).first()
        if row is None:
            raise ApiError(401, "invalid_device_credential", "The device credential is invalid or revoked.")
        credential, assignment, ride, _application = row
        expires_at = credential.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise ApiError(401, "invalid_device_credential", "The device credential is invalid or revoked.")
        if not hmac.compare_digest(
            credential.secret_hash,
            credential_digest(secret, pepper),
        ):
            raise ApiError(401, "invalid_device_credential", "The device credential is invalid or revoked.")
        return DriverDevicePrincipal(
            credential.application_id,
            credential.environment,
            credential.id,
            assignment.id,
            ride.id,
            frozenset({"rides:location:write", "rides:lifecycle:write"}),
        )


def require_device_scope(scope: str):
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            principal = authenticate_driver_device()
            if scope not in principal.scopes:
                raise ApiError(
                    403,
                    "insufficient_scope",
                    f"The device credential does not grant {scope}.",
                    error_type="permission_error",
                )
            enforce_rate_limit(
                Principal(
                    principal.application_id,
                    "",
                    principal.credential_id,
                    principal.environment,
                    principal.scopes,
                )
            )
            g.device_principal = principal
            return view(*args, **kwargs)

        return wrapped

    return decorate


def enforce_rate_limit(principal: Principal) -> None:
    limit = int(current_app.config["RATE_LIMIT_PER_MINUTE"])
    redis = current_app.extensions["redis_client"]
    key = f"api:v1:rate:{principal.application_id}:{principal.environment}:{request.endpoint}"
    script = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], 60) end
return count
"""
    try:
        count = int(redis.eval(script, 1, key))
        if count > limit:
            raise ApiError(
                429,
                "rate_limit_exceeded",
                "The application request limit has been reached.",
                error_type="rate_limit_error",
                retry_after=max(1, int(redis.ttl(key))),
            )
    except RedisError as error:
        current_app.logger.exception("Redis rate-limit check failed")
        raise ApiError(503, "rate_limit_unavailable", "Rate limiting is temporarily unavailable.") from error
