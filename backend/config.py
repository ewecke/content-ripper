"""Application settings loaded from the process environment and project .env file."""

import os
import secrets
from dataclasses import dataclass, field
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OPENAI_MODEL = "gpt-6-luna"


@dataclass(frozen=True)
class Settings:
    """Runtime settings; the API key is intentionally excluded from repr output."""

    openai_api_key: str | None = field(repr=False)
    openai_model: str
    max_pages_default: int
    data_dir: Path
    blocked_domains: tuple[str, ...]
    session_secret: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: str | None = field(default=None, repr=False)
    google_redirect_uri: str = "http://localhost:8000/oauth/google/callback"
    frontend_url: str = "http://localhost:5173"


def get_settings() -> Settings:
    """Load settings without logging or otherwise exposing credential values."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)

    raw_max_pages = os.getenv("MAX_PAGES_DEFAULT", "50")
    try:
        max_pages_default = int(raw_max_pages)
    except ValueError as exc:
        raise ValueError("MAX_PAGES_DEFAULT must be an integer from 1 to 100") from exc
    if not 1 <= max_pages_default <= 100:
        raise ValueError("MAX_PAGES_DEFAULT must be an integer from 1 to 100")

    raw_data_dir = Path(os.getenv("DATA_DIR", "./data"))
    data_dir = raw_data_dir if raw_data_dir.is_absolute() else PROJECT_ROOT / raw_data_dir
    blocked_domains = _parse_blocked_domains(os.getenv("BLOCKED_DOMAINS", ""))

    model = os.getenv("OPENAI_MODEL", DEFAULT_OPENAI_MODEL).strip()
    if not model:
        raise ValueError("OPENAI_MODEL must not be empty")

    raw_api_key = os.getenv("OPENAI_API_KEY")
    api_key = raw_api_key.strip() if raw_api_key and raw_api_key.strip() else None
    session_secret = os.getenv("SESSION_SECRET", "").strip() or secrets.token_urlsafe(32)
    if len(session_secret.encode("utf-8")) < 32:
        raise ValueError("SESSION_SECRET must contain at least 32 bytes")
    google_client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip() or None
    google_client_secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip() or None
    google_redirect_uri = (
        os.getenv(
            "GOOGLE_OAUTH_REDIRECT_URI", "http://localhost:8000/oauth/google/callback"
        ).strip()
        or "http://localhost:8000/oauth/google/callback"
    )
    frontend_url = (
        os.getenv("FRONTEND_URL", "http://localhost:5173").strip().rstrip("/")
        or "http://localhost:5173"
    )
    _validate_app_url(
        google_redirect_uri,
        "GOOGLE_OAUTH_REDIRECT_URI",
        expected_path="/oauth/google/callback",
    )
    _validate_app_url(frontend_url, "FRONTEND_URL", expected_path="")

    return Settings(
        openai_api_key=api_key,
        openai_model=model,
        max_pages_default=max_pages_default,
        data_dir=data_dir,
        blocked_domains=blocked_domains,
        session_secret=session_secret,
        google_oauth_client_id=google_client_id,
        google_oauth_client_secret=google_client_secret,
        google_redirect_uri=google_redirect_uri,
        frontend_url=frontend_url,
    )


def _parse_blocked_domains(value: str) -> tuple[str, ...]:
    """Parse configured blocked domains into normalized hostnames."""
    domains: set[str] = set()
    for raw_domain in value.split(","):
        domain = raw_domain.strip().rstrip(".")
        if not domain:
            continue
        try:
            normalized = domain.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError("BLOCKED_DOMAINS contains an invalid hostname") from exc
        labels = normalized.split(".")
        if any(
            not label
            or len(label) > 63
            or not label[0].isalnum()
            or not label[-1].isalnum()
            or any(not (char.isalnum() or char == "-") for char in label)
            for label in labels
        ):
            raise ValueError("BLOCKED_DOMAINS must be a comma-separated list of hostnames")
        domains.add(normalized)
    return tuple(sorted(domains))


def _validate_app_url(value: str, setting_name: str, *, expected_path: str) -> None:
    """Validate that a configured service URL uses an allowed origin."""
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        is_loopback = hostname == "localhost"
        if hostname:
            try:
                is_loopback = is_loopback or ip_address(hostname).is_loopback
            except ValueError:
                pass
        if (
            parts.scheme not in {"http", "https"}
            or not hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or parts.path.rstrip("/") != expected_path.rstrip("/")
            or (parts.scheme == "http" and not is_loopback)
        ):
            raise ValueError
    except ValueError as exc:
        raise ValueError(f"{setting_name} must be an HTTPS URL or a loopback HTTP URL") from exc
