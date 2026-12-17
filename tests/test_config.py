"""Tests for environment-based application settings."""

from pathlib import Path

import pytest

import backend.config as app_config
from backend.config import DEFAULT_OPENAI_MODEL, get_settings


def test_settings_use_openai_and_default_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Test settings use openai and default model."""
    monkeypatch.setattr(app_config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-value")
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("MAX_PAGES_DEFAULT", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.setenv("BLOCKED_DOMAINS", "")

    settings = get_settings()

    assert settings.openai_model == DEFAULT_OPENAI_MODEL == "gpt-6-luna"
    assert settings.max_pages_default == 50
    assert settings.data_dir == tmp_path / "data"
    assert settings.blocked_domains == ()
    assert "test-key-value" not in repr(settings)


def test_settings_accept_custom_environment_values(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Test settings accept custom environment values."""
    monkeypatch.setattr(app_config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-value")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-6-luna")
    monkeypatch.setenv("MAX_PAGES_DEFAULT", "25")
    monkeypatch.setenv("DATA_DIR", "./custom-data")
    monkeypatch.setenv("BLOCKED_DOMAINS", "blocked.example, internal.example")

    settings = get_settings()

    assert settings.openai_model == "gpt-6-luna"
    assert settings.max_pages_default == 25
    assert settings.data_dir == tmp_path / "custom-data"
    assert settings.blocked_domains == ("blocked.example", "internal.example")


@pytest.mark.parametrize("value", ["0", "101", "not-a-number"])
def test_settings_reject_invalid_page_defaults(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str
) -> None:
    """Test settings reject invalid page defaults."""
    monkeypatch.setattr(app_config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("BLOCKED_DOMAINS", "")
    monkeypatch.setenv("MAX_PAGES_DEFAULT", value)

    with pytest.raises(ValueError, match="MAX_PAGES_DEFAULT"):
        get_settings()


def test_crawl_request_uses_configured_page_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Test crawl request uses configured page default."""
    monkeypatch.setattr(app_config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setenv("MAX_PAGES_DEFAULT", "25")
    monkeypatch.setenv("BLOCKED_DOMAINS", "")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-value")

    from backend.schemas import CrawlRequest

    request = CrawlRequest(url="https://example.com", authorization_confirmed=True)
    assert request.max_pages == 25
