"""
extractor/meslek.py

Kadro ünvanı ve kabul edilen bölümlerden meslek alanı (filtre etiketi) çıkarır.

Tasarım ilkeleri (AGENTS.md):
- Yalnızca ilan metninden zaten çıkarılmış kanıt kullanılır (ünvan + bölümler).
- Eşleşme yoksa alan boş bırakılır; meslek tahmin edilmez.
- Bir kadro birden fazla alana ait olabilir (ör. "Mühendis" kadrosu hem
  İnşaat hem Bilgisayar Mühendisliği kabul ediyorsa iki etiket alır).
"""

from __future__ import annotations

import re
from typing import Literal

MeslekAlani = Literal[
    "yazilim_bilisim",
    "insaat",
    "isletme_iktisat",
    "hukuk",
    "elektrik_elektronik",
    "makine",
    "saglik",
    "egitim",
    "mimarlik_sehircilik",
    "harita_geomatik",
    "fen_temel_bilimler",
    "gida_tarim",
]

MESLEK_LABELS: dict[MeslekAlani, str] = {
    "yazilim_bilisim": "Yazılım / Bilişim",
    "insaat": "İnşaat",
    "isletme_iktisat": "İşletme / İktisat",
    "hukuk": "Hukuk",
    "elektrik_elektronik": "Elektrik / Elektronik",
    "makine": "Makine",
    "saglik": "Sağlık",
    "egitim": "Eğitim",
    "mimarlik_sehircilik": "Mimarlık / Şehircilik",
    "harita_geomatik": "Harita / Geomatik",
    "fen_temel_bilimler": "Fen / Temel Bilimler",
    "gida_tarim": "Gıda / Tarım",
}

_TR_CHAR_MAP = str.maketrans(
    {
        "Ç": "c",
        "ç": "c",
        "Ğ": "g",
        "ğ": "g",
        "İ": "i",
        "ı": "i",
        "I": "i",
        "Ö": "o",
        "ö": "o",
        "Ş": "s",
        "ş": "s",
        "Ü": "u",
        "ü": "u",
        "Â": "a",
        "â": "a",
        "Î": "i",
        "î": "i",
        "Û": "u",
        "û": "u",
    }
)

# Anahtar kelimeler normalize edilmiş (küçük harf, Türkçe karakterler sadeleşmiş)
# biçimdedir. Eşleşme kelime başından yapılır; böylece "insaat" kelimesi
# "insaatcilik" ile eşleşirken "tasa" gibi alakasız parçalarla eşleşmez.
_KEYWORDS: dict[MeslekAlani, tuple[str, ...]] = {
    "yazilim_bilisim": (
        "yazilim",
        "bilgisayar",
        "bilisim",
        "bilgi islem",
        "veri bilimi",
        "veri analizi",
        "veri muhendisligi",
        "veri tabani",
        "yapay zeka",
        "siber guvenlik",
        "ag teknolojileri",
        "ybs",
        "yonetim bilisim sistemleri",
        "bilgisayar programciligi",
        "web tasarim",
        "mobil uygulama",
        "oyun gelistirme",
        "devops",
        "sistem yoneticisi",
        "veri bilimci",
    ),
    "insaat": (
        "insaat",
        "altyapi",
        "yapi denetim",
        "yapi isleri",
        "yapi teknolojisi",
        "insaat teknolojisi",
    ),
    "isletme_iktisat": (
        "isletme",
        "iktisat",
        "iktisadi",
        "iibf",
        "muhasebe",
        "maliye",
        "bankacilik",
        "sigortacilik",
        "ekonometri",
        "kamu yonetimi",
        "siyaset bilimi",
        "uluslararasi iliskiler",
        "calisma ekonomisi",
        "endustri iliskileri",
        "ticaret",
        "pazarlama",
        "finans",
        "mali musavirlik",
    ),
    "hukuk": (
        "hukuk",
        "adalet",
        "avukat",
        "hakim",
        "savci",
        "noter",
    ),
    "elektrik_elektronik": (
        "elektrik",
        "elektronik",
        "enerji sistemleri",
        "haberlesme",
        "telekomunikasyon",
        "kontrol muhendisligi",
    ),
    "makine": (
        "makine",
        "mekatronik",
        "otomotiv",
        "imalat",
    ),
    "saglik": (
        "hemsire",
        "saglik",
        "tip",
        "tibbi",
        "eczacilik",
        "fizyoterapi",
        "diyetisyen",
        "odyoloji",
        "optisyen",
        "anestezi",
        "radyoloji",
        "paramedik",
        "ebelik",
        "dis hekimligi",
        "psikoloji",
        "psikolog",
        "veteriner",
        "biyomedikal",
        "ergoterapi",
        "dil ve konusma",
    ),
    "egitim": (
        "ogretmen",
        "ogretim",
        "egitim",
        "pedagoji",
        "rehberlik",
        "okul oncesi",
        "sinif ogretmenligi",
        "beden egitimi",
    ),
    "mimarlik_sehircilik": (
        "mimarlik",
        "sehir ve bolge planlama",
        "sehir planlama",
        "peyzaj",
        "ic mimarlik",
        "kentsel tasarim",
    ),
    "harita_geomatik": (
        "harita",
        "kadastro",
        "jeodezi",
        "geomatik",
        "fotogrametri",
        "cografi bilgi",
    ),
    "fen_temel_bilimler": (
        "fizik",
        "kimya",
        "biyoloji",
        "matematik",
        "istatistik",
        "astronomi",
        "jeoloji",
        "meteoroloji",
        "genetik",
        "molekuler biyoloji",
    ),
    "gida_tarim": (
        "gida",
        "ziraat",
        "tarim",
        "orman",
        "su urunleri",
        "bahce",
        "bitki koruma",
        "toprak",
        "biyosistem",
        "hayvansal uretim",
    ),
}

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_tr(text: str) -> str:
    """Türkçe metni küçük harfe ve ASCII'ye yakın biçime çevirir."""
    translated = text.translate(_TR_CHAR_MAP).casefold()
    return _NON_ALNUM_RE.sub(" ", translated).strip()


def _contains(haystack: str, keyword: str) -> bool:
    """Anahtar kelimeyi kelime başında arar (Türkçe ekleri tolere eder)."""
    return f" {keyword}" in f" {haystack}"


def siniflandir_meslek(
    unvan: str | None,
    bolumler: list[str] | None = None,
) -> list[MeslekAlani]:
    """
    Kadro ünvanı ve bölümlerinden meslek alanlarını çıkarır.

    Args:
        unvan: Kadro ünvanı (ör. "Yazılım Mühendisi").
        bolumler: İlanda kabul edilen bölümler (ör. ["Bilgisayar Mühendisliği"]).

    Returns:
        Eşleşen meslek alanları (birden fazla olabilir). Kanıt yoksa boş liste.
    """
    parts = [part.strip() for part in [unvan, *(bolumler or [])] if part and part.strip()]
    if not parts:
        return []

    haystack = normalize_tr(" | ".join(parts))
    if not haystack:
        return []

    return [
        alan
        for alan, keywords in _KEYWORDS.items()
        if any(_contains(haystack, keyword) for keyword in keywords)
    ]
