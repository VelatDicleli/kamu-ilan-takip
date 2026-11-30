"""
api/traffic.py

KVKK uyumlu, kişisel veri (IP, User-Agent, çerez) tutmayan anonim gelen trafik
izleyicisi. Yalnızca yol, HTTP yöntemi, durum kodu ve yanıt süresi istatistiklerini
bellekte tutar.
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock


@dataclass(frozen=True)
class RecentRequest:
    """Son isteklerin anonim özeti."""

    timestamp: str
    method: str
    path: str
    status_code: int
    duration_ms: float


@dataclass(frozen=True)
class PathStat:
    """Yol bazlı toplu trafik istatistiği."""

    path: str
    count: int


@dataclass(frozen=True)
class TrafficSnapshot:
    """Anlık trafik özeti."""

    total_requests: int
    status_2xx: int
    status_4xx: int
    status_5xx: int
    rate_limited_count: int
    avg_duration_ms: float
    top_paths: list[PathStat]
    recent_requests: list[RecentRequest]


class TrafficTracker:
    """İş parçacığı güvenli, bellek içi anonim trafik sayacı."""

    def __init__(self, max_recent: int = 30) -> None:
        self._lock = Lock()
        self._max_recent = max_recent
        self._total = 0
        self._s2xx = 0
        self._s4xx = 0
        self._s5xx = 0
        self._rate_limited = 0
        self._total_duration_ms = 0.0
        self._path_counts: Counter[str] = Counter()
        self._recent: deque[RecentRequest] = deque(maxlen=max_recent)

    def record(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
    ) -> None:
        """Tek bir isteğin anonim istatistiğini kaydeder."""
        now_iso = datetime.now(tz=UTC).strftime("%H:%M:%S")
        with self._lock:
            self._total += 1
            self._total_duration_ms += duration_ms
            if 200 <= status_code < 300:
                self._s2xx += 1
            elif 400 <= status_code < 500:
                self._s4xx += 1
                if status_code == 429:
                    self._rate_limited += 1
            elif status_code >= 500:
                self._s5xx += 1

            self._path_counts[f"{method} {path}"] += 1
            self._recent.appendleft(
                RecentRequest(
                    timestamp=now_iso,
                    method=method,
                    path=path,
                    status_code=status_code,
                    duration_ms=round(duration_ms, 1),
                )
            )

    def snapshot(self, top_n: int = 10) -> TrafficSnapshot:
        """Güncel trafik özetinin anlık kopyasını döndürür."""
        with self._lock:
            avg_ms = (
                round(self._total_duration_ms / self._total, 1)
                if self._total > 0
                else 0.0
            )
            top = [
                PathStat(path=p, count=c)
                for p, c in self._path_counts.most_common(top_n)
            ]
            return TrafficSnapshot(
                total_requests=self._total,
                status_2xx=self._s2xx,
                status_4xx=self._s4xx,
                status_5xx=self._s5xx,
                rate_limited_count=self._rate_limited,
                avg_duration_ms=avg_ms,
                top_paths=top,
                recent_requests=list(self._recent),
            )

    def reset(self) -> None:
        """Sayaçları sıfırlar (testler için)."""
        with self._lock:
            self._total = 0
            self._s2xx = 0
            self._s4xx = 0
            self._s5xx = 0
            self._rate_limited = 0
            self._total_duration_ms = 0.0
            self._path_counts.clear()
            self._recent.clear()


traffic_tracker = TrafficTracker()
