"""Unit tests for application settings, CORS parsing, and Render DB URL normalization."""

from backend.app.config import Settings
from backend.app.db import normalize_async_database_url


def test_default_settings_safe_for_demo():
    settings = Settings()
    assert settings.model_mode == "demo"
    assert settings.max_upload_bytes == settings.max_upload_mb * 1024 * 1024
    assert settings.workflow_concurrency >= 1


def test_cors_origins_parses_csv_and_wildcard():
    s1 = Settings(cors_origins="https://app.onrender.com, http://localhost:3000")
    assert s1.cors_origins == ["https://app.onrender.com", "http://localhost:3000"]
    s2 = Settings(cors_origins="*")
    assert s2.cors_origins == ["*"]


def test_render_database_url_normalization():
    assert (
        normalize_async_database_url("postgres://u:p@host:5432/db")
        == "postgresql+asyncpg://u:p@host:5432/db"
    )
    assert (
        normalize_async_database_url("postgresql://u:p@host:5432/db")
        == "postgresql+asyncpg://u:p@host:5432/db"
    )
    assert (
        normalize_async_database_url("sqlite+aiosqlite:///./data/medisense.db")
        == "sqlite+aiosqlite:///./data/medisense.db"
    )
