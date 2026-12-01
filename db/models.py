"""
db/models.py

SQLAlchemy ORM modelleri (SQLite ve PostgreSQL uyumlu).

İki ana tablo:
  - ilanlar : ilan düzeyi meta veri (kurum, başlık, tarihler, durum)
  - kadrolar : ilana bağlı kadro kırılımları (ünvan, kontenjan, KPSS/YDS, bölümler)
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Tüm ORM modellerinin taban sınıfı."""


class Ilan(Base):
    """Kamu personel alım ilanı — ilan düzeyi meta veri."""

    __tablename__ = "ilanlar"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # SBB'nin geçici erişim kodu — kalıcı kimlik DEĞİL (her istekte değişir).
    # Idempotency bu alan üzerinden yapılmaz; yalnızca son görülen URL için saklanır.
    kod: Mapped[str] = mapped_column(String(512), index=True, nullable=False)
    # Kalıcı kimlik: sha256(normalize(ilan metni)) — "sha256:" önekli.
    # Aynı ilan → aynı anahtar. Bkz. scraper/identity.py
    belge_anahtari: Mapped[str] = mapped_column(
        String(80), unique=True, index=True, nullable=False
    )
    detay_url: Mapped[str] = mapped_column(String(512), nullable=False)

    kurum: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    baslik: Mapped[str] = mapped_column(String(512), nullable=False)
    # "a_grubu" | "b_grubu" | "sozlesmeli"
    kategori: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    yayın_tarihi: Mapped[date | None] = mapped_column(Date, nullable=True)
    # SBB ana sayfadaki sıra (1 = en üstteki/en yeni ilan). Liste sıralaması
    # buna göre yapılır; SBB `yayın_tarihi` vermediği için "en yeni" sinyali budur.
    kaynak_sira: Mapped[int | None] = mapped_column(Integer, nullable=True)

    toplam_kontenjan: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kontenjan_uyumsuz: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )

    basvuru_baslangic: Mapped[date | None] = mapped_column(Date, nullable=True)
    basvuru_bitis: Mapped[date | None] = mapped_column(Date, index=True, nullable=True)

    # Durum: "bekliyor" | "islendi" | "inceleme_bekliyor" | "kapandi"
    status: Mapped[str] = mapped_column(
        String(32), index=True, default="bekliyor", nullable=False
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    # İlişki: bir ilana ait kadrolar
    kadrolar: Mapped[list[Kadro]] = relationship(
        "Kadro",
        back_populates="ilan",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class Kadro(Base):
    """Bir ilana ait kadro kırılımı."""

    __tablename__ = "kadrolar"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ilan_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("ilanlar.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    unvan: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    kadro_tipi: Mapped[str | None] = mapped_column(String(64), nullable=True)
    kontenjan: Mapped[int | None] = mapped_column(Integer, nullable=True)

    kpss_var: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # "KPSS P19, KPSS P24, ..." gibi uzun çoklu puan türleri gelebilir
    kpss_puan_turu: Mapped[str | None] = mapped_column(String(255), nullable=True)
    kpss_asgari_puan: Mapped[float | None] = mapped_column(Float, nullable=True)

    yds_var: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    yds_asgari_puan: Mapped[float | None] = mapped_column(Float, nullable=True)

    bolumler: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    bolum_belirsiz: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    dayanak_alintisi: Mapped[str | None] = mapped_column(Text, nullable=True)
    guven: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # İlişki: bu kadronun ait olduğu ilan
    ilan: Mapped[Ilan] = relationship("Ilan", back_populates="kadrolar")

    # İlişki: kadronun meslek alanı etiketleri (çoklu etiket)
    meslek_kayitlari: Mapped[list[KadroMeslek]] = relationship(
        "KadroMeslek",
        back_populates="kadro",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="KadroMeslek.meslek_alani",
    )

    @property
    def meslek_alanlari(self) -> list[str]:
        """Kadronun ait olduğu meslek alanları (deterministik sırada)."""
        return sorted({kayit.meslek_alani for kayit in self.meslek_kayitlari})


class KadroMeslek(Base):
    """Kadro ile meslek alanı arasındaki bağlantı (çoklu etiket)."""

    __tablename__ = "kadro_meslekleri"

    kadro_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("kadrolar.id", ondelete="CASCADE"),
        primary_key=True,
    )
    meslek_alani: Mapped[str] = mapped_column(String(32), primary_key=True, index=True)

    kadro: Mapped[Kadro] = relationship("Kadro", back_populates="meslek_kayitlari")


class ScrapeRun(Base):
    """Periyodik toplama çalışmalarının izleme kaydı."""

    __tablename__ = "scrape_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    finished_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    success: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    new_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class ExtractionCache(Base):
    """İlan metni SHA-256 özetine göre veritabanı çıkarım önbelleği."""

    __tablename__ = "extraction_cache"

    text_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    result_json: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )


class DailyApiUsage(Base):
    """UTC günlük OpenRouter istek sayacı (bütçe takibi için)."""

    __tablename__ = "daily_api_usage"

    usage_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    request_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )
