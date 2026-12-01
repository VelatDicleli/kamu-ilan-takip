"""
scraper/listing.py

Ana sayfa HTML'sini ayrıştırır.
Yeni ilan kimliklerini (kod) ve kart meta verilerini çıkarır.

Kapsam: Yalnızca A Grubu, B Grubu ve Sözleşmeli Personel ilanları.
"""

from __future__ import annotations

import logging
import re
import urllib.parse
from dataclasses import dataclass

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

LISTING_URL = "https://kamuilan.sbb.gov.tr/"
DETAIL_PATTERN = re.compile(r"ilanDetay\.aspx\?kod=([^&'\"\s]+)")

# ---------------------------------------------------------------------------
# Kategori belirleme
# ---------------------------------------------------------------------------
#
# SBB ana sayfasında ilan kartlarında açık bir kategori etiketi yok;
# başlık metninden çıkarılır.  Üç hedef kategori:
#   • "sozlesmeli"  → başlıkta SÖZLEŞMELİ kelimesi geçer
#   • "a_grubu"     → kariyer meslek giriş sınavları (uzman yrd., müfettiş yrd.
#                      kontrolör, denetçi yrd., kaymakam adayı, hâkim/savcı …)
#   • "b_grubu"     → başlıkta MEMUR geçer
#
# Eşleşmeyen ilanlar (işçi, erbaş, astsubay, subay …) atlanır.
# ---------------------------------------------------------------------------

# Başlıkta geçerse ilanı direkt eleyen kalıplar (önce kontrol edilir)
_EXCLUDE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bİŞÇİ\b",
        r"\bERBAŞ\b",
        r"\bASTSUBAY\b",
        r"\bSUBAY\b",
        r"\bER\s+TEMİN\b",
        r"\bUZMAN\s+ÇAVUŞ\b",
        r"\bSÖZLEŞMELİ\s+ER\b",
    )
)

# A Grubu kariyer meslek kalıpları
_A_GRUBU_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"UZMAN\s+YARDIMCISI",
        r"MÜFETTİŞ\s+YARDIMCISI",
        r"KONTROLÖR",
        r"DENETÇİ\s+YARDIMCISI",
        r"KAYMAKAM\s+ADAYI",
        r"HAKİM\s+ADAYI",
        r"SAVCI\s+ADAYI",
        r"MALİYE\s+MÜFETTİŞ",
        r"HAZİNE\s+KONTROLÖR",
        r"VERGİ\s+MÜFETTİŞ",
        r"STAJYER\s+KONTROLÖR",
        r"STAJYER\s+HAZİNE",
    )
)

# Sözleşmeli personel kalıbı
_SOZLESMELI_PATTERN = re.compile(r"SÖZLEŞMELİ", re.IGNORECASE)

# B Grubu kalıbı
_B_GRUBU_PATTERN = re.compile(r"\bMEMUR\b", re.IGNORECASE)

# Geçerli kategoriler (tip ipucu)
IlanKategori = str  # "a_grubu" | "b_grubu" | "sozlesmeli"


def classify_baslik(baslik: str) -> IlanKategori | None:
    """Başlık metninden ilan kategorisini belirler.

    Returns:
        "a_grubu", "b_grubu", "sozlesmeli" veya None (kapsam dışı).
    """
    # Önce elemeleri kontrol et
    for pat in _EXCLUDE_PATTERNS:
        if pat.search(baslik):
            return None

    # Sözleşmeli kontrol (A Grubu'ndan önce — "Sözleşmeli Uzman" gibi durumlar)
    if _SOZLESMELI_PATTERN.search(baslik):
        return "sozlesmeli"

    # A Grubu
    for pat in _A_GRUBU_PATTERNS:
        if pat.search(baslik):
            return "a_grubu"

    # B Grubu
    if _B_GRUBU_PATTERN.search(baslik):
        return "b_grubu"

    return None


@dataclass(frozen=True)
class IlanCard:
    """Ana sayfadan çekilen ham ilan kartı."""

    kod: str  # URL-encoded token; benzersiz ilan kimliği
    kurum: str  # Kurum adı (kart üzerinden)
    baslik: str  # Kısa başlık (kart üzerinden)
    tarih_str: str  # "30 Kasım - 15 Aralık" gibi ham tarih
    detay_url: str  # Tam detay URL'i
    kategori: IlanKategori  # "a_grubu" | "b_grubu" | "sozlesmeli"
    # SBB ana sayfadaki sıra (1 = en üstte). Yayın tarihi verilmediği için
    # "en yeni ilan" sinyali bu sıradır; iki çekimde de aynı kaldığı doğrulandı.
    sira: int = 0


def parse_listing_html(html: str, base_url: str = LISTING_URL) -> list[IlanCard]:
    """
    Ana sayfa HTML'sini ayrıştırıp **yalnızca kapsam içi** IlanCard listesi döndürür.

    Kapsam: A Grubu, B Grubu ve Sözleşmeli Personel ilanları.
    İşçi, erbaş, astsubay vb. ilanlar atlanır.

    Args:
        html: Ham HTML metni.
        base_url: Göreceli URL'leri mutlaklaştırmak için taban URL.

    Returns:
        Tekil IlanCard listesi (aynı kod birden fazla görünürse yalnızca ilki alınır).
    """
    soup = BeautifulSoup(html, "html.parser")
    links = soup.find_all("a", href=DETAIL_PATTERN)

    cards: list[IlanCard] = []
    seen_kods: set[str] = set()
    skipped = 0
    sira = 0

    for a in links:
        href: str = a.get("href", "")
        m = DETAIL_PATTERN.search(href)
        if not m:
            continue

        kod = m.group(1)
        if kod in seen_kods:
            continue
        seen_kods.add(kod)
        sira += 1

        h5 = a.find("h5")
        if not h5:
            logger.debug("Kod %s için h5 bulunamadı; atlanıyor.", kod[:20])
            continue

        spans = h5.find_all("span")
        kurum = spans[0].get_text(strip=True) if len(spans) > 0 else ""
        baslik = spans[1].get_text(strip=True) if len(spans) > 1 else ""
        tarih_str = spans[2].get_text(strip=True) if len(spans) > 2 else ""

        # Kategori filtresi: kapsam dışı ilanları atla
        kategori = classify_baslik(baslik)
        if kategori is None:
            skipped += 1
            logger.debug("Kapsam dışı ilan atlandı: %s — %s", kurum[:30], baslik[:50])
            continue

        detay_url = urllib.parse.urljoin(base_url, href)

        cards.append(
            IlanCard(
                kod=kod,
                kurum=kurum,
                baslik=baslik,
                tarih_str=tarih_str,
                detay_url=detay_url,
                kategori=kategori,
                sira=sira,
            )
        )

    logger.info(
        "%d kapsam içi ilan kartı ayrıştırıldı (%d kapsam dışı atlandı).",
        len(cards),
        skipped,
    )
    return cards
