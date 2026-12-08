"""Tests for the reproducible evaluation harness and observability metrics endpoint."""

from httpx import AsyncClient

from backend.app.evaluation.benchmark import run_benchmark


async def test_evaluation_benchmark_produces_measured_metrics():
    report = await run_benchmark()
    assert report["extraction"]["field_f1"] == 1.0
    assert report["extraction"]["exact_match_rate"] == 1.0
    assert report["retrieval_comparison"]["hybrid"]["recall_at_3"] >= 0.8
    assert report["retrieval_comparison"]["bm25"]["recall_at_3"] >= 0.5
    assert report["retrieval_comparison"]["dense"]["recall_at_3"] >= 0.5
    assert report["citations"]["unsupported_claims_count"] == 0
    assert report["process_rss_mb"] > 0


async def test_observability_metrics_and_request_id_headers(client: AsyncClient):
    health = await client.get("/health")
    assert health.status_code == 200
    assert "x-request-id" in health.headers
    assert "x-process-time-ms" in health.headers

    metrics = await client.get("/api/v1/metrics")
    assert metrics.status_code == 200
    data = metrics.json()
    assert "GET /health" in data["routes"]
    assert data["routes"]["GET /health"]["count"] >= 1
