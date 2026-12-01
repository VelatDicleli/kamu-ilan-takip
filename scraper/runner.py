"""
scraper/runner.py

Uçtan uca tarama akışı (üretimde GitHub Actions tarafından `python -m scraper --once`
ile çağrılır):

1. SBB ana sayfasını çeker, kapsam içi ilan kartlarını ayrıştırır
2. DB'de olmayan ilanların PDF'ini indirir ve metnini çıkarır
3. OpenRouter ile yapılandırılmış çıkarım yapar (şema doğrulamalı)
4. Sonucu veritabanına yazar (idempotent upsert)
5. Yeni ilanlar için Telegram bildirimi gönderir
6. Toplama çalışmasını `scrape_runs` tablosuna kaydeder

Ağa çıkan tüm çağrılar `scraper/client.py` sarmalındaki zaman aşımı ve
yeniden deneme ayarlarını kullanır; OpenRouter çağrıları `extractor/client.py`
içinde kendi retry/kota korumasına sahiptir.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from db.models import Ilan
from db.repository import record_scrape_run, upsert_ilan_from_extraction
from db.session import SessionLocal
from extractor.budget import DailyBudgetTracker
from extractor.client import OpenRouterClient
from extractor.pipeline import extract_ilan
from extractor.rules import parse_date_range
from notifier.error_log import log_failure
from notifier.telegram import notify_new_ilanlar
from scraper.client import build_client, fetch_with_retry
from scraper.downloader import download_ilan
from scraper.identity import belge_anahtari
from scraper.listing import IlanCard, parse_listing_html
from scraper.storage import RAW_DATA_DIR, save_raw_ilan

logger = logging.getLogger(__name__)

LISTING_URL = "https://kamuilan.sbb.gov.tr/"


@dataclass
class ScanResult:
    """Bir tarama turunun özeti."""

    total_cards: int = 0
    yeni_ilanlar: list[Ilan] = field(default_factory=list)
    atlanan: int = 0
    # Son başvuru tarihi geçmiş — hiç işlenmedi (indirilmedi, özetlenmedi).
    suresi_gecti: int = 0
    hatalar: int = 0
    bütçe_doldu: bool = False

    @property
    def new_count(self) -> int:
        return len(self.yeni_ilanlar)


def _web_base_url() -> str | None:
    """Telegram mesajlarındaki özet bağlantıları için genel site adresi."""
    import os

    return os.getenv("WEB_BASE_URL", "").strip() or None


def _existing_belge_anahtarlari(db: Session) -> set[str]:
    """Veritabanında zaten kayıtlı ilanların kalıcı belge anahtarları."""
    from sqlalchemy import select

    return set(db.scalars(select(Ilan.belge_anahtari)).all())


def _refresh_kaynak_sira(
    db: Session,
    anahtar: str,
    sira: int,
    yayin_tarihi: date | None = None,
) -> None:
    """Zaten kayıtlı ilanın ana sayfa sırasını (ve varsa yayın tarihini) tazeler.

    Koşul yalnızca "sıra değişti mi" olsaydı, sırası zaten doğru olan ama
    yayın tarihi boş kayıtlar hiç güncellenmezdi. Bu yüzden alanlar ayrı
    ayrı ele alınır.
    """
    from sqlalchemy import or_, update

    if sira <= 0 and yayin_tarihi is None:
        return

    # Her alan kendi eksiklik koşuluyla güncellenir.
    if sira > 0:
        # Dikkat: `kaynak_sira != sira` NULL satırlarda NULL döner; IS NULL ayrıca sorulmalı.
        db.execute(
            update(Ilan)
            .where(
                Ilan.belge_anahtari == anahtar,
                or_(Ilan.kaynak_sira.is_(None), Ilan.kaynak_sira != sira),
            )
            .values(kaynak_sira=sira)
        )
    if yayin_tarihi is not None:
        db.execute(
            update(Ilan)
            .where(
                Ilan.belge_anahtari == anahtar,
                Ilan.yayın_tarihi.is_(None),
            )
            .values(yayın_tarihi=yayin_tarihi)
        )
    db.commit()


def run_scan_once(
    *,
    db: Session | None = None,
    client: OpenRouterClient | None = None,
    raw_data_dir: Path = RAW_DATA_DIR,
    notify: bool = True,
    budget_tracker: DailyBudgetTracker | None = None,
) -> ScanResult:
    """
    Tek bir tarama turu çalıştırır.

    Args:
        db: Kullanılacak oturum (test için verilebilir; verilmezse yeni açılır).
        client: LLM istemcisi (test için mock'lanabilir).
        raw_data_dir: Ham PDF metinlerinin kaydedileceği dizin.
        notify: Telegram bildirimi gönderilsin mi?
        budget_tracker: Günlük API bütçe takibi (paylaşılabilir).

    Returns:
        Tur özeti.
    """
    own_session = db is None
    session = db or SessionLocal()
    result = ScanResult()
    started_at = datetime.now(UTC)
    bugun = date.today()
    bu_yil = bugun.year

    tracker = budget_tracker or DailyBudgetTracker()

    try:
        existing = _existing_belge_anahtarlari(session)

        with build_client() as http:
            resp = fetch_with_retry(http, LISTING_URL)
            cards: list[IlanCard] = parse_listing_html(resp.text)
            result.total_cards = len(cards)

            # İlk çağrıda API anahtarı/model yoksa tüm tur başarısız olur:
            # erken ve tek seferde net hata veririz (istemci tembel oluşturulur).
            llm: OpenRouterClient | None = client

            for card in cards:
                try:
                    if llm is None:
                        llm = OpenRouterClient()

                    raw = download_ilan(http, card.kod, card.detay_url)
                    # KALICI KİMLİK: SBB'nin `kod` parametresi her istekte
                    # değiştiği için kimlik ilan metninden türetilir.
                    anahtar = belge_anahtari(raw.text)

                    if anahtar in existing:
                        result.atlanan += 1
                        # Sıra her turda değişebilir; mevcut kaydın sırasını
                        # tazele ki liste gerçek yayın sırasını yansıtsın.
                        _refresh_kaynak_sira(
                            session, anahtar, card.sira, card.yayin_tarihi
                        )
                        continue

                    # Son başvuru tarihi geçmiş ilanı hiç indirme/özetleme:
                    # yeni sayılmaz, API bütçesi harcanmaz.
                    _, basvuru_bitis = parse_date_range(
                        card.tarih_str, reference_year=bu_yil
                    )
                    if basvuru_bitis is not None and basvuru_bitis < bugun:
                        result.suresi_gecti += 1
                        logger.debug(
                            "Süresi geçmiş ilan atlandı: %s — %s (%s)",
                            card.kurum[:30],
                            card.baslik[:40],
                            basvuru_bitis,
                        )
                        continue

                    save_raw_ilan(raw, raw_data_dir)

                    extraction = extract_ilan(
                        raw.text,
                        llm,
                        kurum_hint=card.kurum,
                        baslik_hint=card.baslik,
                        card_tarih=card.tarih_str,
                        db=session,
                        budget_tracker=tracker,
                    )

                    if extraction.budget_exhausted:
                        result.bütçe_doldu = True
                        logger.warning(
                            "Günlük API bütçesi doldu; kalan ilanlar bir sonraki tura bırakıldı."
                        )
                        break

                    ilan = upsert_ilan_from_extraction(
                        session,
                        kod=card.kod,
                        belge_anahtari=anahtar,
                        detay_url=card.detay_url,
                        result=extraction,
                        card_kurum=card.kurum,
                        card_baslik=card.baslik,
                        kategori=card.kategori,
                        kaynak_sira=card.sira,
                        yayın_tarihi=card.yayin_tarihi,
                    )
                    existing.add(anahtar)
                    result.yeni_ilanlar.append(ilan)

                    if extraction.needs_review:
                        log_failure(
                            card.kod,
                            "extract",
                            extraction.error or "Şema doğrulaması başarısız",
                        )
                except Exception as exc:  # noqa: BLE001 — tek ilan turu durdurmamalı
                    result.hatalar += 1
                    logger.exception("İlan işlenemedi: %s", card.kod[:20])
                    log_failure(card.kod, "scrape", str(exc)[:300])
                    # Bir ilanın hatalı insert'i oturumu zehirlemesin:
                    # rollback yapmazsak sonraki tüm ilanlar PendingRollbackError verir.
                    session.rollback()

        if notify and result.yeni_ilanlar:
            notify_new_ilanlar(result.yeni_ilanlar, web_base_url=_web_base_url())

        record_scrape_run(
            session,
            success=True,
            new_count=result.new_count,
            started_at=started_at,
            finished_at=datetime.now(UTC),
        )
    except Exception as exc:
        logger.exception("Tarama turu başarısız.")
        try:
            record_scrape_run(
                session,
                success=False,
                new_count=result.new_count,
                error_message=str(exc)[:500],
                started_at=started_at,
                finished_at=datetime.now(UTC),
            )
        except Exception:  # noqa: BLE001 — kayıt hatası asıl hatayı gölgelemesin
            logger.exception("Başarısız çalışma kaydı yazılamadı.")
        raise
    finally:
        if own_session:
            session.close()

    logger.info(
        "Tarama tamamlandı: %d kart, %d yeni, %d atlanan, %d süresi geçmiş, %d hata",
        result.total_cards,
        result.new_count,
        result.atlanan,
        result.suresi_gecti,
        result.hatalar,
    )
    return result
