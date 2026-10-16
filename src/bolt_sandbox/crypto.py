from __future__ import annotations

import base64
import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import current_app


def _encryption_key() -> bytes:
    configured = current_app.config["GUEST_TOKEN_ENCRYPTION_KEY"]
    try:
        key = base64.urlsafe_b64decode(configured.encode())
    except (ValueError, TypeError) as error:
        raise RuntimeError("GUEST_TOKEN_ENCRYPTION_KEY must be URL-safe base64.") from error
    if len(key) != 32:
        raise RuntimeError("GUEST_TOKEN_ENCRYPTION_KEY must decode to 32 bytes.")
    return key


def encrypt(value: str) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(_encryption_key()).encrypt(nonce, value.encode(), None)


def decrypt(value: bytes) -> str:
    nonce, ciphertext = value[:12], value[12:]
    return AESGCM(_encryption_key()).decrypt(nonce, ciphertext, None).decode()


def guest_token_digest(token: str) -> bytes:
    pepper = current_app.config["CREDENTIAL_PEPPER"]
    if not pepper:
        raise RuntimeError("CREDENTIAL_PEPPER must be configured.")
    return hmac.new(pepper.encode(), token.encode(), hashlib.sha256).digest()
