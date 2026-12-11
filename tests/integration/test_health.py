"""Integration tests for the /health endpoint."""

from httpx import AsyncClient

from backend.app.schemas import CLINICAL_DISCLAIMER


async def test_root_endpoint_ok(client: AsyncClient):
    resp = await client.get("/")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["docs"] == "/docs"
    assert data["health"] == "/health"


async def test_health_endpoint_ok(client: AsyncClient):
    resp = await client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["database"] == "ok"
    assert data["model_mode"] == "demo"
    assert data["disclaimer"] == CLINICAL_DISCLAIMER
    assert "secret_key" not in data
