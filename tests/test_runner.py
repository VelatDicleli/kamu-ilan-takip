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


def _mock_http() -> MagicMock:
    """build_client() bağlam yöneticisi yerine geçen sahte istemci."""
    http = MagicMock()
    return http


class TestRunScanOnce:
    def test_yeni_ilanlar_yazilir_ve_karne_doner(
        self, db_session: Session, tmp_path: Path
    ) -> None:
        raw = MagicMock()
        raw.text = "Bu bir yeterince uzun ilan metnidir, en az otuz karakter olmalı. " * 2

        with (
            patch("scraper.runner.build_client") as mock_build,
            patch(
                "scraper.runner.fetch_with_retry",
                return_value=_FakeResponse(LISTING_HTML),
            ),
            patch("scraper.runner.download_ilan", return_value=raw),
            patch("scraper.runner.save_raw_ilan"),
            patch("scraper.runner.extract_ilan", return_value=_extraction()),
            patch("scraper.runner.OpenRouterClient"),
            patch("scraper.runner.notify_new_ilanlar") as mock_notify,
        ):
            mock_build.return_value.__enter__.return_value = _mock_http()
            result = run_scan_once(
                db=db_session, raw_data_dir=tmp_path, notify=True
            )

        assert result.total_cards == 2
        assert result.new_count == 2
        assert db_session.scalar(select(func.count()).select_from(Ilan)) == 2
        mock_notify.assert_called_once()

        run = db_session.scalar(select(ScrapeRun))
        assert run is not None
        assert run.success is True
        assert run.new_count == 2

    def test_mevcut_ilanlar_atlanir(
        self, db_session: Session, tmp_path: Path
    ) -> None:
        upsert_ilan_from_extraction(
            db_session,
            kod="kod-1",
            detay_url="https://x/1",
            result=_extraction(),
        )

        with (
            patch("scraper.runner.build_client"),
            patch(
                "scraper.runner.fetch_with_retry",
                return_value=_FakeResponse(LISTING_HTML),
            ),
            patch("scraper.runner.download_ilan") as mock_download,
            patch("scraper.runner.save_raw_ilan"),
            patch("scraper.runner.extract_ilan", return_value=_extraction()),
            patch("scraper.runner.OpenRouterClient"),
            patch("scraper.runner.notify_new_ilanlar") as mock_notify,
        ):
            result = run_scan_once(db=db_session, raw_data_dir=tmp_path)

        # kod-1 zaten var → sadece kod-2 indirilir
        assert result.atlanan == 1
        assert result.new_count == 1
        assert mock_download.call_count == 1
        mock_notify.assert_called_once()

    def test_tek_ilan_hatasi_turu_durdurmaz(
        self, db_session: Session, tmp_path: Path
    ) -> None:
        def _download(_http: object, kod: str, _url: str) -> MagicMock:
            if kod == "kod-1":
                raise ValueError("bozuk PDF")
            raw = MagicMock()
            raw.text = "Yeterince uzun bir ilan metni, en az otuz karakter olmalı. " * 2
            return raw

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

    def test_butce_dolunca_durur(
        self, db_session: Session, tmp_path: Path
    ) -> None:
        raw = MagicMock()
        raw.text = "Yeterince uzun bir ilan metni, en az otuz karakter olmalı. " * 2
        exhausted = ExtractionResult(
            data=None, budget_exhausted=True, error="bütçe", attempts=0
        )

        with (
            patch("scraper.runner.build_client"),
            patch(
                "scraper.runner.fetch_with_retry",
                return_value=_FakeResponse(LISTING_HTML),
            ),
            patch("scraper.runner.download_ilan", return_value=raw),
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
        raw = MagicMock()
        raw.text = "Yeterince uzun bir ilan metni, en az otuz karakter olmalı. " * 2
        with (
            patch("scraper.runner.build_client"),
            patch(
                "scraper.runner.fetch_with_retry",
                return_value=_FakeResponse(LISTING_HTML),
            ),
            patch("scraper.runner.download_ilan", return_value=raw),
            patch("scraper.runner.save_raw_ilan"),
            patch("scraper.runner.extract_ilan", return_value=_extraction()),
            patch("scraper.runner.OpenRouterClient"),
            patch("scraper.runner.notify_new_ilanlar") as mock_notify,
        ):
            run_scan_once(db=db_session, raw_data_dir=tmp_path, notify=False)
        mock_notify.assert_not_called()
