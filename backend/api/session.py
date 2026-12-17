"""Signed, HttpOnly browser sessions used to scope anonymous runs."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time

SESSION_COOKIE_NAME = "rebuild_session"
SESSION_MAX_AGE = 7 * 24 * 60 * 60
_SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,64}$")


def issue_session(secret: str) -> tuple[str, str]:
    session_id = secrets.token_urlsafe(32)
    return session_id, refresh_session(session_id, secret)


def refresh_session(session_id: str, secret: str) -> str:
    issued_at = str(int(time.time()))
    signature = _signature(f"{session_id}.{issued_at}", secret)
    return f"{session_id}.{issued_at}.{signature}"


def read_session(cookie_value: str | None, secret: str) -> str | None:
    if not cookie_value:
        return None
    parts = cookie_value.split(".")
    if len(parts) != 3:
        return None
    session_id, issued_at, signature = parts
    if (
        not _SESSION_ID_PATTERN.fullmatch(session_id)
        or not issued_at.isdigit()
        or len(issued_at) > 12
    ):
        return None
    issued_timestamp = int(issued_at)
    now = int(time.time())
    if issued_timestamp > now + 60 or now - issued_timestamp > SESSION_MAX_AGE:
        return None
    expected = _signature(f"{session_id}.{issued_at}", secret)
    if not hmac.compare_digest(signature, expected):
        return None
    return session_id


def _signature(session_id: str, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), session_id.encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
