"""Health check endpoint."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends

from backend.app.config import Settings, get_settings
from backend.app.db import check_db_health
from backend.app.schemas import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """Return service liveness and database readiness without secrets."""
    db_ok = await check_db_health(settings)
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        app_name=settings.app_name,
        environment=settings.app_env,
        model_mode=settings.model_mode,
        database="ok" if db_ok else "error",
        timestamp=datetime.now(UTC),
    )
