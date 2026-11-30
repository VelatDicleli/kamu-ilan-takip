"""
extractor/prompt.py

OpenRouter modeli için çoklu kadrolu sistem/kullanıcı prompt şablonları
ve JSON çıkarım yardımcısı.
"""

from __future__ import annotations

import json
import re
from typing import Any

from extractor.rules import RuleBasedFields

SYSTEM_PROMPT = """Sen Türkiye'deki kamu personeli alım ilanlarını analiz eden titiz bir veri çıkarım asistanısın.
Görevin: Verilen resmî ilan metninden yalnızca aşağıdaki çoklu kadro JSON şemasına uygun yapılandırılmış veri üretmektir.

KURALLAR (İHLAL EDİLEMEZ):
1. Yalnızca ilan metninde açıkça yazan bilgileri çıkar. Metinde olmayan hiçbir şartı, puanı, tarihi veya bölümü TAHMİN ETME; bilinmeyen alanlar için null kullan.
2. Çıktı YALNIZCA geçerli bir JSON nesnesi olmalıdır. JSON dışında açıklama, selamlama veya yorum yazma.
3. "kadrolar" listesi: Bir ilanda birden fazla kadro/ünvan olabilir (ör. Mühendis 4 kişi + İİBF Mezunu 5 kişi + Hemşire 2 kişi). Her kadroyu ayrı bir nesne olarak listele.
4. Kadro "Mühendis" ise ilanın kabul ettiği mühendislik dallarını (ör. "Bilgisayar Mühendisliği", "Elektrik-Elektronik Mühendisliği", "Makine Mühendisliği") tek tek yaz. Dal belirtilmemişse "bolum_belirsiz": true yap.
5. Kadro "İİBF mezunu" gibi geniş bir fakülte adı geçiyorsa, yalnızca ilan metninde sayılan bölümleri aynen yaz. İlanda yazmayan bölümü ekleme; belirsizse "bolum_belirsiz": true yap.
6. "İlgili bölümler", "benzeri bölümler" gibi muğlak ifadelerde de "bolum_belirsiz": true yap ve bölüm uydurma.
7. Her kadro için "dayanak_alintisi" alanına metinden kısa bir dayanak alıntısı yaz (yoksa null).
8. Tarihler YYYY-MM-DD formatında olmalıdır. Metinde yıl yoksa null bırak.
9. Kontenjan pozitif tam sayı (belirsizse null), puanlar 0-100 arasında sayı (yoksa null) olmalıdır.
10. "kadro_tipi" yalnızca şunlardan biri olabilir: "memur" | "sozlesmeli" | "surekli_isci" | "akademik" | "diger".
11. "guven" yalnızca şunlardan biri olabilir: "yuksek" | "orta" | "dusuk".

İSTENEN JSON ŞEMASI:
{
  "kurum": "string",
  "baslik": "string",
  "toplam_kontenjan": "integer | null",
  "basvuru_baslangic": "YYYY-MM-DD | null",
  "basvuru_bitis": "YYYY-MM-DD | null",
  "kadrolar": [
    {
      "unvan": "string",
      "kadro_tipi": "memur | sozlesmeli | surekli_isci | akademik | diger",
      "kontenjan": "integer | null",
      "kpss": { "var": "boolean", "puan_turu": "string | null", "asgari_puan": "number | null" },
      "yds": { "var": "boolean", "asgari_puan": "number | null" },
      "bolumler": ["string"],
      "bolum_belirsiz": "boolean",
      "dayanak_alintisi": "string | null",
      "guven": "yuksek | orta | dusuk"
    }
  ]
}"""


def build_user_prompt(
    ilan_text: str,
    *,
    kurum_hint: str = "",
    baslik_hint: str = "",
    rule_fields: RuleBasedFields | None = None,
    validation_error: str | None = None,
) -> str:
    """
    İlan metninden kullanıcı prompt'u oluşturur.
    Kural tabanlı ayrıştırılan alanları modele yardımcı bağlam olarak verir;
    yeniden deneme sırasında önceki doğrulama hatasını geri bildirir.
    """
    parts: list[str] = []
    kurum = (rule_fields.kurum if rule_fields else None) or kurum_hint or "-"
    baslik = (rule_fields.baslik if rule_fields else None) or baslik_hint or "-"

    meta_lines = [f"Kurum={kurum}", f"Başlık={baslik}"]
    if rule_fields and rule_fields.basvuru_baslangic:
        meta_lines.append(
            f"Başvuru Başlangıç (ön-ayrıştırma)={rule_fields.basvuru_baslangic.isoformat()}"
        )
    if rule_fields and rule_fields.basvuru_bitis:
        meta_lines.append(
            f"Başvuru Bitiş (ön-ayrıştırma)={rule_fields.basvuru_bitis.isoformat()}"
        )
    parts.append("Ön Bilgi: " + ", ".join(meta_lines))

    parts.append("İLAN METNİ:\n---\n" + ilan_text.strip() + "\n---")

    if validation_error:
        parts.append(
            "ÖNCEKİ ÇIKTI HATASI: Önceki JSON çıktın şu doğrulama hatasını verdi:\n"
            f"{validation_error}\n"
            "Lütfen bu hatayı düzelterek geçerli JSON nesnesini yeniden üret."
        )

    return "\n\n".join(parts)


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL | re.IGNORECASE)


def parse_json_response(raw_content: str) -> dict[str, Any]:
    """
    Model yanıtından JSON nesnesini ayıklar.
    Markdown kod bloğu (```json ... ```) veya çevreleyen metin varsa temizler.

    Raises:
        ValueError: Geçerli bir JSON nesnesi bulunamazsa.
    """
    text = raw_content.strip()
    if not text:
        raise ValueError("Model boş yanıt döndürdü.")

    # 1. Doğrudan JSON parse dene
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 2. Markdown code fence içinde ara
    fence_match = _JSON_FENCE_RE.search(text)
    if fence_match:
        try:
            parsed = json.loads(fence_match.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise ValueError(f"Kod bloğundaki JSON geçersiz: {exc}") from exc

    # 3. İlk '{' ile son '}' arasını dene
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise ValueError(f"Ayıklanan JSON geçersiz: {exc}") from exc

    raise ValueError("Yanıt içinde geçerli bir JSON nesnesi bulunamadı.")
