"""FastAPI application entrypoint and router registration."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.config import get_settings
from backend.app.db import dispose_db, init_db
from backend.app.middleware import ObservabilityMiddleware, metrics_registry
from backend.app.routes.auth import router as auth_router
from backend.app.routes.clinical_trials import router as clinical_trials_router
from backend.app.routes.documents import router as documents_router
from backend.app.routes.health import router as health_router
from backend.app.routes.patients import router as patients_router
from backend.app.routes.runs import router as runs_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Initialize lightweight storage and DB tables; never load heavy ML models here."""
    settings = get_settings()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    await init_db(settings)
    yield
    await dispose_db()


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=(
            "Multimodal Healthcare Intelligence & Agentic AI Platform "
            "(educational/research prototype using synthetic data)."
        ),
        lifespan=lifespan,
    )
    app.add_middleware(ObservabilityMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=settings.cors_origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(patients_router)
    app.include_router(documents_router)
    app.include_router(runs_router)
    app.include_router(clinical_trials_router)

    @app.get("/api/v1/metrics", tags=["observability"])
    async def get_metrics() -> dict:
        """Return safe route latencies and process memory without sensitive payloads."""
        return metrics_registry.snapshot()

    return app


app = create_app()
