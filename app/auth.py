"""Authentication helpers and workspace settings bootstrap."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from sqlalchemy.orm import Session

from app.models import WorkspaceSettings


def hash_password(password: str, salt: str | None = None) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random salt."""
    salt = salt or secrets.token_hex(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        120_000,
    ).hex()
    return f"{salt}${derived}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2 hash."""
    if "$" not in stored_hash:
        return False
    salt, expected = stored_hash.split("$", 1)
    candidate = hash_password(password, salt=salt).split("$", 1)[1]
    return hmac.compare_digest(candidate, expected)


def generate_api_token() -> str:
    """Generate a URL-safe API token."""
    return f"af_{secrets.token_urlsafe(24)}"


def get_or_create_workspace_settings(db: Session) -> WorkspaceSettings:
    """Return the singleton workspace settings row, creating defaults if missing."""
    ws = db.get(WorkspaceSettings, 1)
    if ws is None:
        ws = WorkspaceSettings(id=1)
        db.add(ws)
        db.commit()
        db.refresh(ws)
    return ws
