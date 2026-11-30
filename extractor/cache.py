"""
extractor/cache.py

İlan metni SHA-256 tabanlı çıkarım önbelleği (veritabanı + dosya).
Aynı metin için tekrar LLM API çağrısı yapılmasını engeller.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import ExtractionCache
from extractor.schemas import IlanExtraction

logger = logging.getLogger(__name__)

DEFAULT_CACHE_DIR = Path("extraction_cache")


def compute_text_hash(ilan_text: str) -> str:
    """Normalize edilmiş ilan metninin SHA-256 özetini döndürür."""
    normalized = " ".join(ilan_text.split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def load_cached_extraction_db(
    db: Session,
    ilan_text: str,
) -> IlanExtraction | None:
    """
    Veritabanı önbelleğinde geçerli bir çıkarım varsa döndürür, yoksa None.
    Bozuk veya şemaya uymayan kayıtlar yoksayılır.
    """
    text_hash = compute_text_hash(ilan_text)
    row = db.scalar(
        select(ExtractionCache).where(ExtractionCache.text_sha256 == text_hash)
    )
    if row is None:
        return None
    try:
        return IlanExtraction.model_validate(row.result_json)
    except ValidationError as exc:
        logger.warning(
            "Geçersiz DB önbellek kaydı yoksayılıyor (%s): %s", text_hash[:12], exc
        )
        return None


def save_cached_extraction_db(
    db: Session,
    ilan_text: str,
    extraction: IlanExtraction,
    *,
    model: str,
) -> ExtractionCache:
    """Doğrulanmış çıkarım sonucunu veritabanı önbelleğine kaydeder."""
    text_hash = compute_text_hash(ilan_text)
    payload = extraction.model_dump(mode="json")
    row = db.scalar(
        select(ExtractionCache).where(ExtractionCache.text_sha256 == text_hash)
    )
    if row is None:
        row = ExtractionCache(
            text_sha256=text_hash,
            model=model,
            result_json=payload,
        )
        db.add(row)
    else:
        row.model = model
        row.result_json = payload
    db.commit()
    db.refresh(row)
    return row


def load_cached_extraction(
    ilan_text: str,
    cache_dir: Path = DEFAULT_CACHE_DIR,
) -> IlanExtraction | None:
    """
    Dosya önbelleğinde geçerli bir çıkarım varsa döndürür, yoksa None.
    Bozuk veya şemaya uymayan önbellek kayıtları yoksayılır.
    """
    text_hash = compute_text_hash(ilan_text)
    path = cache_dir / f"{text_hash}.json"
    if not path.exists():
        return None

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return IlanExtraction.model_validate(payload["data"])
    except (json.JSONDecodeError, KeyError, ValidationError) as exc:
        logger.warning("Geçersiz önbellek kaydı yoksayılıyor (%s): %s", path.name, exc)
        return None


def save_cached_extraction(
    ilan_text: str,
    extraction: IlanExtraction,
    *,
    model: str,
    cache_dir: Path = DEFAULT_CACHE_DIR,
) -> Path:
    """Doğrulanmış çıkarım sonucunu diske önbellekler."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    text_hash = compute_text_hash(ilan_text)
    path = cache_dir / f"{text_hash}.json"

    payload = {
        "text_sha256": text_hash,
        "model": model,
        "data": extraction.model_dump(mode="json"),
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.debug("Çıkarım önbelleğe kaydedildi: %s", path)
    return path
