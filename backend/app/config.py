"""Centralized application settings loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration. All environment-driven settings live here."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "MediSense AI"
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    database_url: str = "sqlite+aiosqlite:///./data/medisense.db"
    secret_key: str = "replace-with-random-secret-key"
    access_token_expire_minutes: int = 60

    upload_dir: Path = Path("./data/uploads")
    cache_dir: Path = Path("./data/cache")
    max_upload_mb: int = 15
    max_pdf_pages: int = 40
    max_image_pixels: int = 25_000_000
    max_audio_mb: int = 20
    max_audio_seconds: int = 600

    model_mode: Literal["demo", "live"] = "demo"
    embedding_backend: Literal["hash", "sentence_transformers"] = "hash"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 128
    vector_backend: Literal["local", "pgvector"] = "local"
    rrf_k: int = 60
    rag_top_k: int = 5
    workflow_concurrency: int = Field(default=3, ge=1, le=16)
    request_timeout_seconds: int = Field(default=30, ge=1, le=300)
    rate_limit_per_minute: int = Field(default=120, ge=1, le=10000)

    llm_provider: str = "none"
    llm_api_key: str = ""
    llm_model: str = ""

    clinical_trials_api_base: str = "https://clinicaltrials.gov/api/v2"
    clinical_trials_mode: Literal["offline_demo", "live"] = "offline_demo"
    trial_candidate_pool_size: int = Field(default=100, ge=5, le=200)
    trial_max_results: int = Field(default=20, ge=1, le=20)
    trial_timeout_seconds: int = Field(default=15, ge=1, le=60)

    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> list[str]:
        if isinstance(v, str):
            raw = v.strip()
            if raw.startswith("["):
                import json

                return [str(x).strip() for x in json.loads(raw)]
            return [item.strip() for item in raw.split(",") if item.strip()]
        return list(v)

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def max_audio_bytes(self) -> int:
        return self.max_audio_mb * 1024 * 1024


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
