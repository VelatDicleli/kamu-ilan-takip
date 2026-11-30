"""
tests/test_budget_and_client.py

R3 testleri: OpenRouter istemcisi (openai SDK), 429 üstel bekleme (max 2 deneme),
UTC günlük bütçe sayacı (%90 sınırı) ve veritabanı önbelleği.
Tamamen ağsızdır; mock yanıtlar ve geçici SQLite kullanır.
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
from openai import AuthenticationError, RateLimitError
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).parent.parent))

from db.models import Base, ExtractionCache
from db.session import create_engine_from_url
from extractor.budget import DailyBudgetTracker
from extractor.cache import (
    load_cached_extraction_db,
    save_cached_extraction_db,
)
from extractor.client import OpenRouterClient, OpenRouterConfigError
from extractor.schemas import IlanExtraction


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_r3.db"
    engine = create_engine_from_url(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _fake_completion(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))]
    )


def _make_rate_limit_error() -> RateLimitError:
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    resp = httpx.Response(status_code=429, request=req)
    return RateLimitError("Rate limit exceeded", response=resp, body=None)


def _make_auth_error() -> AuthenticationError:
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    resp = httpx.Response(status_code=401, request=req)
    return AuthenticationError("Invalid API key", response=resp, body=None)


# ---------------------------------------------------------------------------
# OpenRouterClient testleri
# ---------------------------------------------------------------------------


class TestOpenRouterClient:
    def test_eksik_api_key_hata_verir(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        monkeypatch.setenv("OPENROUTER_MODEL", "nvidia/nemotron-3.5-super-vl:free")
        with pytest.raises(OpenRouterConfigError, match="OPENROUTER_API_KEY"):
            OpenRouterClient(api_key="", model="nvidia/nemotron-3.5-super-vl:free")

    def test_eksik_model_hata_verir(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
        monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
        with pytest.raises(OpenRouterConfigError, match="OPENROUTER_MODEL"):
            OpenRouterClient(api_key="test-key", model="")

    def test_basarili_cagri_ve_sayac(self) -> None:
        attempts = 0

        def _on_attempt() -> None:
            nonlocal attempts
            attempts += 1

        client = OpenRouterClient(
            api_key="test-key",
            model="nvidia/nemotron-3.5-super-vl:free",
            on_attempt=_on_attempt,
        )
        with patch.object(
            client._client.chat.completions,
            "create",
            return_value=_fake_completion('{"ok": true}'),
        ) as mock_create:
            out = client.complete("sys", "user")

        assert out == '{"ok": true}'
        assert attempts == 1
        assert mock_create.call_count == 1

    def test_429_ustel_bekleme_ve_ikinci_denemede_basari(self) -> None:
        attempts = 0

        def _on_attempt() -> None:
            nonlocal attempts
            attempts += 1

        client = OpenRouterClient(
            api_key="test-key",
            model="nvidia/nemotron-3.5-super-vl:free",
            on_attempt=_on_attempt,
        )
        mock_create = MagicMock(
            side_effect=[_make_rate_limit_error(), _fake_completion('{"ok": true}')]
        )
        with (
            patch.object(client._client.chat.completions, "create", mock_create),
            patch("extractor.client.time.sleep") as mock_sleep,
        ):
            out = client.complete("sys", "user")

        assert out == '{"ok": true}'
        assert attempts == 2
        assert mock_create.call_count == 2
        mock_sleep.assert_called_once_with(2.0)

    def test_429_en_fazla_2_deneme_sonra_durur(self) -> None:
        attempts = 0

        def _on_attempt() -> None:
            nonlocal attempts
            attempts += 1

        client = OpenRouterClient(
            api_key="test-key",
            model="nvidia/nemotron-3.5-super-vl:free",
            on_attempt=_on_attempt,
        )
        mock_create = MagicMock(side_effect=_make_rate_limit_error())
        with (
            patch.object(client._client.chat.completions, "create", mock_create),
            patch("extractor.client.time.sleep") as mock_sleep,
            pytest.raises(RateLimitError),
        ):
            client.complete("sys", "user")

        assert attempts == 2
        assert mock_create.call_count == 2
        mock_sleep.assert_called_once_with(2.0)

    def test_kalici_401_hatada_yeniden_deneme_yapmaz(self) -> None:
        attempts = 0

        def _on_attempt() -> None:
            nonlocal attempts
            attempts += 1

        client = OpenRouterClient(
            api_key="bad-key",
            model="nvidia/nemotron-3.5-super-vl:free",
            on_attempt=_on_attempt,
        )
        mock_create = MagicMock(side_effect=_make_auth_error())
        with (
            patch.object(client._client.chat.completions, "create", mock_create),
            pytest.raises(AuthenticationError),
        ):
            client.complete("sys", "user")

        assert attempts == 1
        assert mock_create.call_count == 1


# ---------------------------------------------------------------------------
# UTC Günlük Bütçe Sayacı testleri
# ---------------------------------------------------------------------------


class TestDailyBudgetTracker:
    def test_yuzde_90_siniri_ve_utc_gun_sifirlamasi(
        self, db_session: Session
    ) -> None:
        tracker = DailyBudgetTracker(daily_limit=50, threshold_ratio=0.90)
        assert tracker.soft_limit == 45

        day1 = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
        assert tracker.can_make_request(db_session, now_utc=day1) is True

        # 44 istek -> hâlâ izin var
        tracker.record_request(db_session, count=44, now_utc=day1)
        used, soft = tracker.get_usage(db_session, now_utc=day1)
        assert (used, soft) == (44, 45)
        assert tracker.can_make_request(db_session, now_utc=day1) is True

        # 45. istek -> %90 doldu, artık durmalı
        tracker.record_request(db_session, count=1, now_utc=day1)
        assert tracker.can_make_request(db_session, now_utc=day1) is False

        # Ertesi UTC günü -> sıfırlanmış olmalı
        day2 = day1 + timedelta(days=1)
        used2, _ = tracker.get_usage(db_session, now_utc=day2)
        assert used2 == 0
        assert tracker.can_make_request(db_session, now_utc=day2) is True


# ---------------------------------------------------------------------------
# Veritabanı Önbelleği testleri
# ---------------------------------------------------------------------------


class TestDbExtractionCache:
    def _sample_extraction(self) -> IlanExtraction:
        return IlanExtraction.model_validate(
            {
                "kurum": "Örnek Üniversitesi",
                "baslik": "Personel Alım İlanı",
                "toplam_kontenjan": 4,
                "basvuru_baslangic": "2026-12-05",
                "basvuru_bitis": "2026-12-15",
                "kadrolar": [
                    {
                        "unvan": "Mühendis",
                        "kadro_tipi": "sozlesmeli",
                        "kontenjan": 4,
                        "kpss": {"var": True, "puan_turu": "P3", "asgari_puan": 70.0},
                        "yds": {"var": False, "asgari_puan": None},
                        "bolumler": ["Bilgisayar Mühendisliği"],
                        "bolum_belirsiz": False,
                        "dayanak_alintisi": "4 Mühendis",
                        "guven": "yuksek",
                    }
                ],
            }
        )

    def test_db_onbellek_kayit_ve_okuma(self, db_session: Session) -> None:
        text = "Örnek Üniversitesi   4 Mühendis  alacaktır."
        assert load_cached_extraction_db(db_session, text) is None

        ext = self._sample_extraction()
        save_cached_extraction_db(
            db_session,
            text,
            ext,
            model="nvidia/nemotron-3.5-super-vl:free",
        )

        # Farklı boşluklarla aynı metin önbellekten gelmeli
        loaded = load_cached_extraction_db(
            db_session, "Örnek Üniversitesi 4 Mühendis alacaktır."
        )
        assert loaded is not None
        assert loaded.kurum == "Örnek Üniversitesi"
        assert loaded.kadrolar[0].unvan == "Mühendis"

    def test_bozuk_db_onbellek_yoksayilir(self, db_session: Session) -> None:
        db_session.add(
            ExtractionCache(
                text_sha256="abc",
                model="test",
                result_json={"gecersiz": True},
            )
        )
        db_session.commit()
        assert load_cached_extraction_db(db_session, "olmayan") is None
