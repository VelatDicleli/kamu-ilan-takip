"""
scripts/auto_scan.py

Bilgisayar açıkken günde en fazla 2 kez tarama yapar.

Windows Görev Zamanlayıcı bu betiği her 30 dakikada bir tetikler; betik
aşağıdaki koşullar sağlanırsa taramayı başlatır:

  1. Yerel saat 10:30 – 23:59 arasında olmalı
  2. Bugün başarılı tarama sayısı AUTO_SCAN_MAX_PER_DAY (varsayılan 2) altında olmalı
  3. Son başarılı taramadan bu yana AUTO_SCAN_MIN_GAP_HOURS (varsayılan 7) saat geçmiş olmalı

Örnek gün akışı: 10:45'te bilgisayarı açtın → 1. tarama.
17:50'de hâlâ açıksan → 2. tarama. 22:00'de tekrar tetiklenir ama günlük
sınır (2) dolduğu için atlanır.

Kullanım:
    python scripts/auto_scan.py            # koşullara uyuyorsa tara
    python scripts/auto_scan.py --force    # koşulları yok say, hemen tara
    python scripts/auto_scan.py --dry-run  # sadece kararı yazdır
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime, time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

WINDOW_START = time(10, 30)
WINDOW_END = time(23, 59, 59)
DEFAULT_MIN_GAP_HOURS = 7.0
DEFAULT_MAX_PER_DAY = 2
LOCK_FILE = PROJECT_ROOT / "logs" / "auto_scan.lock"
LOG_FILE = PROJECT_ROOT / "logs" / "scan.log"


def _log(message: str) -> None:
    """Hem stdout'a hem logs/scan.log'a yazar."""
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(line)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        # Log 5 MB'ı geçerse sıfırla
        if LOG_FILE.stat().st_size > 5 * 1024 * 1024:
            LOG_FILE.write_text("", encoding="utf-8")
    except OSError:
        pass


def _in_window(now: datetime) -> bool:
    """Şu an tarama penceresinde mi?"""
    current = now.time()
    return WINDOW_START <= current <= WINDOW_END


def _db_state() -> tuple[datetime | None, int]:
    """(son başarılı tarama zamanı UTC, bugünkü başarılı tarama sayısı)."""
    from sqlalchemy import func, select

    from db.models import ScrapeRun
    from db.session import SessionLocal

    db = SessionLocal()
    try:
        last_finished = db.scalar(
            select(func.max(ScrapeRun.finished_at)).where(ScrapeRun.success.is_(True))
        )
        today_start = datetime.now(UTC).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        today_count = db.scalar(
            select(func.count())
            .select_from(ScrapeRun)
            .where(ScrapeRun.success.is_(True), ScrapeRun.finished_at >= today_start)
        )
        return last_finished, int(today_count or 0)
    finally:
        db.close()


def _acquire_lock() -> bool:
    """Aynı anda iki tarama çalışmasın diye kilit dosyası."""
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.exists():
        age = datetime.now().timestamp() - LOCK_FILE.stat().st_mtime
        # 2 saatten eski kilit (çökme sonrası) yok sayılır
        if age < 7200:
            return False
        LOCK_FILE.unlink(missing_ok=True)
    LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
    return True


def _release_lock() -> None:
    LOCK_FILE.unlink(missing_ok=True)


def _run_cleanup() -> None:
    """
    Ham PDF dizinini temizler (varsayılan 180 günden eski).

    Temizlik hatası taramayı başarısız saymaz — yalnızca loglanır.
    """
    try:
        from scripts.cleanup_raw import main as cleanup_main

        cleanup_main(["--days", os.getenv("AUTO_CLEANUP_DAYS", "180")])
    except Exception as exc:  # noqa: BLE001 — temizlik isteğe bağlı
        _log(f"Temizlik atlandı: {type(exc).__name__}: {str(exc)[:150]}")


def main(argv: list[str]) -> int:
    force = "--force" in argv
    dry_run = "--dry-run" in argv

    now = datetime.now()
    if not force and not _in_window(now):
        _log(f"Atlandı: pencere dışı ({now.strftime('%H:%M')}, 10:30–23:59).")
        return 0

    try:
        last, today_count = _db_state()
    except Exception as exc:  # noqa: BLE001 — veritabanına ulaşılamazsa tarama denenir
        _log(f"Uyarı: veritabanı durumu okunamadı ({type(exc).__name__}); tarama denenecek.")
        last, today_count = None, 0

    min_gap = float(os.getenv("AUTO_SCAN_MIN_GAP_HOURS", DEFAULT_MIN_GAP_HOURS))
    max_per_day = int(os.getenv("AUTO_SCAN_MAX_PER_DAY", DEFAULT_MAX_PER_DAY))

    if not force and today_count >= max_per_day:
        _log(f"Atlandı: bugünkü tarama sınırı dolu ({today_count}/{max_per_day}).")
        return 0

    if not force and last is not None:
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        gap_hours = (datetime.now(UTC) - last).total_seconds() / 3600
        if gap_hours < min_gap:
            _log(
                f"Atlandı: son tarama {gap_hours:.1f} saat önce "
                f"(en az {min_gap:.0f} saat gerekli)."
            )
            return 0

    if dry_run:
        _log("Kuru çalıştırma: koşullar uygun, tarama YAPILMADI.")
        return 0

    if not _acquire_lock():
        _log("Atlandı: başka bir tarama zaten çalışıyor.")
        return 0

    try:
        _log(
            f"Tarama başlıyor (bugün {today_count}/{max_per_day}, "
            f"son tarama: {last.astimezone().strftime('%d.%m %H:%M') if last else 'yok'})."
        )
        from scraper.runner import run_scan_once

        result = run_scan_once(notify=True)
        _log(
            f"Tamamlandı: {result.total_cards} kart, {result.new_count} yeni, "
            f"{result.atlanan} atlanan, {result.hatalar} hata."
        )
        _run_cleanup()
        return 0 if (result.hatalar == 0 or result.new_count > 0) else 2
    except Exception as exc:  # noqa: BLE001 — zamanlanmış görev çökmemeli
        _log(f"HATA: {type(exc).__name__}: {str(exc)[:300]}")
        return 1
    finally:
        _release_lock()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
