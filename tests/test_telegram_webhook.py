"""
tests/test_telegram_webhook.py

Telegram webhook uç noktası testleri. Tamamen ağsızdır (gönderim mock'lanır).
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.main import app
from api.telegram_webhook import _SEEN_UPDATE_IDS
from db.models import Base
from db.session import create_engine_from_url, get_db


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    engine = create_engine_from_url(f"sqlite:///{tmp_path / 'hook.db'}")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    app.dependency_overrides[get_db] = lambda: (yield db_session)
    _SEEN_UPDATE_IDS.clear()
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def _update(update_id: int, text: str = "/start") -> dict[str, object]:
    return {
        "update_id": update_id,
        "message": {"text": text, "chat": {"id": 555}},
    }


class TestTelegramWebhook:
    def test_forbidden_without_secret(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s3cret")
        resp = client.post("/telegram/webhook", json=_update(1))
        assert resp.status_code == 403

    def test_accepts_with_correct_secret(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s3cret")
        with patch("notifier.telegram_bot.send_telegram", return_value=True):
            resp = client.post(
                "/telegram/webhook",
                json=_update(2),
                headers={"X-Telegram-Bot-Api-Secret-Token": "s3cret"},
            )
        assert resp.status_code == 200
        assert resp.json()["ok"] is True

    def test_duplicate_update_ignored(self, client: TestClient) -> None:
        with patch("notifier.telegram_bot.send_telegram", return_value=True) as mock_send:
            first = client.post("/telegram/webhook", json=_update(10))
            second = client.post("/telegram/webhook", json=_update(10))
        assert first.status_code == 200
        assert second.json().get("skipped") == "duplicate"
        assert mock_send.call_count == 1

    def test_always_200_on_bad_payload(self, client: TestClient) -> None:
        resp = client.post("/telegram/webhook", json={"update_id": 99})
        assert resp.status_code == 200
