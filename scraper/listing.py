"""
scraper/listing.py

Ana sayfa HTML'sini ayrıştırır.
Yeni ilan kimliklerini (kod) ve kart meta verilerini çıkarır.

Kapsam: Yalnızca A Grubu, B Grubu ve Sözleşmeli Personel ilanları.

SAYFA YAPISI (2026-12-01'de doğrulandı)
---------------------------------------
SBB ana sayfasında ilanlar İKİ ayrı yerde listelenir:

  • ``div#manset``  — üstteki manşet carousel'i, ~37 kart.
                      Kart metni ``<h5><span class="black">KURUM</span>
                      <span class="patrol">BAŞLIK</span>
                      <span class="h5date">TARİH</span></h5>``.
  • ``ul#nav2``     — "TÜM İLANLAR" zaman çizelgesi (başlıkta "115 ilan").
                      Kart metni ``<p class="alt_p1">KURUM</p>
                      <p class="alt_p2">BAŞLIK<em>(aralık)</em></p>``.
                      Zaman çizelgesi ``<time><h4>1</h4><h3>Aralık</h3></time>``.

Manşet, TÜM İLANLAR'ın ALT KÜMESİDİR (ölçüldü: 37 kartın 37'si nav2'de de
var, aynı başlıkla, yalnızca geçici ``kod`` farklı). Bu yüzden yalnızca
manşeti okumak ilanların çoğunu (özellikle belediye ilanlarını) kaçırır.

Önceden yalnızca ``<h5>`` aranıyordu; ``ul#nav2`` kartlarında ``<h5>``
olmadığı için ilanlar sessizce atlanıyordu. Artık iki yapı da okunur ve
``ul#nav2`` esas alınır.
"""

from __future__ import annotations

import logging
import re
import urllib.parse
from dataclasses import dataclass
from datetime import date

from bs4 import BeautifulSoup, Tag

from extractor.rules import parse_date_range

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
# Eşleşmeyen ilanlar (işçi, erbaş, astsubay, subay, öğretim üyesi …) atlanır.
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

# Türkçe ay adları — zaman çizelgesindeki <h3> etiketini çözmek için.
_TR_MONTHS: dict[str, int] = {
    "ocak": 1,
    "şubat": 2,
    "subat": 2,
    "mart": 3,
    "nisan": 4,
    "mayıs": 5,
    "mayis": 5,
    "haziran": 6,
    "temmuz": 7,
    "ağustos": 8,
    "agustos": 8,
    "eylül": 9,
    "eylul": 9,
    "ekim": 10,
    "kasım": 11,
    "kasim": 11,
    "aralık": 12,
    "aralik": 12,
}

_NON_TR_LETTERS = re.compile(r"[^A-Za-zşŞğĞıİöÖüÜçÇâÂ]")


def _normalize_baslik(text: str) -> str:
    """Başlığı karşılaştırma/eşleştirme için sadeleştirir."""
    return re.sub(r"\s+", " ", text).strip()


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

    kod: str  # URL-encoded geçici erişim anahtarı (her istekte değişir)
    kurum: str  # Kurum adı (kart üzerinden)
    baslik: str  # Kısa başlık (kart üzerinden)
    tarih_str: str  # "30 Kasım - 15 Aralık" gibi ham tarih
    detay_url: str  # Tam detay URL'i
    kategori: IlanKategori  # "a_grubu" | "b_grubu" | "sozlesmeli"
    # TÜM İLANLAR listesindeki sıra (1 = en üstte/en güncel). Yayın tarihi
    # verilmediği için "en yeni ilan" sinyali bu sıradır.
    sira: int = 0
    # Kartın kendi yayım zamanı (zaman çizelgesi gün/ay'ından türetilir).
    # Hesaplanamazsa None; bilinmeyen bilgi tahmin edilmez.
    yayin_tarihi: date | None = None


def _timeline_date(li: Tag) -> date | None:
    """``<li>`` içindeki ``<time><h4>1</h4><h3>Aralık</h3></time>`` → date.

    Yıl sayfada verilmez; geçmiş aylar için bir önceki yıl varsayılır
    (ör. Aralık'ta "Kasım" ekim ayında yayımlanmış demektir).
    """
    time_el = li.find("time")
    if time_el is None:
        return None
    h4 = time_el.find("h4")
    h3 = time_el.find("h3")
    if h4 is None or h3 is None:
        return None
    gun_text = h4.get_text(strip=True)
    if not gun_text.isdigit():
        return None
    ay_text = _NON_TR_LETTERS.sub("", h3.get_text(strip=True)).lower()
    ay = _TR_MONTHS.get(ay_text)
    if ay is None:
        return None
    bugun = date.today()
    yil = bugun.year
    if ay > bugun.month:
        yil -= 1
    try:
        return date(yil, ay, int(gun_text))
    except ValueError:
        return None


def _split_aralik(p2: Tag) -> tuple[str, str]:
    """``alt_p2`` içinden (başlık, tarih aralığı) çıkarır.

    Format: `` 450 SÖZLEŞMELİ EĞİTİM PERSONELİ ALACAK<em>( 1 Aralık - 4 Aralık)</em>``
    """
    em = p2.find("em")
    if em is not None:
        aralik = _normalize_baslik(em.get_text(" ", strip=True))
        baslik = _normalize_baslik(
            p2.get_text(" ", strip=True).replace(em.get_text(" ", strip=True), "")
        )
        return baslik, aralik
    baslik = _normalize_baslik(p2.get_text(" ", strip=True))
    _, bitis = parse_date_range(baslik)
    return baslik, ""


def _cards_from_timeline(soup: BeautifulSoup, base_url: str) -> list[IlanCard]:
    """``ul#nav2`` — "TÜM İLANLAR" zaman çizelgesini ayrıştırır."""
    nav = soup.find("ul", id="nav2")
    if nav is None:
        return []

    cards: list[IlanCard] = []
    sira = 0
    for li in nav.find_all("li", recursive=False):
        yayin = _timeline_date(li)
        for a in li.find_all("a", href=DETAIL_PATTERN):
            m = DETAIL_PATTERN.search(a.get("href", ""))
            if m is None:
                continue
            p1 = a.find("p", class_="alt_p1")
            p2 = a.find("p", class_="alt_p2")
            if p1 is None or p2 is None:
                logger.debug(
                    "Kart yapısı tanınmadı (alt_p1/alt_p2 yok): %s", m.group(1)[:20]
                )
                continue
            kurum = _normalize_baslik(p1.get_text(strip=True))
            baslik, aralik = _split_aralik(p2)
            sira += 1
            cards.append(
                IlanCard(
                    kod=m.group(1),
                    kurum=kurum,
                    baslik=baslik,
                    tarih_str=aralik,
                    detay_url=urllib.parse.urljoin(base_url, a.get("href", "")),
                    kategori=classify_baslik(baslik) or "",
                    sira=sira,
                    yayin_tarihi=yayin,
                )
            )
    return cards


def _cards_from_manset(soup: BeautifulSoup, base_url: str) -> list[IlanCard]:
    """``div#manset`` — eski/alternatif manşet yapısını (``<h5>``) ayrıştırır."""
    manset = soup.find("div", id="manset")
    container = manset or soup

    cards: list[IlanCard] = []
    sira = 0
    for a in container.find_all("a", href=DETAIL_PATTERN):
        m = DETAIL_PATTERN.search(a.get("href", ""))
        if m is None:
            continue
        h5 = a.find("h5")
        if h5 is None:
            continue
        spans = h5.find_all("span")
        kurum = (
            _normalize_baslik(spans[0].get_text(strip=True)) if len(spans) > 0 else ""
        )
        baslik = (
            _normalize_baslik(spans[1].get_text(strip=True)) if len(spans) > 1 else ""
        )
        tarih_str = (
            _normalize_baslik(spans[2].get_text(strip=True)) if len(spans) > 2 else ""
        )
        sira += 1
        cards.append(
            IlanCard(
                kod=m.group(1),
                kurum=kurum,
                baslik=baslik,
                tarih_str=tarih_str,
                detay_url=urllib.parse.urljoin(base_url, a.get("href", "")),
                kategori=classify_baslik(baslik) or "",
                sira=sira,
            )
        )
    return cards


def parse_listing_html(html: str, base_url: str = LISTING_URL) -> list[IlanCard]:
    """
    Ana sayfa HTML'sini ayrıştırıp **yalnızca kapsam içi** IlanCard listesi döndürür.

    TÜM İLANLAR (``ul#nav2``) esas alınır; manşet yalnızca zaman çizelgesi
    bulunamazsa yedek olarak kullanılır. Aynı ilan iki yerde de görünürse
    (manşet ⊂ tüm ilanlar) kimlik, sayfa sırası ve kapsam kuralına göre
    tekilleştirilir.

    Kapsam: A Grubu, B Grubu ve Sözleşmeli Personel ilanları.
    İşçi, erbaş, astsubay, öğretim üyesi vb. ilanlar atlanır.

    Args:
        html: Ham HTML metni.
        base_url: Göreceli URL'leri mutlaklaştırmak için taban URL.

    Returns:
        Kapsam içi IlanCard listesi, sayfadaki sırayla. Aynı (kurum, başlık)
        yalnızca bir kez döner — geçici `kod` her istekte değiştiği için
        tekilleştirme kodla değil, ilanın kendi metniyle yapılır.
    """
    if not html.strip():
        return []

    soup = BeautifulSoup(html, "html.parser")

    raw = _cards_from_timeline(soup, base_url)
    kaynak = "TÜM İLANLAR"
    if not raw:
        raw = _cards_from_manset(soup, base_url)
        kaynak = "manşet"

    cards: list[IlanCard] = []
    seen_kods: set[str] = set()
    seen_ilanlar: set[tuple[str, str]] = set()
    skipped_kapsam = 0
    skipped_tekrar = 0

    for card in raw:
        if card.kod in seen_kods:
            continue
        seen_kods.add(card.kod)

        if not card.kategori:
            skipped_kapsam += 1
            logger.debug(
                "Kapsam dışı ilan atlandı: %s — %s", card.kurum[:30], card.baslik[:50]
            )
            continue

        # Manşet ⊂ TÜM İLANLAR: aynı kurum+başlık yalnızca bir kez alınır.
        anahtar = (card.kurum.casefold(), card.baslik.casefold())
        if anahtar in seen_ilanlar:
            skipped_tekrar += 1
            continue
        seen_ilanlar.add(anahtar)

        cards.append(card)

    logger.info(
        "%s: %d kapsam içi ilan kartı ayrıştırıldı (%d kapsam dışı, %d tekrar atlandı).",
        kaynak,
        len(cards),
        skipped_kapsam,
        skipped_tekrar,
    )
    return cards
