"""
scraper/__main__.py

Kullanım:
    python -m scraper           → tek tur tara-çıkar-yaz-bildir (varsayılan)
    python -m scraper --once    → aynı davranış (eski betiklerle uyumluluk)
    python -m scraper --no-notify → Telegram bildirimi göndermeden

Zamanlama bu modülün işi değildir: `scripts/auto_scan.py` +
Windows Görev Zamanlayıcı tarafından tetiklenir (bkz. DEPLOYMENT.md).

Ortam değişkenleri:
    WEB_BASE_URL — Telegram mesajlarındaki özet bağlantısı için site adresi
"""

from __future__ import annotations

import argparse
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


def main() -> int:
    """Komut satırı giriş noktası."""
    parser = argparse.ArgumentParser(description="Kamu ilan toplayıcı")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Tek tur çalıştır ve çık (varsayılan davranış)",
    )
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="Telegram bildirimi gönderme",
    )
    args = parser.parse_args()

    from scraper.runner import run_scan_once

    result = run_scan_once(notify=not args.no_notify)
    logging.getLogger(__name__).info(
        "Tarama bitti: %d kart, %d yeni, %d hata, bütçe doldu=%s",
        result.total_cards,
        result.new_count,
        result.hatalar,
        result.bütçe_doldu,
    )
    return 1 if result.hatalar and result.new_count == 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
