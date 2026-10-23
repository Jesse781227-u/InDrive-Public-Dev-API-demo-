"""The console's short-lived API credential.

The console is an operator surface, not a third-party client. Rather than
handing the browser a long-lived key, the console asks for a session and
receives a credential that is scoped to what the console needs and that
expires on its own.

Each session mints a fresh credential; previous active console credentials are
revoked so the table does not accumulate rows.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from indrive.auth import credential_digest
from indrive.db import (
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
    """Revoke active console credentials and mint a fresh short-lived one."""
    with Session(engine) as session, session.begin():
        application = session.scalar(
            select(Application).where(
                Application.public_id == CONSOLE_APPLICATION_PUBLIC_ID
            )
        )
        if application is None:
            application = Application(
                public_id=CONSOLE_APPLICATION_PUBLIC_ID,
                display_name="inDrive console",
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

        for credential in session.scalars(
            select(ApiCredential).where(
                ApiCredential.application_id == application.id,
                ApiCredential.environment == "test",
                ApiCredential.status == "active",
            )
        ).all():
            # The plaintext secret of an existing credential cannot be
            # recovered from its hash, so revoke every active credential and
            # mint a fresh one below, including legacy non-expiring records.
            credential.status = "revoked"

        now = datetime.now(timezone.utc)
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
