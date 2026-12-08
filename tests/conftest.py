"""Shared pytest fixtures for MediSense AI tests."""

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app.config import Settings, get_settings
from backend.app.db import dispose_db, init_db
from backend.app.main import create_app


@pytest.fixture
async def test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Provide isolated settings backed by temporary SQLite DB and storage directories."""
    db_path = tmp_path / "test.db"
    upload_dir = tmp_path / "uploads"
    cache_dir = tmp_path / "cache"

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("UPLOAD_DIR", upload_dir.as_posix())
    monkeypatch.setenv("CACHE_DIR", cache_dir.as_posix())
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-not-for-prod")
    monkeypatch.setenv("MODEL_MODE", "demo")

    get_settings.cache_clear()
    await dispose_db()
    settings = get_settings()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    await init_db(settings)
    yield settings
    await dispose_db()
    get_settings.cache_clear()


@pytest.fixture
async def client(test_settings: Settings) -> AsyncClient:
    """Provide an async HTTP test client wired to a fresh app instance."""
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
