"""Encrypted-at-rest API credentials supplied from the console.

The provider registry only knows an *environment variable name* (for example
``DEEPSEEK_API_KEY``). A credential saved here transparently overrides that
variable for the lifetime of the process: the LLM / embedding clients call
``CredentialStore.resolve`` on every request, so changing a key in the UI takes
effect immediately without a restart.

Storage rules:

* plaintext is never persisted, logged, or returned by any endpoint;
* ciphertext is XORed with an HMAC-SHA256 keystream and carries an HMAC tag;
* the secret comes from ``MEDIANKB_CREDENTIAL_SECRET`` or a per-install random
  key file under ``data/`` (best-effort chmod 600).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import PROJECT_DIR
from ..models import ProviderCredential

DEFAULT_KEY_PATH = PROJECT_DIR / "data" / ".credential.key"

Resolver = Callable[[str | None], str]


def _secret(key_path: Path | None = None) -> bytes:
    raw = os.environ.get("MEDIANKB_CREDENTIAL_SECRET", "").strip()
    if raw:
        return raw.encode("utf-8")
    path = key_path or DEFAULT_KEY_PATH
    try:
        existing = path.read_bytes().strip()
        if existing:
            return existing
    except OSError:
        pass
    generated = secrets.token_hex(32).encode("ascii")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(generated)
        try:
            path.chmod(0o600)
        except OSError:
            pass
    except OSError:
        # Read-only deployment: still usable for this process, just not durable.
        pass
    return generated


def _keystream(secret: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(hmac.new(secret, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest())
        counter += 1
    return bytes(out[:length])


def encrypt(plain: str, secret: bytes) -> bytes:
    nonce = secrets.token_bytes(16)
    data = plain.encode("utf-8")
    mask = _keystream(secret, nonce, len(data))
    cipher = bytes(a ^ b for a, b in zip(data, mask))
    tag = hmac.new(secret, nonce + cipher, hashlib.sha256).digest()[:16]
    return nonce + tag + cipher


def decrypt(blob: bytes, secret: bytes) -> str:
    if len(blob) < 32:
        raise ValueError("malformed credential blob")
    nonce, tag, cipher = blob[:16], blob[16:32], blob[32:]
    expected = hmac.new(secret, nonce + cipher, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, expected):
        raise ValueError("credential integrity check failed")
    mask = _keystream(secret, nonce, len(cipher))
    return bytes(a ^ b for a, b in zip(cipher, mask)).decode("utf-8")


def mask_key(key: str) -> str:
    """A short, non-reversible hint suitable for display."""
    value = key.strip()
    if len(value) <= 8:
        return "****"
    return f"{value[:2]}***{value[-4:]}"


def upsert(
    session: Session, provider: str, api_key: str, api_key_env: str,
    *, key_path: Path | None = None,
) -> ProviderCredential:
    value = (api_key or "").strip()
    if not value:
        raise ValueError("api_key must not be blank")
    secret = _secret(key_path)
    row = session.scalar(select(ProviderCredential).where(ProviderCredential.provider == provider))
    if row is None:
        row = ProviderCredential(
            provider=provider, api_key_env=api_key_env, cipher=encrypt(value, secret), hint=mask_key(value)
        )
        session.add(row)
    else:
        row.api_key_env = api_key_env
        row.cipher = encrypt(value, secret)
        row.hint = mask_key(value)
    session.commit()
    return row


def remove(session: Session, provider: str) -> bool:
    row = session.scalar(select(ProviderCredential).where(ProviderCredential.provider == provider))
    if row is None:
        return False
    session.delete(row)
    session.commit()
    return True


def get(session: Session, provider: str) -> ProviderCredential | None:
    return session.scalar(select(ProviderCredential).where(ProviderCredential.provider == provider))


def list_all(session: Session) -> list[ProviderCredential]:
    return list(session.scalars(select(ProviderCredential).order_by(ProviderCredential.provider)).all())


class CredentialStore:
    """Bound to the app's session factory; used as a resolver by all clients."""

    def __init__(self, *, key_path: Path | None = None) -> None:
        self.session_factory = None
        self.key_path = key_path

    def bind(self, session_factory) -> None:  # type: ignore[no-untyped-def]
        self.session_factory = session_factory

    def _row_for_env(self, api_key_env: str | None):
        if not api_key_env or self.session_factory is None:
            return None
        try:
            with self.session_factory() as session:
                row = session.scalar(
                    select(ProviderCredential).where(ProviderCredential.api_key_env == api_key_env)
                )
                return row
        except Exception:
            return None

    def resolve(self, api_key_env: str | None) -> str:
        row = self._row_for_env(api_key_env)
        if row is not None:
            try:
                return decrypt(row.cipher, _secret(self.key_path))
            except (ValueError, UnicodeDecodeError):
                return ""
        return os.environ.get(api_key_env or "", "").strip()

    def is_set(self, api_key_env: str | None) -> bool:
        return bool(self.resolve(api_key_env))
