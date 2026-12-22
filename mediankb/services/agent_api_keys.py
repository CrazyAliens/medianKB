"""Per-agent API keys used by other applications to call an agent over HTTP.

The key is encrypted at rest with the same credential cipher as model API keys.
Only a short hint is stored in clear text; the console's api-access endpoint
decrypts and returns the key so the operator can copy it into another app.
"""

from __future__ import annotations

import secrets
from pathlib import Path

from ..models import StudioApp
from .credentials import _secret, decrypt, encrypt

API_KEY_PREFIX = "mkb_"


def generate_api_key() -> str:
    return API_KEY_PREFIX + secrets.token_urlsafe(24)


def store_api_key(app: StudioApp, key_path: Path | None = None) -> str:
    """Generate a fresh key (rotating any old one) and encrypt it on the row."""
    key = generate_api_key()
    app.api_key_cipher = encrypt(key, _secret(key_path))
    app.api_key_hint = f"{key[:6]}…{key[-4:]}"
    return key


def read_api_key(app: StudioApp, key_path: Path | None = None) -> str | None:
    if not app.api_key_cipher:
        return None
    try:
        return decrypt(app.api_key_cipher, _secret(key_path))
    except Exception:
        return None


def clear_api_key(app: StudioApp) -> None:
    app.api_key_cipher = None
    app.api_key_hint = ""
