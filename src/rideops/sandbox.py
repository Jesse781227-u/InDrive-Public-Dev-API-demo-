"""Sandbox applications, their keys, and the products they can book.

A sandbox key is what a developer gets from the portal or from the
``create-demo`` command. It only ever reaches the simulation, it is scoped to
the public API a third party would use, and a portal key expires on its own.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from rideops.auth import credential_digest
from rideops.db import (
    ApiCredential,
    Application,
    ApplicationEnvironment,
    ApplicationScope,
    CredentialScope,
    Product,
)

#: What a third-party application may do in the sandbox. The simulation's
#: pace is an operator control, so it is not here.
SANDBOX_SCOPES = frozenset(
    {
        "products:read",
        "ride_estimates:write",
        "delivery_quotes:write",
        "rides:read",
        "rides:write",
        "deliveries:read",
        "deliveries:write",
        "events:read",
        "webhooks:read",
        "webhooks:write",
    }
)


@dataclass(frozen=True)
class SandboxKey:
    application_id: str
    api_key: str
    scopes: tuple[str, ...]
    expires_at: datetime | None


def sandbox_products() -> list[Product]:
    """The ride and delivery products of the Nigerian sandbox, priced in kobo."""
    return [
        Product(
            public_id=f"prd_ride_{secrets.token_urlsafe(8)}",
            environment="test",
            service_type="ride",
            display_name="Ride",
            currency="NGN",
            timezone_name="Africa/Lagos",
            capabilities={
                "booking_modes": ["on_demand", "scheduled", "flexible_date"],
                "stops_supported": True,
                "vehicle_classes": ["economy", "comfort"],
                "fare_table": {
                    # N1,500: the recommended minimum bidding fare.
                    "recommended_minor": 150000,
                    "source": "test_fixture",
                },
                "booking_policy": {
                    "quote_ttl_seconds": 300,
                    "min_schedule_lead_minutes": 30,
                    "max_schedule_days": 90,
                    "dispatch_lead_minutes": 30,
                    "flexible_booking_expiry_hours": 24,
                },
            },
        ),
        Product(
            public_id=f"prd_delivery_{secrets.token_urlsafe(8)}",
            environment="test",
            service_type="delivery",
            display_name="Parcel delivery",
            currency="NGN",
            timezone_name="Africa/Lagos",
            capabilities={
                "package_constraints": {
                    "length": 800,
                    "width": 600,
                    "height": 500,
                    "weight_grams": 20000,
                },
                "fare_table": {
                    # N2,000.
                    "recommended_minor": 200000,
                    "source": "test_fixture",
                },
                "booking_policy": {"quote_ttl_seconds": 300},
            },
        ),
    ]


def ensure_sandbox_products(session: Session) -> None:
    """Create the sandbox products if the test environment has none."""
    existing = set(
        session.scalars(
            select(Product.service_type).where(
                Product.environment == "test", Product.active.is_(True)
            )
        ).all()
    )
    for product in sandbox_products():
        if product.service_type not in existing:
            session.add(product)


def issue_sandbox_key(
    engine,
    *,
    pepper: str,
    display_name: str,
    key_name: str,
    lifetime_days: int | None = None,
) -> SandboxKey:
    """Create a sandbox application and its key. The secret is returned once."""
    if not pepper:
        raise RuntimeError("Set CREDENTIAL_PEPPER before issuing an API key.")
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=lifetime_days) if lifetime_days else None
    with Session(engine) as session, session.begin():
        application = Application(
            public_id=f"app_{secrets.token_urlsafe(12)}", display_name=display_name
        )
        session.add(application)
        session.flush()
        session.add(
            ApplicationEnvironment(
                application_id=application.id, environment="test", enabled=True
            )
        )
        session.add_all(
            ApplicationScope(application_id=application.id, environment="test", scope=scope)
            for scope in SANDBOX_SCOPES
        )
        session.flush()
        secret = secrets.token_urlsafe(36)
        credential = ApiCredential(
            public_id=secrets.token_urlsafe(12),
            application_id=application.id,
            environment="test",
            name=key_name,
            secret_hash=credential_digest(secret, pepper),
            expires_at=expires_at,
        )
        session.add(credential)
        session.flush()
        session.add_all(
            CredentialScope(
                credential_id=credential.id,
                application_id=application.id,
                environment="test",
                scope=scope,
            )
            for scope in SANDBOX_SCOPES
        )
        ensure_sandbox_products(session)
        return SandboxKey(
            application_id=application.public_id,
            api_key=f"sk_test_{credential.public_id}.{secret}",
            scopes=tuple(sorted(SANDBOX_SCOPES)),
            expires_at=expires_at,
        )
