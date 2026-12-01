"""
scraper/storage.py

Ham ilan verilerini diske kaydeder.
Dizin yapısı:
    raw_data/
        {kod_hash}/
            ilan.pdf       ← ham PDF
            ilan.txt       ← çıkarılan metin
            meta.json      ← kod, url, sha256, page_count, ocr_needed, scraped_at

İdempotency: aynı sha256'ya sahip PDF tekrar kaydedilmez.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from scraper.downloader import RawIlan

logger = logging.getLogger(__name__)

RAW_DATA_DIR = Path("raw_data")


def _kod_to_dir(kod: str, base: Path = RAW_DATA_DIR) -> Path:
    """Anahtardan dosya sistemi güvenli bir dizin adı türetir."""
    import hashlib

    safe = hashlib.sha1(kod.encode()).hexdigest()[:16]
    return base / safe


def _ilan_dir(ilan: RawIlan, base: Path = RAW_DATA_DIR) -> Path:
    """İlan dizini — kalıcı belge anahtarı varsa ondan, yoksa geçici koddan.

    SBB kodu her taramada değiştiği için disk dizinleri de belge anahtarına
    göre tutulur; aksi halde aynı ilan her turda yeniden indirilip saklanır.
    """
    return _kod_to_dir(ilan.belge_anahtari or ilan.kod, base)


def already_stored(kod: str, base: Path = RAW_DATA_DIR) -> bool:
    """Bu anahtar (kod veya belge anahtarı) daha önce kaydedilmiş mi kontrol eder."""
    return (_kod_to_dir(kod, base) / "meta.json").exists()


def save_raw_ilan(ilan: RawIlan, base: Path = RAW_DATA_DIR) -> Path:
    """
    Ham ilan verisini diske yazar.

    Aynı sha256 zaten varsa üzerine yazmaz (idempotent).

    Returns:
        İlanın kaydedildiği dizin yolu.
    """
    dest = _ilan_dir(ilan, base)
    dest.mkdir(parents=True, exist_ok=True)

    meta_path = dest / "meta.json"

    # İdempotency: sha256 eşleşiyorsa yeniden kaydetme
    if meta_path.exists():
        existing = json.loads(meta_path.read_text(encoding="utf-8"))
        if existing.get("pdf_sha256") == ilan.pdf_sha256:
            logger.debug("Zaten mevcut (sha256 eşleşiyor): %s", ilan.kod[:20])
            return dest

    # PDF
    (dest / "ilan.pdf").write_bytes(ilan.pdf_bytes)

    # Metin
    (dest / "ilan.txt").write_text(ilan.text, encoding="utf-8")

    # Meta
    meta = {
        "kod": ilan.kod,
        "belge_anahtari": ilan.belge_anahtari,
        "detay_url": ilan.detay_url,
        "pdf_sha256": ilan.pdf_sha256,
        "page_count": ilan.page_count,
        "ocr_needed": ilan.ocr_needed,
        "text_length": len(ilan.text),
        "scraped_at": datetime.now(UTC).isoformat(),
    }
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info("Kaydedildi: %s → %s", ilan.kod[:20], dest)
    return dest


def load_raw_text(kod: str, base: Path = RAW_DATA_DIR) -> str | None:
    """
    Daha önce kaydedilmiş ilan metnini yükler.

    Returns:
        Metin metni veya kayıt yoksa None.
    """
    txt_path = _kod_to_dir(kod, base) / "ilan.txt"
    if txt_path.exists():
        return txt_path.read_text(encoding="utf-8")
    return None
