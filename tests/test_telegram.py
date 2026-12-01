"""
tests/test_telegram.py

Telegram bildirim ve bot mantığı testleri.
Tamamen ağsızdır: HTTP çağrıları mock'lanır, DB geçici SQLite kullanır.
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).parent.parent))

from db.models import Base
from db.repository import upsert_ilan_from_extraction
from db.session import create_engine_from_url
from extractor.schemas import ExtractionResult, IlanExtraction
from notifier.telegram import (
    MAX_MESSAGE_LENGTH,
    TelegramConfig,
    notify_needs_review,
    notify_new_ilan,
    send_telegram,
)
from notifier.telegram_bot import build_reply, handle_update


def _extraction(
    *,
    kurum: str = "Örnek Üniversitesi",
    baslik: str = "Personel Alım İlanı",
    bitis: date | None = None,
) -> ExtractionResult:
    today = date.today()
    data = IlanExtraction.model_validate(
        {
            "kurum": kurum,
            "baslik": baslik,
            "toplam_kontenjan": 4,
            "basvuru_baslangic": (today - timedelta(days=2)).isoformat(),
            "basvuru_bitis": (bitis or today + timedelta(days=10)).isoformat(),
            "kadrolar": [
                {
                    "unvan": "Yazılım Mühendisi",
                    "kadro_tipi": "memur",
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
    return ExtractionResult(data=data, needs_review=False)


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    engine = create_engine_from_url(f"sqlite:///{tmp_path / 'tg.db'}")
    Base.metadata.create_all(bind=engine)
    Session_ = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session_()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _response(status: int, payload: dict[str, Any]) -> httpx.Response:
    return httpx.Response(
        status_code=status,
        json=payload,
        request=httpx.Request("POST", "https://api.telegram.org/botX/sendMessage"),
    )


class TestTelegramSender:
    def test_unconfigured_is_noop(self) -> None:
        cfg = TelegramConfig(bot_token=None, chat_id=None)
        assert cfg.is_configured() is False
        assert send_telegram("merhaba", config=cfg) is False

    def test_from_env_reads_variables(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100123")
        monkeypatch.setenv("TELEGRAM_API_BASE", "https://tg.example.com/")
        cfg = TelegramConfig.from_env()
        assert cfg.bot_token == "123:abc"
        assert cfg.chat_id == "-100123"
        assert cfg.api_base == "https://tg.example.com"
        assert cfg.is_configured() is True

    def test_send_success(self) -> None:
        cfg = TelegramConfig(bot_token="123:abc", chat_id="42")
        with patch(
            "notifier.telegram.httpx.post",
            return_value=_response(200, {"ok": True, "result": {}}),
        ) as mock_post:
            assert send_telegram("merhaba", config=cfg) is True
        payload = mock_post.call_args.kwargs["json"]
        assert payload["chat_id"] == "42"
        assert payload["text"] == "merhaba"
        assert payload["parse_mode"] == "HTML"

    def test_429_retry_after_honored(self) -> None:
        cfg = TelegramConfig(bot_token="123:abc", chat_id="42", max_retries=2)
        throttled = _response(429, {"ok": False, "parameters": {"retry_after": 3}})
        with (
            patch(
                "notifier.telegram.httpx.post",
                side_effect=[throttled, _response(200, {"ok": True})],
            ),
            patch("notifier.telegram.time.sleep") as mock_sleep,
        ):
            assert send_telegram("x", config=cfg) is True
        mock_sleep.assert_called_once_with(3.0)

    def test_network_error_retries_then_fails(self) -> None:
        cfg = TelegramConfig(bot_token="123:abc", chat_id="42", max_retries=2)
        with (
            patch(
                "notifier.telegram.httpx.post",
                side_effect=httpx.ConnectError("ağ yok"),
            ),
            patch("notifier.telegram.time.sleep"),
        ):
            assert send_telegram("x", config=cfg) is False

    def test_message_truncated_at_limit(self) -> None:
        cfg = TelegramConfig(bot_token="123:abc", chat_id="42")
        uzun = "a" * (MAX_MESSAGE_LENGTH + 500)
        with patch(
            "notifier.telegram.httpx.post",
            return_value=_response(200, {"ok": True}),
        ) as mock_post:
            send_telegram(uzun, config=cfg)
        sent = mock_post.call_args.kwargs["json"]["text"]
        assert len(sent) <= MAX_MESSAGE_LENGTH
        assert sent.endswith("…")

    def test_notify_helpers_escape_html(self) -> None:
        cfg = TelegramConfig(bot_token="123:abc", chat_id="42")
        with patch("notifier.telegram.send_telegram", return_value=True) as mock_send:
            notify_new_ilan(
                kurum="A&B <Kurum>",
                unvan="Mühendis",
                baslik="İlan",
                detay_url="https://x/?a=1&b=2",
                config=cfg,
            )
            notify_needs_review(
                kod="kod-1",
                detay_url="https://x",
                reason="<script>",
                config=cfg,
            )
        first_text = mock_send.call_args_list[0].args[0]
        assert "A&amp;B &lt;Kurum&gt;" in first_text
        assert "a=1&amp;b=2" in first_text
        second_text = mock_send.call_args_list[1].args[0]
        assert "&lt;script&gt;" in second_text


class TestTelegramBotLogic:
    def test_start_and_help(self, db_session: Session) -> None:
        for cmd in ("/start", "/help", "/help@kamu_ilan_bot"):
            reply = build_reply(cmd, db_session)
            assert "Kamu İlan Takip Botu" in reply
            assert "/meslek" in reply

    def test_son_empty(self, db_session: Session) -> None:
        assert "Henüz kayıtlı ilan yok" in build_reply("/son", db_session)

    def test_son_lists_ilanlar(self, db_session: Session) -> None:
        upsert_ilan_from_extraction(
            db_session,
            kod="k1",
            belge_anahtari="sha256:test-k1",
            detay_url="https://x/1",
            result=_extraction(),
        )
        reply = build_reply("/son 2", db_session)
        assert "Örnek Üniversitesi" in reply
        assert "Yazılım Mühendisi" in reply
        assert "https://x/1" in reply

    def test_son_istenen_sayida_ilan_getirir(self, db_session: Session) -> None:
        """`/son N` istenen sayıyı döndürmeli (5 ile kırpılmamalı)."""
        for i in range(8):
            upsert_ilan_from_extraction(
                db_session,
                kod=f"son-{i}",
                belge_anahtari=f"sha256:test-son-{i}",
                detay_url=f"https://x/{i}",
                result=_extraction(kurum=f"Kurum {i}"),
                kaynak_sira=i + 1,
            )
        assert build_reply("/son 7", db_session).count("• <b>") == 7

    def test_son_hafta_sinirina_degil_azami_sinira_takar(
        self, db_session: Session
    ) -> None:
        """Azami sınır aşılırsa mesaj kesilmesin diye MAX_LIST_RESULTS'a iner."""
        from notifier.telegram_bot import MAX_LIST_RESULTS

        for i in range(MAX_LIST_RESULTS + 4):
            upsert_ilan_from_extraction(
                db_session,
                kod=f"max-{i}",
                belge_anahtari=f"sha256:test-max-{i}",
                detay_url=f"https://x/m{i}",
                result=_extraction(kurum=f"Kurum {i}"),
                kaynak_sira=i + 1,
            )
        reply = build_reply("/son 99", db_session)
        assert reply.count("• <b>") == MAX_LIST_RESULTS
        assert len(reply) < 4096

    def test_meslek_filter(self, db_session: Session) -> None:
        upsert_ilan_from_extraction(
            db_session,
            kod="k1",
            belge_anahtari="sha256:test-k1",
            detay_url="https://x/1",
            result=_extraction(),
        )
        ok = build_reply("/meslek yazilim_bilisim", db_session)
        assert "Yazılım / Bilişim" in ok
        assert "Örnek Üniversitesi" in ok

        bos = build_reply("/meslek hukuk", db_session)
        assert "ilan bulunamadı" in bos

    def test_meslek_invalid_argument(self, db_session: Session) -> None:
        reply = build_reply("/meslek uzay", db_session)
        assert "Kullanım:" in reply
        assert "yazilim_bilisim" in reply

    def test_durum_counts(self, db_session: Session) -> None:
        upsert_ilan_from_extraction(
            db_session,
            kod="k1",
            belge_anahtari="sha256:test-k1",
            detay_url="https://x/1",
            result=_extraction(),
        )
        reply = build_reply("/durum", db_session)
        assert "Aktif: 1" in reply
        assert "Meslek alanları" in reply

    def test_unknown_command(self, db_session: Session) -> None:
        assert "Bilinmeyen komut" in build_reply("/bilinmeyen", db_session)

    def test_handle_update_sends_reply(self, db_session: Session) -> None:
        sent: list[tuple[str, str]] = []
        update = {
            "update_id": 1,
            "message": {"text": "/start", "chat": {"id": 99}},
        }
        ok = handle_update(
            update, db_session, send=lambda c, t: sent.append((c, t)) or True
        )
        assert ok is True
        assert sent[0][0] == "99"
        assert "Kamu İlan Takip Botu" in sent[0][1]

    def test_handle_update_ignores_non_message(self, db_session: Session) -> None:
        assert handle_update({"update_id": 2}, db_session) is False
        assert handle_update({"message": {"chat": {"id": 1}}}, db_session) is False

    def test_web_link_used_when_base_url_given(self, db_session: Session) -> None:
        upsert_ilan_from_extraction(
            db_session,
            kod="k1",
            belge_anahtari="sha256:test-k1",
            detay_url="https://x/1",
            result=_extraction(),
        )
        sent: list[str] = []
        handle_update(
            {"message": {"text": "/son", "chat": {"id": 1}}},
            db_session,
            web_base_url="https://ozet.example.com",
            send=lambda c, t: sent.append(t) or True,
        )
        assert "https://ozet.example.com/ilan/" in sent[0]
