"""Retention and deletion of personal and operational data.

Retention is applied by a privileged job, not by request handlers. Every run
writes an audit record naming the policy, the window, and the number of rows
affected, so a deletion can always be explained.

The rules applied here:

* device-reported location observations are deleted after the location
  retention window - they are the most sensitive operational data held;
* expired guest action capabilities are deleted together with their encrypted
  tokens and digests;
* expired idempotency records are deleted, which removes the stored copy of
  the original response;
* request observations are deleted after the metrics window plus the
  retention window;
* event envelopes are kept, but their snapshots are redacted once the event
  retention window passes. The envelope holds no personal data; the snapshot
  holds a ride projection.

Deletion never cascades into ride, delivery, transition, or webhook history.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Mapping

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from indrive.db import (
    ApiCredential,
    Event,
    GuestAction,
    IdempotencyRecord,
    RequestObservation,
    RideLocationUpdate,
    RetentionAuditRecord,
    utcnow,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetentionResult:
    policy: str
    resource_type: str
    action: str
    retention_days: int
    affected_rows: int


def _cutoff(days: int) -> datetime:
    return utcnow() - timedelta(days=max(0, days))


def purge_guest_actions(session: Session, *, environment: str, retention_days: int) -> RetentionResult:
    cutoff = _cutoff(retention_days)
    result = session.execute(
        delete(GuestAction).where(
            GuestAction.environment == environment,
            GuestAction.expires_at < cutoff,
        )
    )
    return RetentionResult(
        policy="guest_actions",
        resource_type="guest_actions",
        action="purge",
        retention_days=retention_days,
        affected_rows=int(result.rowcount or 0),
    )


def purge_idempotency_records(session: Session, *, environment: str, retention_days: int) -> RetentionResult:
    cutoff = _cutoff(retention_days)
    result = session.execute(
        delete(IdempotencyRecord).where(
            IdempotencyRecord.environment == environment,
            IdempotencyRecord.expires_at < cutoff,
        )
    )
    return RetentionResult(
        policy="idempotency_records",
        resource_type="idempotency_records",
        action="purge",
        retention_days=retention_days,
        affected_rows=int(result.rowcount or 0),
    )


def purge_request_observations(session: Session, *, environment: str, retention_days: int) -> RetentionResult:
    cutoff = _cutoff(retention_days)
    result = session.execute(
        delete(RequestObservation).where(
            RequestObservation.environment == environment,
            RequestObservation.occurred_at < cutoff,
        )
    )
    return RetentionResult(
        policy="request_observations",
        resource_type="request_observations",
        action="purge",
        retention_days=retention_days,
        affected_rows=int(result.rowcount or 0),
    )


def purge_location_updates(session: Session, *, environment: str, retention_days: int) -> RetentionResult:
    cutoff = _cutoff(retention_days)
    result = session.execute(
        delete(RideLocationUpdate).where(
            RideLocationUpdate.environment == environment,
            RideLocationUpdate.observed_at < cutoff,
        )
    )
    return RetentionResult(
        policy="ride_location_updates",
        resource_type="ride_location_updates",
        action="purge",
        retention_days=retention_days,
        affected_rows=int(result.rowcount or 0),
    )


def redact_event_snapshots(session: Session, *, environment: str, retention_days: int) -> RetentionResult:
    cutoff = _cutoff(retention_days)
    rows = session.scalars(
        select(Event).where(
            Event.environment == environment,
            Event.created_at < cutoff,
        )
    ).all()
    affected = 0
    for row in rows:
        if not row.data and row.body_bytes is None:
            continue
        # The envelope is kept for audit; only the snapshot and the signed
        # wire bytes are removed.
        row.data = {}
        row.body_bytes = None
        affected += 1
    return RetentionResult(
        policy="event_snapshots",
        resource_type="events",
        action="redact",
        retention_days=retention_days,
        affected_rows=affected,
    )


def purge_expired_credentials(session: Session, *, environment: str, retention_days: int) -> RetentionResult:
    cutoff = _cutoff(retention_days)
    result = session.execute(
        delete(ApiCredential).where(
            ApiCredential.environment == environment,
            ApiCredential.status == "revoked",
            ApiCredential.expires_at.is_not(None),
            ApiCredential.expires_at < cutoff,
        )
    )
    return RetentionResult(
        policy="api_credentials",
        resource_type="api_credentials",
        action="purge",
        retention_days=retention_days,
        affected_rows=int(result.rowcount or 0),
    )


POLICIES = (
    ("guest_actions", purge_guest_actions),
    ("idempotency_records", purge_idempotency_records),
    ("request_observations", purge_request_observations),
    ("ride_location_updates", purge_location_updates),
    ("event_snapshots", redact_event_snapshots),
    ("api_credentials", purge_expired_credentials),
)


def run_retention(
    session: Session,
    config: Mapping[str, Any],
    *,
    environment: str,
) -> list[RetentionResult]:
    """Apply every retention policy for one environment and audit the result."""
    run_id = secrets.token_hex(8)
    results: list[RetentionResult] = []
    for policy_name, handler in POLICIES:
        retention_days = int(config.get(f"RETENTION_{policy_name.upper()}_DAYS", 0) or 0)
        if retention_days <= 0:
            continue
        result = handler(session, environment=environment, retention_days=retention_days)
        results.append(result)
        session.add(
            RetentionAuditRecord(
                run_id=run_id,
                resource_type=result.resource_type,
                environment=environment,
                policy=result.policy,
                retention_days=result.retention_days,
                affected_rows=result.affected_rows,
                action=result.action,
                occurred_at=utcnow(),
            )
        )
    return results


def retention_summary(session: Session, *, environment: str) -> list[dict[str, Any]]:
    """Read the audit trail for one environment."""
    rows = session.execute(
        RetentionAuditRecord.__table__.select()
        .where(RetentionAuditRecord.environment == environment)
        .order_by(RetentionAuditRecord.occurred_at.desc())
        .limit(50)
    ).mappings().all()
    return [
        {
            "run_id": row["run_id"],
            "policy": row["policy"],
            "resource_type": row["resource_type"],
            "action": row["action"],
            "retention_days": row["retention_days"],
            "affected_rows": row["affected_rows"],
            "occurred_at": row["occurred_at"].isoformat() if row["occurred_at"] else None,
        }
        for row in rows
    ]
