"""
scraper/downloader.py

İlan detay URL'inden PDF indirir ve pdfplumber ile metin çıkarır.
ilanDetay.aspx?kod=...  →  doğrudan application/pdf döndürür.
"""

from __future__ import annotations

import hashlib
import io
import logging
from dataclasses import dataclass

import httpx
import pdfplumber

from scraper.client import fetch_with_retry
from scraper.identity import belge_anahtari

logger = logging.getLogger(__name__)

EXPECTED_CONTENT_TYPE = "application/pdf"


@dataclass
class RawIlan:
    """İndirilen ham ilan verisi."""

    kod: str  # SBB'nin geçici erişim kodu (her istekte değişir)
    detay_url: str  # Kaynak URL
    pdf_bytes: bytes  # Ham PDF içeriği
    pdf_sha256: str  # Bütünlük doğrulama hash'i
    text: str  # pdfplumber ile çıkarılan düz metin
    page_count: int  # PDF sayfa sayısı
    ocr_needed: bool  # Metin çıkarılamadıysa True (taranmış PDF)
    belge_anahtari: str = ""  # Kalıcı kimlik: sha256(normalize metin)


def _extract_text(pdf_bytes: bytes) -> tuple[str, int, bool]:
    """
    PDF byte'larından düz metin çıkarır.

    Returns:
        (metin, sayfa_sayisi, ocr_gerekli)
    """
    text_parts: list[str] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        page_count = len(pdf.pages)
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                text_parts.append(page_text)

    full_text = "\n".join(text_parts).strip()
    ocr_needed = (
        page_count > 0 and len(full_text) < 50
    )  # metin çok kısaysa taranmış olabilir
    return full_text, page_count, ocr_needed


def download_ilan(
    client: httpx.Client,
    kod: str,
    detay_url: str,
) -> RawIlan:
    """
    Belirtilen ilanın PDF'ini indirir ve metin çıkarır.

    Args:
        client: Mevcut httpx.Client (fetch_with_retry kullanır).
        kod: İlan kodu (idempotency için).
        detay_url: Tam detay URL'i.

    Returns:
        RawIlan nesnesi.

    Raises:
        ValueError: Yanıt PDF değilse.
        httpx.HTTPError: İndirme başarısız olursa.
    """
    logger.info("İndiriliyor: %s", detay_url)
    resp = fetch_with_retry(
        client,
        detay_url,
        extra_headers={"Referer": "https://kamuilan.sbb.gov.tr/"},
    )

    content_type = resp.headers.get("content-type", "")
    if EXPECTED_CONTENT_TYPE not in content_type:
        raise ValueError(
            f"Beklenmeyen içerik türü: {content_type!r} (URL: {detay_url})"
        )

    pdf_bytes = resp.content
    pdf_sha256 = hashlib.sha256(pdf_bytes).hexdigest()

    text, page_count, ocr_needed = _extract_text(pdf_bytes)

    if ocr_needed:
        logger.warning(
            "İlan %s taranmış PDF olabilir (sayfa=%d, metin=%d karakter). OCR gerekebilir.",
            kod[:20],
            page_count,
            len(text),
        )

    logger.info(
        "İndirildi: %s | %d KB | %d sayfa | %d karakter",
        kod[:20],
        len(pdf_bytes) // 1024,
        page_count,
        len(text),
    )

    return RawIlan(
        kod=kod,
        detay_url=detay_url,
        pdf_bytes=pdf_bytes,
        pdf_sha256=pdf_sha256,
        text=text,
        page_count=page_count,
        ocr_needed=ocr_needed,
        belge_anahtari=belge_anahtari(text),
    )
