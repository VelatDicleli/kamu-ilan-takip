"""
extractor/schemas.py

LLM çıktısı için Pydantic şema ve mantık doğrulama modelleri.
Model çıktısı hiçbir zaman doğrudan yayınlanmaz; önce bu şemadan geçer.

Çoklu kadro desteği: bir ilan birden fazla Kadro içerebilir.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

KadroTipi = Literal["memur", "sozlesmeli", "surekli_isci", "akademik", "diger"]
GuvenSeviyesi = Literal["yuksek", "orta", "dusuk"]


class KpssRequirement(BaseModel):
    """KPSS şartı bilgileri."""

    var: bool
    puan_turu: str | None = None
    asgari_puan: float | None = Field(default=None, ge=0.0, le=100.0)

    @field_validator("puan_turu", mode="before")
    @classmethod
    def _clean_puan_turu(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text if text else None


class YdsRequirement(BaseModel):
    """YDS / yabancı dil şartı bilgileri."""

    var: bool
    asgari_puan: float | None = Field(default=None, ge=0.0, le=100.0)


class Kadro(BaseModel):
    """
    Tek bir kadro/ünvan kırılımı.

    Bir ilanda birden fazla kadro olabilir (ör. Mühendis 4 kişi + Hemşire 2 kişi).
    """

    unvan: str = Field(min_length=1)
    kadro_tipi: KadroTipi
    kontenjan: int | None = Field(default=None, gt=0)
    kpss: KpssRequirement
    yds: YdsRequirement
    bolumler: list[str] = Field(default_factory=list)
    bolum_belirsiz: bool = False
    dayanak_alintisi: str | None = None  # ilan metnindeki kısa alıntı
    guven: GuvenSeviyesi = "orta"

    @field_validator("bolumler", mode="before")
    @classmethod
    def _clean_bolumler(cls, value: object) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise TypeError("bolumler bir liste olmalıdır.")
        cleaned: list[str] = []
        for item in value:
            text = str(item).strip()
            if text and text not in cleaned:
                cleaned.append(text)
        return cleaned


class IlanExtraction(BaseModel):
    """İlan metninden çıkarılan doğrulanmış yapısal veri (çoklu kadro)."""

    kurum: str = Field(min_length=1)
    baslik: str = Field(min_length=1)
    toplam_kontenjan: int | None = Field(default=None, gt=0)
    basvuru_baslangic: date | None = None
    basvuru_bitis: date | None = None
    kadrolar: list[Kadro] = Field(default_factory=list, min_length=1)

    @model_validator(mode="after")
    def _validate_business_rules(self) -> IlanExtraction:
        """Mantık kontrolleri: tarih sırası ve kadro toplamı tutarlılığı."""
        if (
            self.basvuru_baslangic is not None
            and self.basvuru_bitis is not None
            and self.basvuru_bitis < self.basvuru_baslangic
        ):
            raise ValueError(
                f"basvuru_bitis ({self.basvuru_bitis}) "
                f"basvuru_baslangic ({self.basvuru_baslangic}) tarihinden önce olamaz."
            )

        # Kadro kontenjanları toplamı vs. toplam_kontenjan kontrolü
        # (hepsi null değilse kontrol et)
        if self.toplam_kontenjan is not None:
            kadro_toplam = sum(
                k.kontenjan for k in self.kadrolar if k.kontenjan is not None
            )
            if kadro_toplam > 0 and kadro_toplam != self.toplam_kontenjan:
                # Tutarsızlık var — alanı None bırakıp dışarıda işaretlenecek
                # (ValueError fırlatmak yerine flag; repository kontrol eder)
                object.__setattr__(self, "_kontenjan_uyumsuz", True)
            else:
                object.__setattr__(self, "_kontenjan_uyumsuz", False)
        else:
            object.__setattr__(self, "_kontenjan_uyumsuz", False)

        return self

    @property
    def kontenjan_uyumsuz(self) -> bool:
        """Kadro toplamı ile toplam_kontenjan arasında tutarsızlık varsa True."""
        return bool(getattr(self, "_kontenjan_uyumsuz", False))


class ExtractionResult(BaseModel):
    """Çıkarım sürecinin nihai sonucu (başarılı, bekliyor veya inceleme bekliyor)."""

    data: IlanExtraction | None = None
    needs_review: bool = False
    budget_exhausted: bool = False
    error: str | None = None
    from_cache: bool = False
    model: str | None = None
    attempts: int = 1
