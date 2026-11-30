"""
extractor/budget.py

UTC günlük OpenRouter istek bütçesi sayacı.
:free modellerde günlük 50 istek limiti vardır ve başarısız denemeler de sayılır.
Bütçenin %90'ı dolduğunda yeni çıkarım isteği durdurulur; ilanlar 'bekliyor' kalır.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import DailyApiUsage

DEFAULT_DAILY_LIMIT = 50
DEFAULT_BUDGET_RATIO = 0.90


def _utc_today_str(now_utc: datetime | None = None) -> str:
    ref = now_utc or datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    else:
        ref = ref.astimezone(UTC)
    return ref.date().isoformat()


class DailyBudgetTracker:
    """UTC günlük OpenRouter API istek bütçesini veritabanında takip eder."""

    def __init__(
        self,
        daily_limit: int | None = None,
        threshold_ratio: float = DEFAULT_BUDGET_RATIO,
    ) -> None:
        if daily_limit is None:
            env_val = os.getenv("OPENROUTER_DAILY_LIMIT", str(DEFAULT_DAILY_LIMIT))
            daily_limit = int(env_val)
        if daily_limit <= 0:
            raise ValueError("daily_limit pozitif olmalıdır.")
        if not 0.0 < threshold_ratio <= 1.0:
            raise ValueError("threshold_ratio (0, 1] aralığında olmalıdır.")
        self.daily_limit = daily_limit
        self.threshold_ratio = threshold_ratio
        self.soft_limit = int(self.daily_limit * self.threshold_ratio)

    def get_usage(
        self, db: Session, *, now_utc: datetime | None = None
    ) -> tuple[int, int]:
        """(bugün_kullanılan, yumuşak_üst_sınır) döndürür."""
        today_str = _utc_today_str(now_utc)
        row = db.scalar(
            select(DailyApiUsage).where(DailyApiUsage.usage_date == today_str)
        )
        used = row.request_count if row is not None else 0
        return used, self.soft_limit

    def can_make_request(
        self, db: Session, *, now_utc: datetime | None = None
    ) -> bool:
        """Bütçe %90 sınırının altındaysa True döndürür."""
        used, soft_limit = self.get_usage(db, now_utc=now_utc)
        return used < soft_limit

    def record_request(
        self, db: Session, *, count: int = 1, now_utc: datetime | None = None
    ) -> int:
        """
        Gerçekleşen API istek sayısını kaydeder (başarılı veya başarısız).
        Güncel günlük toplamı döndürür.
        """
        if count <= 0:
            raise ValueError("count pozitif olmalıdır.")
        today_str = _utc_today_str(now_utc)
        row = db.scalar(
            select(DailyApiUsage).where(DailyApiUsage.usage_date == today_str)
        )
        if row is None:
            row = DailyApiUsage(usage_date=today_str, request_count=count)
            db.add(row)
        else:
            row.request_count += count
            row.updated_at = now_utc or datetime.now(UTC)
        db.commit()
        db.refresh(row)
        return row.request_count
