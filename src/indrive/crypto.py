from __future__ import annotations

import base64
import hashlib
import hmac
import os
from typing import Any, Mapping

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import current_app

GUEST_TOKEN_KEY = "GUEST_TOKEN_ENCRYPTION_KEY"
WEBHOOK_SECRET_KEY = "WEBHOOK_SECRET_ENCRYPTION_KEY"
CREDENTIAL_PEPPER = "CREDENTIAL_PEPPER"


def _settings(config: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """Resolve the settings source.

    Request handlers pass nothing and read the active application's
    configuration. The durable worker has no request context, so it passes the
    configuration it was started with.
    """
    if config is not None:
        return config
    try:
        return current_app.config
    except RuntimeError:
        return {}


def _encryption_key(name: str, config: Mapping[str, Any] | None = None) -> bytes:
    configured = str(_settings(config).get(name, "") or os.getenv(name, ""))
    if not configured:
        raise RuntimeError(f"{name} must be configured.")
    try:
        key = base64.urlsafe_b64decode(configured.encode())
    except (ValueError, TypeError) as error:
        raise RuntimeError(f"{name} must be URL-safe base64.") from error
    if len(key) != 32:
        raise RuntimeError(f"{name} must decode to 32 bytes.")
    return key


def _encrypt_with(name: str, value: str, config: Mapping[str, Any] | None = None) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(_encryption_key(name, config)).encrypt(nonce, value.encode(), None)


def _decrypt_with(name: str, value: bytes, config: Mapping[str, Any] | None = None) -> str:
    nonce, ciphertext = value[:12], value[12:]
    return AESGCM(_encryption_key(name, config)).decrypt(nonce, ciphertext, None).decode()


def encrypt(value: str, config: Mapping[str, Any] | None = None) -> bytes:
    return _encrypt_with(GUEST_TOKEN_KEY, value, config)


def decrypt(value: bytes, config: Mapping[str, Any] | None = None) -> str:
    return _decrypt_with(GUEST_TOKEN_KEY, value, config)


def encrypt_webhook_secret(value: str, config: Mapping[str, Any] | None = None) -> bytes:
    return _encrypt_with(WEBHOOK_SECRET_KEY, value, config)


def decrypt_webhook_secret(value: bytes, config: Mapping[str, Any] | None = None) -> str:
    return _decrypt_with(WEBHOOK_SECRET_KEY, value, config)


def guest_token_digest(token: str, config: Mapping[str, Any] | None = None) -> bytes:
    pepper = str(_settings(config).get(CREDENTIAL_PEPPER, "") or os.getenv(CREDENTIAL_PEPPER, ""))
    if not pepper:
        raise RuntimeError("CREDENTIAL_PEPPER must be configured.")
    return hmac.new(pepper.encode(), token.encode(), hashlib.sha256).digest()
