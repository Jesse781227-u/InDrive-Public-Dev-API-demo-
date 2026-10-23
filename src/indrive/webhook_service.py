"""Webhook configuration, event fan-out, and delivery execution.

The durable records are the source of truth. An event is committed with its
endpoint delivery rows in one transaction; the worker then claims a due
delivery, performs one bounded request, and records an immutable attempt. A
delivery that exhausts its attempts is dead-lettered and stays inspectable
until an operator replays it.

The worker never holds a database lock while waiting on a remote host. A
delivery is claimed in one transaction, the request is performed outside any
transaction, and the outcome is recorded in a second transaction.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import current_app
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from indrive.crypto import decrypt_webhook_secret, encrypt_webhook_secret
from indrive.db import (
    Event,
    WebhookDelivery,
    WebhookDeliveryAttempt,
    WebhookEndpoint,
    WebhookSecretVersion,
)
from indrive.errors import ApiError
from indrive.events import canonical_bytes, envelope_for_row
from indrive.http import TransportError, request
from indrive.repository import new_public_id
from indrive.webhooks import (
    generate_signing_secret,
    retry_delay_seconds,
    signature_header,
    signature_timestamp,
    validate_endpoint_url,
)

logger = logging.getLogger(__name__)

WILDCARD = "*"


def now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    """Normalise a timestamp that may have lost its offset in storage."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _matches(event_types: list[Any], event_type: str) -> bool:
    if not event_types:
        return False
    for candidate in event_types:
        if candidate == WILDCARD or candidate == event_type:
            return True
        # "ride.*" subscribes to every ride event.
        if isinstance(candidate, str) and candidate.endswith(".*"):
            if event_type.startswith(candidate[:-1]):
                return True
    return False


def create_endpoint(
    session: Session,
    *,
    application_id: Any,
    environment: str,
    url: str,
    description: str | None,
    event_types: list[str],
) -> tuple[WebhookEndpoint, str]:
    """Register a webhook endpoint and return it with its one-time secret."""
    normalized_url = validate_endpoint_url(
        url,
        allow_private_targets=bool(current_app.config.get("WEBHOOK_ALLOW_PRIVATE_TARGETS", False)),
    )
    endpoint = WebhookEndpoint(
        public_id=new_public_id("whk"),
        application_id=application_id,
        environment=environment,
        url=normalized_url,
        description=description,
        event_types=list(event_types),
        enabled=True,
    )
    session.add(endpoint)
    session.flush()
    secret = generate_signing_secret()
    version = WebhookSecretVersion(
        endpoint_id=endpoint.id,
        application_id=application_id,
        environment=environment,
        version=1,
        secret_ciphertext=encrypt_webhook_secret(secret),
    )
    session.add(version)
    session.flush()
    return endpoint, secret


def rotate_secret(
    session: Session,
    *,
    endpoint: WebhookEndpoint,
) -> tuple[WebhookSecretVersion, str]:
    """Create a new secret version, keeping the previous one valid for an overlap."""
    overlap = int(current_app.config.get("WEBHOOK_SECRET_OVERLAP_SECONDS", 3600))
    current = session.scalar(
        select(WebhookSecretVersion)
        .where(
            WebhookSecretVersion.endpoint_id == endpoint.id,
            WebhookSecretVersion.revoked_at.is_(None),
        )
        .order_by(WebhookSecretVersion.version.desc())
        .limit(1)
    )
    next_version = (current.version + 1) if current is not None else 1
    if current is not None and current.accept_until is None:
        current.accept_until = now() + timedelta(seconds=overlap)
    secret = generate_signing_secret()
    version = WebhookSecretVersion(
        endpoint_id=endpoint.id,
        application_id=endpoint.application_id,
        environment=endpoint.environment,
        version=next_version,
        secret_ciphertext=encrypt_webhook_secret(secret),
    )
    session.add(version)
    session.flush()
    return version, secret


def current_secret_version(session: Session, endpoint_id: Any) -> WebhookSecretVersion | None:
    """Return the secret version that should sign the next delivery."""
    version = session.scalar(
        select(WebhookSecretVersion)
        .where(
            WebhookSecretVersion.endpoint_id == endpoint_id,
            WebhookSecretVersion.revoked_at.is_(None),
        )
        .order_by(WebhookSecretVersion.version.desc())
        .limit(1)
    )
    if version is None:
        return None
    return version


def fan_out(session: Session, event: Event) -> list[WebhookDelivery]:
    """Create delivery rows for every enabled endpoint subscribed to the event.

    This runs inside the event's own transaction so a delivery intent can
    never be lost when the state change commits.
    """
    endpoints = session.scalars(
        select(WebhookEndpoint).where(
            WebhookEndpoint.application_id == event.application_id,
            WebhookEndpoint.environment == event.environment,
            WebhookEndpoint.enabled.is_(True),
        )
    ).all()
    if not endpoints:
        return []
    deadline_hours = int(current_app.config.get("WEBHOOK_DEADLINE_HOURS", 72))
    timestamp = now()
    deliveries: list[WebhookDelivery] = []
    for endpoint in endpoints:
        if not _matches(list(endpoint.event_types or []), event.event_type):
            continue
        version = current_secret_version(session, endpoint.id)
        delivery = WebhookDelivery(
            public_id=new_public_id("whd"),
            endpoint_id=endpoint.id,
            event_id=event.id,
            application_id=event.application_id,
            environment=event.environment,
            resource_id=event.resource_id,
            sequence=event.sequence,
            status="pending",
            next_attempt_at=timestamp,
            deadline_at=timestamp + timedelta(hours=deadline_hours),
            secret_version=version.version if version is not None else 1,
        )
        session.add(delivery)
        deliveries.append(delivery)
    return deliveries


def delivery_body(event: Event) -> bytes:
    """Return the exact bytes delivered for an event."""
    if event.body_bytes:
        return event.body_bytes
    return canonical_bytes(envelope_for_row(event))


@dataclass(frozen=True)
class AttemptPlan:
    """Everything needed to perform one delivery, prepared under a lock."""

    delivery_id: Any
    attempt_id: Any
    url: str
    body: bytes
    headers: dict[str, str]
    attempt_number: int
    secret_version: int


@dataclass(frozen=True)
class AttemptResult:
    outcome: str
    http_status: int | None = None
    error_code: str | None = None
    excerpt: str | None = None
    duration_ms: int | None = None


def claim_due_delivery(session: Session) -> WebhookDelivery | None:
    """Claim one due delivery, honouring per-endpoint resource ordering."""
    timestamp = now()
    delivery = session.scalar(
        select(WebhookDelivery)
        .where(
            WebhookDelivery.status == "pending",
            WebhookDelivery.next_attempt_at <= timestamp,
        )
        .order_by(WebhookDelivery.next_attempt_at, WebhookDelivery.id)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if delivery is None:
        return None
    blocked = session.scalar(
        select(func.count(WebhookDelivery.id)).where(
            WebhookDelivery.endpoint_id == delivery.endpoint_id,
            WebhookDelivery.resource_id == delivery.resource_id,
            WebhookDelivery.sequence < delivery.sequence,
            WebhookDelivery.status.in_(("pending", "in_progress")),
        )
    )
    if blocked:
        # An earlier sequence for the same endpoint and resource has not been
        # delivered or dead-lettered yet. Hold this delivery rather than
        # delivering events out of order.
        delivery.next_attempt_at = timestamp + timedelta(seconds=5)
        return None
    delivery.status = "in_progress"
    delivery.lease_expires_at = timestamp + timedelta(seconds=30)
    delivery.attempt_count += 1
    delivery.first_attempt_at = delivery.first_attempt_at or timestamp
    delivery.last_attempt_at = timestamp
    return delivery


def prepare_attempt(session: Session, delivery: WebhookDelivery) -> AttemptPlan | None:
    """Prepare one delivery attempt.

    Runs inside the claim transaction so the attempt row and the signed
    request are consistent. The outbound request itself happens afterwards,
    outside any database transaction, so no row lock is held while waiting on
    a remote host.
    """
    endpoint = session.get(WebhookEndpoint, delivery.endpoint_id)
    event = session.get(Event, delivery.event_id)
    if endpoint is None or event is None:
        delivery.status = "dead_lettered"
        delivery.dead_lettered_at = now()
        delivery.last_error_code = "delivery_target_missing"
        delivery.lease_expires_at = None
        return None

    version = current_secret_version(session, endpoint.id)
    if version is None:
        delivery.status = "dead_lettered"
        delivery.dead_lettered_at = now()
        delivery.last_error_code = "signing_secret_missing"
        delivery.lease_expires_at = None
        return None

    body = delivery_body(event)
    timestamp = signature_timestamp()
    secret = decrypt_webhook_secret(version.secret_ciphertext)
    signature = signature_header(timestamp, body, secret)
    delivery.secret_version = version.version

    attempt_number = delivery.attempt_count
    attempt = WebhookDeliveryAttempt(
        delivery_id=delivery.id,
        application_id=delivery.application_id,
        environment=delivery.environment,
        attempt_number=attempt_number,
        started_at=now(),
        outcome="in_progress",
        secret_version=version.version,
    )
    session.add(attempt)
    session.flush()

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "indrive-webhook/1",
        "X-inDrive-Event-Id": event.public_id,
        "X-inDrive-Event-Type": event.event_type,
        "X-inDrive-Signature": signature,
        "X-inDrive-Signature-Timestamp": timestamp,
        "X-inDrive-Signature-Version": str(version.version),
        "X-inDrive-Delivery-Id": delivery.public_id,
        "X-inDrive-Attempt": str(attempt_number),
    }
    return AttemptPlan(
        delivery_id=delivery.id,
        attempt_id=attempt.id,
        url=endpoint.url,
        body=body,
        headers=headers,
        attempt_number=attempt_number,
        secret_version=version.version,
    )


def perform_attempt(plan: AttemptPlan) -> AttemptResult:
    """Perform the outbound request. This performs no database work.

    The endpoint URL is re-validated before every attempt, which rejects a
    hostname that has since been re-pointed at a private address. A residual
    time-of-check-to-time-of-use gap remains between validation and the
    socket connect; deployments concerned about DNS rebinding should enforce
    an outbound network policy (egress allow-list) in addition to this check.
    """
    started = now()
    allow_private = bool(current_app.config.get("WEBHOOK_ALLOW_PRIVATE_TARGETS", False))
    try:
        validate_endpoint_url(plan.url, allow_private_targets=allow_private)
    except ApiError as error:
        return AttemptResult(
            outcome="http_error",
            error_code="target_rejected",
            excerpt=error.message[:256],
            duration_ms=int((now() - started).total_seconds() * 1000),
        )
    try:
        response = request(
            plan.url,
            method="POST",
            headers=plan.headers,
            body=plan.body,
            timeout_seconds=float(current_app.config.get("WEBHOOK_TIMEOUT_SECONDS", 10)),
            verify_tls=True,
        )
    except TransportError as error:
        timed_out = "timed out" in str(error)
        return AttemptResult(
            outcome="timeout" if timed_out else "connection_error",
            error_code="timeout" if timed_out else "connection_error",
            duration_ms=int((now() - started).total_seconds() * 1000),
        )
    except Exception:  # pragma: no cover - defensive; recorded as a failed attempt
        logger.exception("Webhook delivery raised an unexpected error")
        return AttemptResult(
            outcome="connection_error",
            error_code="internal_error",
            duration_ms=int((now() - started).total_seconds() * 1000),
        )
    duration_ms = int((now() - started).total_seconds() * 1000)
    if 200 <= response.status < 300:
        return AttemptResult(
            outcome="succeeded",
            http_status=response.status,
            excerpt=response.text(256),
            duration_ms=duration_ms,
        )
    return AttemptResult(
        outcome="http_error",
        http_status=response.status,
        error_code=f"http_{response.status}",
        excerpt=response.text(256),
        duration_ms=duration_ms,
    )


def complete_attempt(session: Session, plan: AttemptPlan, result: AttemptResult) -> str:
    """Record the attempt outcome and schedule the next attempt."""
    delivery = session.get(WebhookDelivery, plan.delivery_id)
    if delivery is None:
        return "missing"
    attempt = session.get(WebhookDeliveryAttempt, plan.attempt_id)
    if attempt is not None:
        attempt.completed_at = now()
        attempt.outcome = result.outcome
        attempt.http_status = result.http_status
        attempt.duration_ms = result.duration_ms
        attempt.response_excerpt = result.excerpt
        attempt.error_code = result.error_code

    delivery.last_http_status = result.http_status
    delivery.last_error_code = result.error_code
    delivery.response_excerpt = result.excerpt
    delivery.lease_expires_at = None

    if result.outcome == "succeeded":
        delivery.status = "succeeded"
        delivery.succeeded_at = now()
        return delivery.status

    max_attempts = int(current_app.config.get("WEBHOOK_MAX_ATTEMPTS", 8))
    deadline = _as_utc(delivery.deadline_at)
    if delivery.attempt_count >= max_attempts or (deadline is not None and now() >= deadline):
        delivery.status = "dead_lettered"
        delivery.dead_lettered_at = now()
        return delivery.status

    delay = retry_delay_seconds(
        delivery.attempt_count,
        base_seconds=int(current_app.config.get("WEBHOOK_RETRY_BASE_SECONDS", 60)),
        max_seconds=int(current_app.config.get("WEBHOOK_RETRY_MAX_SECONDS", 3600)),
    )
    delivery.status = "pending"
    delivery.next_attempt_at = now() + timedelta(seconds=delay)
    return delivery.status


def release_expired_leases(session: Session) -> int:
    """Return expired leases to the pending queue."""
    timestamp = now()
    released = session.execute(
        select(WebhookDelivery)
        .where(
            WebhookDelivery.status == "in_progress",
            WebhookDelivery.lease_expires_at.is_not(None),
            WebhookDelivery.lease_expires_at <= timestamp,
        )
    ).scalars().all()
    for delivery in released:
        delivery.status = "pending"
        delivery.lease_expires_at = None
        delivery.next_attempt_at = timestamp
    return len(released)


def queue_replay(session: Session, delivery: WebhookDelivery) -> WebhookDelivery:
    """Queue an operator-requested replay of a finished delivery."""
    if delivery.status not in {"dead_lettered", "succeeded", "cancelled"}:
        raise ApiError(
            409,
            "webhook_delivery_not_replayable",
            "Only a finished delivery can be replayed.",
        )
    delivery.status = "pending"
    delivery.attempt_count = 0
    delivery.dead_lettered_at = None
    delivery.succeeded_at = None
    delivery.next_attempt_at = now()
    delivery.deadline_at = now() + timedelta(
        hours=int(current_app.config.get("WEBHOOK_DEADLINE_HOURS", 72))
    )
    delivery.last_error_code = None
    return delivery
