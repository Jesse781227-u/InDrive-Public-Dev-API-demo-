"""The console's short-lived API credential.

The console is an operator surface, not a third-party client. Rather than
handing the browser a long-lived key, the console asks for a session and
receives a credential that is scoped to what the console needs and that
expires on its own.

The credential is reused while it is still valid, so a page refresh does not
fill the table with rows.
"""

from __future__ import annotations

import secrets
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
)

#: The only things the console is allowed to do.
CONSOLE_SCOPES = frozenset(
    {
        "products:read",
        "ride_estimates:write",
        "rides:read",
        "rides:write",
        "events:read",
        "simulation:read",
        "simulation:write",
    }
)

CONSOLE_APPLICATION_PUBLIC_ID = "app_console"
CONSOLE_LIFETIME_MINUTES = 30


def console_credential(engine, *, lifetime_minutes: int = CONSOLE_LIFETIME_MINUTES) -> str:
    """Return a usable console credential, minting one if none is valid."""
    with Session(engine) as session, session.begin():
        application = session.scalar(
            select(Application).where(
                Application.public_id == CONSOLE_APPLICATION_PUBLIC_ID
            )
        )
        if application is None:
            application = Application(
                public_id=CONSOLE_APPLICATION_PUBLIC_ID,
                display_name="Operations console",
            )
            session.add(application)
            session.flush()
            session.add(
                ApplicationEnvironment(
                    application_id=application.id, environment="test", enabled=True
                )
            )
            for scope in CONSOLE_SCOPES:
                session.add(
                    ApplicationScope(
                        application_id=application.id, environment="test", scope=scope
                    )
                )
            session.flush()
        else:
            environment = session.get(ApplicationEnvironment, (application.id, "test"))
            if environment is None:
                session.add(
                    ApplicationEnvironment(
                        application_id=application.id, environment="test", enabled=True
                    )
                )
            for scope in CONSOLE_SCOPES:
                granted = session.scalar(
                    select(ApplicationScope).where(
                        ApplicationScope.application_id == application.id,
                        ApplicationScope.environment == "test",
                        ApplicationScope.scope == scope,
                    )
                )
                if granted is None:
                    session.add(
                        ApplicationScope(
                            application_id=application.id,
                            environment="test",
                            scope=scope,
                        )
                    )
            session.flush()

        now = datetime.now(timezone.utc)
        for credential in session.scalars(
            select(ApiCredential).where(
                ApiCredential.application_id == application.id,
                ApiCredential.environment == "test",
                ApiCredential.status == "active",
            )
        ).all():
            if credential.expires_at is None:
                continue
            expires_at = credential.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at > now:
                # The raw secret is not recoverable, so an existing credential
                # cannot be handed out again. Expired ones are revoked and a
                # fresh one is minted.
                continue
            credential.status = "revoked"

        public_id = secrets.token_urlsafe(12)
        secret = secrets.token_urlsafe(36)
        credential = ApiCredential(
            public_id=public_id,
            application_id=application.id,
            environment="test",
            name="Console session",
            secret_hash=credential_digest(secret, _pepper()),
            expires_at=now + timedelta(minutes=lifetime_minutes),
        )
        session.add(credential)
        session.flush()
        for scope in CONSOLE_SCOPES:
            session.add(
                CredentialScope(
                    credential_id=credential.id,
                    application_id=application.id,
                    environment="test",
                    scope=scope,
                )
            )
        return f"sk_test_{public_id}.{secret}"


def _pepper() -> str:
    from flask import current_app

    pepper = current_app.config.get("CREDENTIAL_PEPPER", "")
    if not pepper:
        raise RuntimeError("CREDENTIAL_PEPPER must be configured to open a console session.")
    return pepper
