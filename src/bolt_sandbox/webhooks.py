"""Webhook endpoint validation, signing, and retry policy.

Three rules govern every webhook this service sends.

* **The target must be a public HTTPS endpoint.** A URL that resolves to a
  private, loopback, link-local, or otherwise non-global address is refused at
  registration *and* re-checked immediately before each delivery, so a name
  that starts pointing at an internal host is caught.
* **The signature covers the exact bytes.** The signature is
  ``HMAC-SHA256(secret, "<timestamp>.<raw body>")`` over the stored body, never
  over a re-serialised copy.
* **A redirect is a failure.** Redirects are not followed, so a signed request
  cannot be relayed to a host the operator did not register.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import socket
from datetime import datetime, timezone
from urllib.parse import urlsplit

from bolt_sandbox.errors import ApiError

_ALLOWED_SCHEMES = {"https"}
_ALLOWED_PORTS = {443}
_SIGNATURE_VERSION = "v1"


class InvalidWebhookTarget(ApiError):
    def __init__(self, message: str, field: str = "url") -> None:
        super().__init__(422, "invalid_webhook_target", message, field=field)


def generate_signing_secret() -> str:
    """Return a fresh 256-bit signing secret."""
    return secrets.token_urlsafe(32)


def validate_endpoint_url(url: str, *, allow_private_targets: bool = False) -> str:
    """Validate and normalise a webhook destination URL.

    Raises :class:`InvalidWebhookTarget` when the URL cannot be used safely.
    """
    if not isinstance(url, str) or not url.strip():
        raise InvalidWebhookTarget("A webhook destination URL is required.")
    candidate = url.strip()
    if len(candidate) > 512:
        raise InvalidWebhookTarget("The webhook destination URL is too long.")

    parts = urlsplit(candidate)
    if parts.scheme.lower() not in _ALLOWED_SCHEMES:
        raise InvalidWebhookTarget(
            "The webhook destination must use HTTPS.",
        )
    if parts.username or parts.password:
        raise InvalidWebhookTarget(
            "The webhook destination must not contain credentials."
        )
    if not parts.hostname:
        raise InvalidWebhookTarget("The webhook destination must include a host.")
    try:
        port = parts.port
    except ValueError as error:
        raise InvalidWebhookTarget("The webhook destination has an invalid port.") from error
    if port is not None and port not in _ALLOWED_PORTS:
        raise InvalidWebhookTarget(
            "The webhook destination must use the standard HTTPS port."
        )
    if parts.fragment:
        raise InvalidWebhookTarget(
            "The webhook destination must not contain a fragment."
        )

    host = parts.hostname
    if allow_private_targets:
        # The operator has explicitly opted out of the address check. The
        # target is still required to be HTTPS with no embedded credentials.
        return candidate
    try:
        resolved = _resolve(host)
    except OSError as error:
        raise InvalidWebhookTarget(
            "The webhook destination host could not be resolved."
        ) from error
    for address in resolved:
        if not _is_public_address(address):
            raise InvalidWebhookTarget(
                "The webhook destination must resolve to a publicly routable address."
            )
    return candidate


def _resolve(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as error:
        raise OSError(str(error)) from error
    addresses = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            addresses.append(str(sockaddr[0]))
    return addresses


def _is_public_address(address: str) -> bool:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    if parsed.is_loopback or parsed.is_private or parsed.is_link_local:
        return False
    if parsed.is_multicast or parsed.is_reserved or parsed.is_unspecified:
        return False
    if getattr(parsed, "is_site_local", False):
        return False
    return parsed.is_global


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """Return the ``<version>.<hex digest>`` signature for a delivery."""
    digest = hmac.new(
        secret.encode("utf-8"),
        timestamp.encode("ascii") + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    return f"{_SIGNATURE_VERSION}={digest}"


def signature_header(timestamp: str, body: bytes, secret: str) -> str:
    return sign(secret, timestamp, body)


def retry_delay_seconds(
    attempt: int,
    *,
    base_seconds: int,
    max_seconds: int,
    jitter_fraction: float = 0.25,
) -> int:
    """Exponential backoff with bounded jitter.

    ``attempt`` is the number of attempts already made, starting at 1.
    """
    exponent = max(0, attempt - 1)
    delay = min(base_seconds * (2 ** exponent), max_seconds)
    if delay <= 0:
        return 0
    # Jitter is derived from a random source so that concurrent deliveries do
    # not retry in lockstep. It only ever reduces the delay.
    spread = int(delay * jitter_fraction)
    if spread <= 0:
        return delay
    return max(1, delay - secrets.randbelow(spread + 1))


def signature_timestamp(now: datetime | None = None) -> str:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
