"""
api/internal_scan.py

Zamanlanmış taramayı dışarıdan tetiklemek için token korumalı uç nokta.

GitHub Actions yerine (ücretsiz plan) harici bir zamanlayıcı kullanılabilir:
 - Supabase pg_cron + pg_net (veritabanının içinden HTTP çağrısı)
 - cron-job.org (ücretsiz harici zamanlayıcı)

Güvenlik: `SCAN_TOKEN` ortam değişkeni tanımlı olmalı; istek
`Authorization: Bearer <SCAN_TOKEN>` başlığını taşımalıdır.

Tarama uzun sürebileceğinden istek hemen 202 ile yanıtlanır, iş arka planda
tek bir iş parçacığında çalışır. Aynı anda ikinci bir tarama başlatılmaz.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import APIRouter, Header, HTTPException

logger = logging.getLogger(__name__)

router = APIRouter(tags=["internal"])

_lock = threading.Lock()


@dataclass
class ScanState:
    """Son tetiklenen taramanın basit durumu (yalnızca bellek içi)."""

    running: bool = False
    started_at: str | None = None
    finished_at: str | None = None
    last_result: dict[str, object] | None = None
    last_error: str | None = None


state = ScanState()


def _expected_token() -> str:
    return os.getenv("SCAN_TOKEN", "").strip()


def _check_auth(authorization: str | None) -> None:
    expected = _expected_token()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="SCAN_TOKEN tanımlı değil; tarama ucu devre dışı.",
        )
    if authorization != f"Bearer {expected}":
        raise HTTPException(status_code=401, detail="Geçersiz yetkilendirme.")


def _run_worker() -> None:
    """Arka planda tek tur tarama çalıştırır."""
    state.running = True
    state.started_at = datetime.now(UTC).isoformat()
    try:
        from scraper.runner import run_scan_once

        result = run_scan_once(notify=True)
        state.last_result = {
            "total_cards": result.total_cards,
            "new_count": result.new_count,
            "atlanan": result.atlanan,
            "hatalar": result.hatalar,
            "butce_doldu": result.bütçe_doldu,
        }
        state.last_error = None
        logger.info("Tetiklenen tarama bitti: %s", state.last_result)
    except Exception as exc:  # noqa: BLE001 — durum kaydı için yakalanır
        state.last_error = str(exc)[:500]
        logger.exception("Tetiklenen tarama başarısız.")
    finally:
        state.finished_at = datetime.now(UTC).isoformat()
        state.running = False
        _lock.release()


@router.post("/internal/scan", status_code=202)
def trigger_scan(
    authorization: str | None = Header(default=None),
) -> dict[str, object]:
    """Tarama turunu arka planda başlatır."""
    _check_auth(authorization)

    if not _lock.acquire(blocking=False):
        return {"status": "already_running", "detail": "Bir tarama zaten çalışıyor."}

    state.running = True
    threading.Thread(target=_run_worker, daemon=True).start()
    return {"status": "started"}


@router.get("/internal/sbb-check")
def sbb_check() -> dict[str, object]:
    """
    Tanılama: bu sunucudan SBB'ye erişilebiliyor mu?

    Bulut IP'lerinin engellenip engellenmediğini ayırt etmek için birkaç
    farklı başlık kümesiyle dener. Hepsi 403 ise engel IP tabanlıdır.
    """
    import httpx

    url = "https://kamuilan.sbb.gov.tr/"
    chrome = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    variants: dict[str, dict[str, str]] = {
        "bos": {},
        "proje": {"User-Agent": "KamuIlanOzetBot/1.0 (public data aggregator)"},
        "chrome": {
            "User-Agent": chrome,
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate, br",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1",
            "Cache-Control": "max-age=0",
        },
    }

    results: dict[str, object] = {}
    for name, headers in variants.items():
        try:
            resp = httpx.get(url, headers=headers, timeout=20, follow_redirects=True)
            results[name] = {
                "status": resp.status_code,
                "length": len(resp.text),
                "has_data": "ilanDetay" in resp.text,
            }
        except Exception as exc:  # noqa: BLE001 — tanılama için yakalanır
            results[name] = {"error": f"{type(exc).__name__}"}
    return results


@router.get("/internal/scan/status")
def scan_status(
    authorization: str | None = Header(default=None),
) -> dict[str, object]:
    """Son taramanın durumunu döndürür."""
    _check_auth(authorization)
    return {
        "running": state.running,
        "started_at": state.started_at,
        "finished_at": state.finished_at,
        "last_result": state.last_result,
        "last_error": state.last_error,
    }
