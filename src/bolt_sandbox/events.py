"""Event envelope construction.

The envelope is serialised once, at commit time, into the exact bytes that
every consumer receives. Webhook signatures are computed over those stored
bytes, so a signature can never be invalidated by a later re-serialisation
that differs in key order or spacing.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from bolt_sandbox.db import Event

API_VERSION = "v1"


def timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def event_envelope(
    *,
    public_id: str,
    event_type: str,
    created_at: datetime,
    environment: str,
    resource_type: str,
    resource_id: str,
    sequence: int,
    data: dict[str, Any],
    api_version: str = API_VERSION,
) -> dict[str, Any]:
    """Build the public event envelope."""
    return {
        "id": public_id,
        "type": event_type,
        "created_at": timestamp(created_at),
        "api_version": api_version,
        "environment": environment,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "sequence": sequence,
        "data": data,
    }


def envelope_for_row(event: Event) -> dict[str, Any]:
    """Rebuild the envelope for a persisted event."""
    return event_envelope(
        public_id=event.public_id,
        event_type=event.event_type,
        created_at=event.created_at,
        environment=event.environment,
        resource_type=event.resource_type,
        resource_id=event.resource_id,
        sequence=event.sequence,
        data=event.data,
        api_version=event.api_version or API_VERSION,
    )


def canonical_bytes(envelope: dict[str, Any]) -> bytes:
    """Serialise an envelope into its canonical wire form."""
    return json.dumps(
        envelope,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
