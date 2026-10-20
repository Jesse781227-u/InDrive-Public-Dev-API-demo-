from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from bolt_sandbox.auth import Principal
from bolt_sandbox.db import (
    Event,
    IdempotencyRecord,
    OutboxJob,
    RideEstimate,
    DeliveryQuote,
)
from bolt_sandbox.errors import ApiError


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def new_public_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(18)}"


def canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def claim_idempotency(
    session: Session,
    principal: Principal,
    route: str,
    key: str | None,
    payload: dict[str, Any],
) -> tuple[IdempotencyRecord, bool]:
    if not key or len(key) > 200 or not key.isascii() or any(ord(c) < 33 for c in key):
        raise ApiError(400, "idempotency_key_required", "Provide a valid Idempotency-Key header.")
    body_hash = canonical_hash(payload)
    query = select(IdempotencyRecord).where(
        IdempotencyRecord.application_id == principal.application_id,
        IdempotencyRecord.environment == principal.environment,
        IdempotencyRecord.route == route,
        IdempotencyRecord.key == key,
    )
    existing = session.scalar(query.with_for_update())
    if existing is not None:
        expiry = existing.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry > now_utc():
            return _replay_or_conflict(existing, body_hash), False
        session.delete(existing)
        session.flush()

    record = IdempotencyRecord(
        application_id=principal.application_id,
        environment=principal.environment,
        route=route,
        key=key,
        request_hash=body_hash,
        expires_at=now_utc() + timedelta(days=1),
    )
    try:
        with session.begin_nested():
            session.add(record)
            session.flush()
    except IntegrityError:
        existing = session.scalar(query.with_for_update())
        if existing is None:
            raise
        return _replay_or_conflict(existing, body_hash), False
    return record, True


def _replay_or_conflict(record: IdempotencyRecord, request_hash: str) -> IdempotencyRecord:
    if record.request_hash != request_hash:
        raise ApiError(409, "idempotency_key_reused", "Use a new key for a different request.")
    if record.response_body is None:
        raise ApiError(409, "request_in_progress", "A request with this key is still in progress.")
    return record


def complete_idempotency(
    record: IdempotencyRecord,
    status: int,
    body: dict[str, Any],
    *,
    encrypted_secret_response: bytes | None = None,
) -> None:
    record.response_status = status
    record.response_body = body
    record.response_secret_ciphertext = encrypted_secret_response


def consume_quote(
    session: Session,
    quote_model: type[RideEstimate] | type[DeliveryQuote],
    quote_id: str,
    principal: Principal,
) -> Any:
    quote = session.scalar(
        select(quote_model)
        .where(
            quote_model.public_id == quote_id,
            quote_model.application_id == principal.application_id,
            quote_model.environment == principal.environment,
        )
        .with_for_update()
    )
    if quote is None:
        raise ApiError(404, "resource_not_found", "The requested quote could not be found.", field="quote_id")
    if quote.status != "available":
        raise ApiError(409, "quote_already_consumed", "Create a new quote before retrying this operation.", field="quote_id")
    now = now_utc()
    expires_at = quote.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        raise ApiError(409, "quote_expired", "The quote has expired; request a new quote.", field="quote_id")
    result = session.execute(
        update(quote_model)
        .where(
            quote_model.id == quote.id,
            quote_model.status == "available",
            quote_model.expires_at > now,
        )
        .values(status="consumed", consumed_at=now)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise ApiError(409, "quote_already_consumed", "Create a new quote before retrying this operation.", field="quote_id")
    quote.status = "consumed"
    quote.consumed_at = now
    return quote


def emit_event(
    session: Session,
    *,
    principal: Principal,
    resource_type: str,
    resource_id: str,
    sequence: int,
    event_type: str,
    data: dict[str, Any],
) -> Event:
    from bolt_sandbox.db import utcnow
    from bolt_sandbox.events import canonical_bytes, event_envelope

    created_at = utcnow()
    public_id = new_public_id("evt")
    envelope = event_envelope(
        public_id=public_id,
        event_type=event_type,
        created_at=created_at,
        environment=principal.environment,
        resource_type=resource_type,
        resource_id=resource_id,
        sequence=sequence,
        data=data,
    )
    event = Event(
        public_id=public_id,
        application_id=principal.application_id,
        environment=principal.environment,
        resource_type=resource_type,
        resource_id=resource_id,
        sequence=sequence,
        event_type=event_type,
        api_version=envelope["api_version"],
        data=data,
        body_bytes=canonical_bytes(envelope),
        created_at=created_at,
    )
    session.add(event)
    session.flush()
    _fan_out(session, event)
    return event


def _fan_out(session: Session, event: Event) -> None:
    """Create webhook delivery intents for the event inside its own transaction."""
    from bolt_sandbox.webhook_service import fan_out

    fan_out(session, event)


def schedule_job(
    session: Session,
    *,
    principal: Principal,
    job_type: str,
    payload: dict[str, Any],
    dedupe_key: str,
    run_at: datetime | None = None,
) -> None:
    session.add(
        OutboxJob(
            application_id=principal.application_id,
            environment=principal.environment,
            job_type=job_type,
            payload=payload,
            dedupe_key=dedupe_key,
            run_at=run_at or now_utc(),
        )
    )
