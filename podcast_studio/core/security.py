"""Security utilities: authentication tokens, password hashing, and path safety."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import base64
from pathlib import Path
from typing import Any

import bcrypt


ALLOWED_DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".markdown", ".html", ".htm", ".csv"}
SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def sanitize_filename(filename: str) -> str:
    """Strip directory components and dangerous characters from an uploaded filename."""
    base = Path(filename).name.strip()
    cleaned = SAFE_NAME_RE.sub("_", base)
    return cleaned.lstrip(".") or "unnamed_file"


def safe_resolve_child(parent: Path, *parts: str) -> Path:
    """Resolve a path inside `parent` and reject path traversal attempts."""
    parent_resolved = parent.resolve()
    candidate = parent_resolved.joinpath(*parts).resolve()
    if candidate != parent_resolved and parent_resolved not in candidate.parents:
        raise ValueError(f"Path traversal rejected: {candidate} is outside {parent_resolved}")
    return candidate


def validate_document_extension(filename: str) -> str:
    """Validate uploaded document file extension against allowlist."""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_DOCUMENT_EXTENSIONS:
        raise ValueError(
            f"Unsupported document type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_DOCUMENT_EXTENSIONS))}"
        )
    return ext


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except Exception:
        return False


def create_session_token(username: str, secret: str, ttl_hours: int = 72) -> str:
    """Create an HMAC-SHA256 signed stateless session token."""
    payload = {"sub": username, "exp": int(time.time()) + ttl_hours * 3600}
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii")
    sig = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(token: str, secret: str) -> dict[str, Any] | None:
    """Verify HMAC signature and expiration of a session token."""
    try:
        b64, sig = token.split(".", 1)
        expected = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None
