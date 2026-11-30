"""
tests/test_internal_scan.py

Token korumalı /internal/scan ucu testleri. Ağsızdır; tarama mock'lanır.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.internal_scan import state
from api.main import app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    state.running = False
    state.last_result = None
    state.last_error = None
    state.started_at = None
    state.finished_at = None


class _FakeResult:
    total_cards = 5
    new_count = 2
    atlanan = 3
    hatalar = 0
    bütçe_doldu = False


class TestInternalScan:
    def test_disabled_without_token(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("SCAN_TOKEN", raising=False)
        resp = client.post("/internal/scan")
        assert resp.status_code == 503

    def test_unauthorized_with_wrong_token(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SCAN_TOKEN", "gizli")
        resp = client.post("/internal/scan", headers={"Authorization": "Bearer yanlis"})
        assert resp.status_code == 401

    def test_starts_scan_with_correct_token(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SCAN_TOKEN", "gizli")
        with patch("scraper.runner.run_scan_once", return_value=_FakeResult()):
            resp = client.post(
                "/internal/scan", headers={"Authorization": "Bearer gizli"}
            )
            assert resp.status_code == 202
            assert resp.json()["status"] == "started"

            for _ in range(100):
                if not state.running:
                    break
                time.sleep(0.05)

        status = client.get(
            "/internal/scan/status", headers={"Authorization": "Bearer gizli"}
        )
        assert status.status_code == 200
        body = status.json()
        assert body["running"] is False
        assert body["last_result"]["new_count"] == 2

    def test_second_trigger_rejected_while_running(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SCAN_TOKEN", "gizli")
        from api import internal_scan

        # Kilidi gerçekten tut: ikinci tetikleme "already_running" dönmeli
        acquired = internal_scan._lock.acquire(blocking=False)
        assert acquired
        try:
            resp = client.post(
                "/internal/scan", headers={"Authorization": "Bearer gizli"}
            )
        finally:
            internal_scan._lock.release()

        assert resp.status_code == 202
        assert resp.json()["status"] == "already_running"
