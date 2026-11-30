"""
tests/test_deploy_and_status.py

Aşama 6 (/health, /status ve toplama izleme kaydı) testleri.
Tamamen ağsızdır; geçici SQLite veritabanı ve TestClient kullanır.
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.main import app
from db.models import Base
from db.repository import get_last_successful_scrape, record_scrape_run
from db.session import create_engine_from_url, get_db


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_status.db"
    test_engine = create_engine_from_url(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=test_engine)
    TestingSession = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        test_engine.dispose()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


class TestHealthAndStatus:
    def test_health_without_scrape_run(self, client: TestClient) -> None:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "last_successful_scrape_at": None}

    def test_last_successful_scrape_ignores_failed_runs(
        self, db_session: Session, client: TestClient
    ) -> None:
        t_ok = datetime(2026, 11, 30, 9, 0, 0, tzinfo=UTC)
        t_fail = datetime(2026, 11, 30, 18, 0, 0, tzinfo=UTC)

        record_scrape_run(
            db_session,
            success=True,
            new_count=4,
            started_at=t_ok,
            finished_at=t_ok,
        )
        record_scrape_run(
            db_session,
            success=False,
            new_count=0,
            error_message="Zaman aşımı",
            started_at=t_fail,
            finished_at=t_fail,
        )

        last_ok = get_last_successful_scrape(db_session)
        assert last_ok is not None
        assert last_ok.new_count == 4

        resp = client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["last_successful_scrape_at"] is not None
        assert body["last_successful_scrape_at"].startswith("2026-11-30T09:00:00")

    def test_status_page_renders_empty_and_populated(
        self, db_session: Session, client: TestClient
    ) -> None:
        resp_empty = client.get("/status")
        assert resp_empty.status_code == 200
        assert "Henüz tamamlanmış bir toplama kaydı bulunmuyor." in resp_empty.text

        t_ok = datetime(2026, 11, 30, 10, 15, 0, tzinfo=UTC)
        record_scrape_run(
            db_session,
            success=True,
            new_count=7,
            started_at=t_ok,
            finished_at=t_ok,
        )
        resp = client.get("/status")
        assert resp.status_code == 200
        assert "30.11.2026 10:15:00" in resp.text
        assert "7" in resp.text
