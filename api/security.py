"""
api/security.py

Güvenlik başlıkları (CSP, X-Frame-Options, nosniff vb.), bellek içi hız sınırlama
(rate limiting) ve anonim trafik kaydı katmanı.
"""

from __future__ import annotations

import hashlib
import os
import time
from collections import deque
from collections.abc import Awaitable, Callable
from threading import Lock

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from api.traffic import TrafficTracker, traffic_tracker

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "style-src 'self'; "
        "script-src 'self'; "
        "img-src 'self' data:; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'none'"
    ),
}


class RateLimiter:
    """Kayan pencereli, bellek içi hız sınırlayıcı (IP hash'i diske yazılmaz)."""

    def __init__(self, max_requests: int = 120, window_seconds: int = 60) -> None:
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1, window_seconds)
        self._lock = Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, client_key: str, now: float | None = None) -> tuple[bool, int]:
        """İsteğe izin verilip verilmediğini ve Retry-After süresini döndürür."""
        ts = now if now is not None else time.monotonic()
        cutoff = ts - self.window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(client_key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(bucket[0] + self.window_seconds - ts) + 1)
                return False, retry_after
            bucket.append(ts)
            return True, 0


def _hash_client(request: Request) -> str:
    """İstemciyi yalnızca geçici hız sınırlama için tek yönlü hash'ler."""
    raw = request.client.host if request.client else "unknown"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class SecurityAndTrafficMiddleware(BaseHTTPMiddleware):
    """Tüm HTTP yanıtlarına güvenlik başlıkları ekler, hız sınırlar ve trafiği sayar."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        tracker: TrafficTracker | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        super().__init__(app)
        self.tracker = tracker or traffic_tracker
        if rate_limiter is not None:
            self.rate_limiter = rate_limiter
        else:
            max_req = int(os.getenv("RATE_LIMIT_MAX_REQUESTS", "120"))
            window = int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60"))
            self.rate_limiter = RateLimiter(
                max_requests=max_req, window_seconds=window
            )

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        start = time.perf_counter()
        path = request.url.path

        # Sağlık kontrolü ve statik dosyalar hız sınırlamasından muaftır
        skip_rate_limit = (
            path == "/health"
            or path.startswith("/static/")
            or path.startswith("/telegram/")
            or path.startswith("/internal/")
        )
        if not skip_rate_limit:
            allowed, retry_after = self.rate_limiter.allow(_hash_client(request))
            if not allowed:
                duration_ms = (time.perf_counter() - start) * 1000.0
                resp = JSONResponse(
                    status_code=429,
                    content={"detail": "Çok fazla istek. Lütfen biraz bekleyin."},
                    headers={"Retry-After": str(retry_after)},
                )
                for header, val in SECURITY_HEADERS.items():
                    resp.headers[header] = val
                self.tracker.record(
                    method=request.method,
                    path=path,
                    status_code=429,
                    duration_ms=duration_ms,
                )
                return resp

        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000.0
        for header, val in SECURITY_HEADERS.items():
            response.headers[header] = val

        self.tracker.record(
            method=request.method,
            path=path,
            status_code=response.status_code,
            duration_ms=duration_ms,
        )
        return response
