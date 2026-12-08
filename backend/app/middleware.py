"""Structured observability logging, latency metrics, and sliding-window rate limiting."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from typing import Any
from uuid import uuid4

import numpy as np
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from backend.app.config import get_settings

logger = logging.getLogger("medisense.access")


class MetricsRegistry:
    """Thread-safe in-process stage/route latency & status counter (no PII stored)."""

    def __init__(self, max_samples: int = 500) -> None:
        self._latencies: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=max_samples))
        self._counts: dict[str, int] = defaultdict(int)
        self._errors: dict[str, int] = defaultdict(int)

    def record(self, key: str, duration_ms: float, status_code: int) -> None:
        self._latencies[key].append(duration_ms)
        self._counts[key] += 1
        if status_code >= 400:
            self._errors[key] += 1

    def snapshot(self) -> dict[str, Any]:
        routes: dict[str, Any] = {}
        for key, samples in self._latencies.items():
            arr = list(samples)
            p50 = round(float(np.percentile(arr, 50)), 2) if arr else 0.0
            p95 = round(float(np.percentile(arr, 95)), 2) if arr else 0.0
            routes[key] = {
                "count": self._counts[key],
                "errors": self._errors[key],
                "p50_ms": p50,
                "p95_ms": p95,
            }
        rss_mb: float | None = None
        try:
            import psutil

            rss_mb = round(psutil.Process().memory_info().rss / (1024 * 1024), 2)
        except Exception:
            pass
        return {"routes": routes, "process_rss_mb": rss_mb}


metrics_registry = MetricsRegistry()


class SlidingWindowRateLimiter:
    """Simple per-client sliding-window limiter for API protection."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_key: str, limit: int, window_seconds: float = 60.0) -> bool:
        now = time.monotonic()
        bucket = self._hits[client_key]
        cutoff = now - window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True


rate_limiter = SlidingWindowRateLimiter()


class ObservabilityMiddleware(BaseHTTPMiddleware):
    """Attach X-Request-ID, enforce rate limit, and record non-PII latency metrics."""

    async def dispatch(self, request: Request, call_next) -> Response:
        settings = get_settings()
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        client_ip = request.client.host if request.client else "unknown"

        if settings.app_env != "test" and not rate_limiter.allow(
            client_ip, settings.rate_limit_per_minute
        ):
            return Response(
                content='{"detail":"Rate limit exceeded"}',
                status_code=429,
                media_type="application/json",
                headers={"X-Request-ID": request_id},
            )

        t0 = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

        route_key = f"{request.method} {request.url.path}"
        metrics_registry.record(route_key, elapsed_ms, response.status_code)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Process-Time-Ms"] = str(elapsed_ms)

        logger.info(
            "request_id=%s method=%s path=%s status=%s duration_ms=%s",
            request_id,
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
        )
        return response
