"""
extractor/rules.py

Kural tabanlı alan ayrıştırıcı (regex + kart meta verisi).
Başvuru tarihleri, kurum adı ve ilan numarasını mümkün olduğunca LLM'e
sormadan çıkarır; böylece OpenRouter ücretsiz kota tüketimi azalır.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

TR_MONTHS: dict[str, int] = {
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

# Örn: "07.12.2026 - 11.12.2026" veya "30/11/2026 - 15/12/2026"
_NUMERIC_RANGE_RE = re.compile(
    r"(\d{1,2})[./](\d{1,2})[./](\d{4})\s*[-–—]\s*(\d{1,2})[./](\d{1,2})[./](\d{4})"
)

# Örn: "30 Kasım 2026 - 15 Aralık 2026" veya "30 Kasım - 15 Aralık"
_TR_MONTH_PATTERN = "|".join(TR_MONTHS.keys())
_TEXT_RANGE_RE = re.compile(
    rf"(\d{{1,2}})\s+({_TR_MONTH_PATTERN})(?:\s+(\d{{4}}))?\s*[-–—]\s*(\d{{1,2}})\s+({_TR_MONTH_PATTERN})(?:\s+(\d{{4}}))?",
    re.IGNORECASE,
)

# Örn: "(2026-02)" veya "İlan No: 2026/15"
_ILAN_NO_RE = re.compile(
    r"(?:İlan\s*(?:No|Numarası|Kodu)\s*[:#]?\s*([A-Z0-9/-]{3,20})|\((\d{4}[-/]\d{1,4})\))",
    re.IGNORECASE,
)


@dataclass(slots=True)
class RuleBasedFields:
    """Kural tabanlı ayrıştırılan ilan düzeyi ön alanlar."""

    kurum: str | None = None
    baslik: str | None = None
    ilan_no: str | None = None
    basvuru_baslangic: date | None = None
    basvuru_bitis: date | None = None


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_date_range(
    text: str, *, reference_year: int | None = None
) -> tuple[date | None, date | None]:
    """Metin veya kart tarih aralığından (baslangic, bitis) döndürür."""
    if not text:
        return None, None

    num_match = _NUMERIC_RANGE_RE.search(text)
    if num_match:
        d1, m1, y1, d2, m2, y2 = (int(g) for g in num_match.groups())
        start = _safe_date(y1, m1, d1)
        end = _safe_date(y2, m2, d2)
        if start and end and end >= start:
            return start, end

    txt_match = _TEXT_RANGE_RE.search(text)
    if txt_match:
        d1_s, m1_s, y1_s, d2_s, m2_s, y2_s = txt_match.groups()
        m1 = TR_MONTHS.get(m1_s.lower())
        m2 = TR_MONTHS.get(m2_s.lower())
        if m1 and m2:
            year_default = reference_year or date.today().year
            y2 = int(y2_s) if y2_s else (int(y1_s) if y1_s else year_default)
            y1 = int(y1_s) if y1_s else (y2 - 1 if m1 > m2 else y2)
            start = _safe_date(y1, m1, int(d1_s))
            end = _safe_date(y2, m2, int(d2_s))
            if start and end and end >= start:
                return start, end

    return None, None


def parse_rule_based_fields(
    ilan_text: str,
    *,
    card_kurum: str = "",
    card_baslik: str = "",
    card_tarih: str = "",
    reference_year: int | None = None,
) -> RuleBasedFields:
    """
    Kart meta verisi ve ham ilan metninden kurum, başlık, ilan no ve
    başvuru tarihlerini kural tabanlı olarak çıkarır.
    """
    lines = [ln.strip() for ln in ilan_text.splitlines() if ln.strip()]

    kurum = card_kurum.strip() or None
    if kurum is None and lines:
        first_line = lines[0].rstrip(":")
        if 3 <= len(first_line) <= 160:
            kurum = first_line

    baslik = card_baslik.strip() or None
    if baslik is None and len(lines) >= 2:
        second_line = lines[1]
        if 3 <= len(second_line) <= 200:
            baslik = second_line

    ilan_no: str | None = None
    no_match = _ILAN_NO_RE.search(ilan_text[:1500])
    if no_match:
        ilan_no = (no_match.group(1) or no_match.group(2) or "").strip() or None

    # Önce kart tarihi, yoksa metnin ilk kısmında tarih aralığı ara
    start, end = parse_date_range(card_tarih, reference_year=reference_year)
    if start is None and end is None:
        start, end = parse_date_range(
            ilan_text[:4000], reference_year=reference_year
        )

    return RuleBasedFields(
        kurum=kurum,
        baslik=baslik,
        ilan_no=ilan_no,
        basvuru_baslangic=start,
        basvuru_bitis=end,
    )
