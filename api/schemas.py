"""
api/schemas.py

FastAPI yanıt şemaları — çoklu kadro desteği.
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, computed_field


class KadroOut(BaseModel):
    """Tek bir kadro kırılımı — API yanıtı."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    unvan: str
    kadro_tipi: str | None = None
    kontenjan: int | None = None
    kpss_var: bool | None = None
    kpss_puan_turu: str | None = None
    kpss_asgari_puan: float | None = None
    yds_var: bool | None = None
    yds_asgari_puan: float | None = None
    bolumler: list[str] = []
    meslek_alanlari: list[str] = []
    bolum_belirsiz: bool = False
    dayanak_alintisi: str | None = None
    guven: str | None = None


class IlanSummary(BaseModel):
    """İlan listesi kartı — kadrolarıyla iç içe."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kod: str
    belge_anahtari: str
    detay_url: str
    kurum: str
    baslik: str
    kategori: str | None = None
    yayın_tarihi: date | None = None
    toplam_kontenjan: int | None = None
    kontenjan_uyumsuz: bool = False
    basvuru_baslangic: date | None = None
    basvuru_bitis: date | None = None
    status: str
    kadrolar: list[KadroOut] = []

    @computed_field  # type: ignore[prop-decorator]
    @property
    def kalan_gun(self) -> int | None:
        """Son başvuruya kalan gün sayısı (geçmişse 0, tarih yoksa None)."""
        if self.basvuru_bitis is None:
            return None
        delta = (self.basvuru_bitis - date.today()).days
        return max(delta, 0)


class IlanDetail(IlanSummary):
    """Tek bir ilan için ayrıntılı yanıt şeması."""

    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class IlanListResponse(BaseModel):
    """Sayfalı ilan listesi yanıtı."""

    total: int
    limit: int
    offset: int
    items: list[IlanSummary]
