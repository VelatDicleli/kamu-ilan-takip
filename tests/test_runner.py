"""
tests/test_runner.py

Uçtan uca tarama akışı (scraper/runner.py) testleri.
Tamamen ağsızdır: HTTP, PDF indirme ve LLM çağrıları mock'lanır.
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).parent.parent))

from db.models import Base, Ilan, ScrapeRun
from db.repository import upsert_ilan_from_extraction
from db.session import create_engine_from_url
from extractor.schemas import ExtractionResult, IlanExtraction
from scraper.identity import belge_anahtari
from scraper.runner import run_scan_once

LISTING_HTML = """
<html><body>
  <a href="ilanDetay.aspx?kod=kod-1">
    <h5><span>Örnek Kurum</span><span>Sözleşmeli Mühendis Alımı</span><span>1-15 Aralık</span></h5>
  </a>
  <a href="ilanDetay.aspx?kod=kod-2">
    <h5><span>İkinci Kurum</span><span>Memur Alımı</span><span>1-15 Aralık</span></h5>
  </a>
</body></html>
"""


def _extraction(kurum: str = "Örnek Kurum") -> ExtractionResult:
    today = date.today()
    data = IlanExtraction.model_validate(
        {
            "kurum": kurum,
            "baslik": "Personel Alım İlanı",
            "toplam_kontenjan": 4,
            "basvuru_baslangic": (today - timedelta(days=1)).isoformat(),
            "basvuru_bitis": (today + timedelta(days=10)).isoformat(),
            "kadrolar": [
                {
                    "unvan": "Yazılım Mühendisi",
                    "kadro_tipi": "sozlesmeli",
                    "kontenjan": 4,
                    "kpss": {"var": True, "puan_turu": "P3", "asgari_puan": 70.0},
                    "yds": {"var": False, "asgari_puan": None},
                    "bolumler": ["Bilgisayar Mühendisliği"],
                    "bolum_belirsiz": False,
                    "guven": "yuksek",
                }
            ],
        }
    )
    return ExtractionResult(data=data, needs_review=False, model="mock")


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    engine = create_engine_from_url(f"sqlite:///{tmp_path / 'runner.db'}")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


class _FakeResponse:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeRaw:
    """download_ilan yerine geçen sahte ham ilan.

    `text` her ilan için farklıdır; böylece belge anahtarları gerçek hayattaki
    gibi içerikten türetilir.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.kod = ""
        self.detay_url = ""
        self.pdf_bytes = b""
        self.pdf_sha256 = ""
        self.page_count = 1
        self.ocr_needed = False
        self.belge_anahtari = belge_anahtari(text)


def _raw_for(kod: str) -> _FakeRaw:
    return _FakeRaw(f"{kod} için yeterince uzun ilan metni, en az otuz karakter. " * 2)


def _mock_http() -> MagicMock:
    """build_client() bağlam yöneticisi yerine geçen sahte istemci."""
    http = MagicMock()
    return http


class TestRunScanOnce:
    def test_yeni_ilanlar_yazilir_ve_karne_doner(
        self, db_session: Session, tmp_path: Path
    ) -> None:
        with (
            patch("scraper.runner.build_client") as mock_build,
            patch(
                "scraper.runner.fetch_with_retry",
                return_value=_FakeResponse(LISTING_HTML),
            ),
            patch(
                "scraper.runner.download_ilan",
                side_effect=lambda _http, kod, _url: _raw_for(kod),
            ),
            patch("scraper.runner.save_raw_ilan"),
            patch("scraper.runner.extract_ilan", return_value=_extraction()),
            patch("scraper.runner.OpenRouterClient"),
            patch("scraper.runner.notify_new_ilanlar") as mock_notify,
        ):
            mock_build.return_value.__enter__.return_value = _mock_http()
            result = run_scan_once(db=db_session, raw_data_dir=tmp_path, notify=True)

        assert result.total_cards == 2
        assert result.new_count == 2
        assert db_session.scalar(select(func.count()).select_from(Ilan)) == 2
        mock_notify.assert_called_once()

        run = db_session.scalar(select(ScrapeRun))
        assert run is not None
        assert run.success is True
        assert run.new_count == 2

    def test_ayni_ilan_iki_kez_eklenmez_kod_degisse_bile(
        self, db_session: Session, tmp_path: Path
    ) -> None:
        """SBB kodu her taramada değişse bile aynı ilan tekrar eklenmemeli."""
        # Önceki turda kaydedilmiş ilan: belge anahtarı ilan metninden türetilir.
        upsert_ilan_from_extraction(
            db_session,
            kod="eski-gecici-kod",
            belge_anahtari=belge_anahtari(_raw_for("kod-1").text),
            detay_url="https://x/1",
            result=_extraction(),
        )

        with (
            patch("scraper.runner.build_client"),
            patch(
                "scraper.runner.fetch_with_retry",
                return_value=_FakeResponse(LISTING_HTML),
            ),
            patch(
                "scraper.runner.download_ilan",
                side_effect=lambda _http, kod, _url: _raw_for(kod),
            ),
            patch("scraper.runner.save_raw_ilan"),
            patch("scraper.runner.extract_ilan", return_value=_extraction()),
            patch("scraper.runner.OpenRouterClient"),
            patch("scraper.runner.notify_new_ilanlar") as mock_notify,
        ):
            result = run_scan_once(db=db_session, raw_data_dir=tmp_path)

        # kod-1'in belgesi zaten var → yalnızca kod-2 yeni
        assert result.atlanan == 1
        assert result.new_count == 1
        assert db_session.scalar(select(func.count()).select_from(Ilan)) == 2
        mock_notify.assert_called_once()

    def test_ayni_belge_ayni_turda_tekrarlanirsa_tek_kayit(
        self, db_session: Session, tmp_path: Path
    ) -> None:
        """Aynı turda iki kod aynı PDF'e düşerse veritabanına tek kayıt yazılmalı."""
        with (
            patch("scraper.runner.build_client"),
            patch(
                "scraper.runner.fetch_with_retry",
                return_value=_FakeResponse(LISTING_HTML),
            ),
            patch(
                "scraper.runner.download_ilan",
                return_value=_raw_for("tek-belge"),
            ),
            patch("scraper.runner.save_raw_ilan"),
            patch("scraper.runner.extract_ilan", return_value=_extraction()),
            patch("scraper.runner.OpenRouterClient"),
            patch("scraper.runner.notify_new_ilanlar"),
        ):
            result = run_scan_once(db=db_session, raw_data_dir=tmp_path)

        assert result.new_count == 1
        assert result.atlanan == 1
        assert db_session.scalar(select(func.count()).select_from(Ilan)) == 1

    def test_tek_ilan_hatasi_turu_durdurmaz(
        self, db_session: Session, tmp_path: Path
    ) -> None:
        def _download(_http: object, kod: str, _url: str) -> _FakeRaw:
            if kod == "kod-1":
                raise ValueError("bozuk PDF")
            return _raw_for(kod)

        with (
            patch("scraper.runner.build_client"),
            patch(
                "scraper.runner.fetch_with_retry",
                return_value=_FakeResponse(LISTING_HTML),
            ),
            patch("scraper.runner.download_ilan", side_effect=_download),
            patch("scraper.runner.save_raw_ilan"),
            patch("scraper.runner.extract_ilan", return_value=_extraction()),
            patch("scraper.runner.OpenRouterClient"),
            patch("scraper.runner.notify_new_ilanlar"),
            patch("scraper.runner.log_failure"),
        ):
            result = run_scan_once(db=db_session, raw_data_dir=tmp_path)

        assert result.hatalar == 1
        assert result.new_count == 1
        assert db_session.scalar(select(func.count()).select_from(Ilan)) == 1

    def test_butce_dolunca_durur(self, db_session: Session, tmp_path: Path) -> None:
        exhausted = ExtractionResult(
            data=None, budget_exhausted=True, error="bütçe", attempts=0
        )

        with (
            patch("scraper.runner.build_client"),
            patch(
                "scraper.runner.fetch_with_retry",
                return_value=_FakeResponse(LISTING_HTML),
            ),
            patch(
                "scraper.runner.download_ilan",
                side_effect=lambda _http, kod, _url: _raw_for(kod),
            ),
            patch("scraper.runner.save_raw_ilan"),
            patch("scraper.runner.extract_ilan", return_value=exhausted),
            patch("scraper.runner.OpenRouterClient"),
            patch("scraper.runner.notify_new_ilanlar") as mock_notify,
        ):
            result = run_scan_once(db=db_session, raw_data_dir=tmp_path)

        assert result.bütçe_doldu is True
        assert result.new_count == 0
        mock_notify.assert_not_called()

    def test_notify_kapaliysa_gonderilmez(
        self, db_session: Session, tmp_path: Path
    ) -> None:
        with (
            patch("scraper.runner.build_client"),
            patch(
                "scraper.runner.fetch_with_retry",
                return_value=_FakeResponse(LISTING_HTML),
            ),
            patch(
                "scraper.runner.download_ilan",
                side_effect=lambda _http, kod, _url: _raw_for(kod),
            ),
            patch("scraper.runner.save_raw_ilan"),
            patch("scraper.runner.extract_ilan", return_value=_extraction()),
            patch("scraper.runner.OpenRouterClient"),
            patch("scraper.runner.notify_new_ilanlar") as mock_notify,
        ):
            run_scan_once(db=db_session, raw_data_dir=tmp_path, notify=False)
        mock_notify.assert_not_called()
