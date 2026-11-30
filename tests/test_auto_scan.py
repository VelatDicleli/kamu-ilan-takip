"""
tests/test_auto_scan.py

scripts/auto_scan.py karar mantığı testleri. Ağsız; DB ve tarama mock'lanır.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import auto_scan


class _FakeResult:
    total_cards = 30
    new_count = 0
    atlanan = 30
    hatalar = 0
    bütçe_doldu = False


@pytest.fixture()
def clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(auto_scan, "LOCK_FILE", tmp_path / "lock")
    monkeypatch.setattr(auto_scan, "LOG_FILE", tmp_path / "scan.log")
    monkeypatch.setattr(auto_scan, "_log", lambda m: None)
    monkeypatch.delenv("AUTO_SCAN_MIN_GAP_HOURS", raising=False)
    monkeypatch.delenv("AUTO_SCAN_MAX_PER_DAY", raising=False)
    yield


class TestWindow:
    @pytest.mark.parametrize(
        "hour,minute,expected",
        [
            (10, 29, False),
            (10, 30, True),
            (15, 0, True),
            (23, 59, True),
            (0, 0, False),
            (9, 0, False),
        ],
    )
    def test_window_bounds(self, hour: int, minute: int, expected: bool) -> None:
        now = datetime.now().replace(hour=hour, minute=minute, second=0)
        assert auto_scan._in_window(now) is expected


class TestDecision:
    def test_skips_outside_window(self, clean) -> None:
        outside = datetime.now().replace(hour=3, minute=0)
        with patch.object(auto_scan, "datetime") as mock_dt:
            mock_dt.now.return_value = outside
            mock_dt.now.side_effect = None
            code = auto_scan.main([])
        assert code == 0

    def test_skips_when_daily_limit_reached(self, clean) -> None:
        with (
            patch.object(auto_scan, "_in_window", return_value=True),
            patch.object(auto_scan, "_db_state", return_value=(None, 2)),
            patch.object(auto_scan, "_acquire_lock", return_value=True),
        ):
            assert auto_scan.main([]) == 0

    def test_skips_when_gap_too_small(self, clean) -> None:
        recent = datetime.now(UTC) - timedelta(hours=2)
        with (
            patch.object(auto_scan, "_in_window", return_value=True),
            patch.object(auto_scan, "_db_state", return_value=(recent, 0)),
            patch.object(auto_scan, "_acquire_lock", return_value=True),
        ):
            assert auto_scan.main([]) == 0

    def test_runs_when_all_conditions_met(self, clean) -> None:
        old = datetime.now(UTC) - timedelta(hours=10)
        with (
            patch.object(auto_scan, "_in_window", return_value=True),
            patch.object(auto_scan, "_db_state", return_value=(old, 1)),
            patch.object(auto_scan, "_acquire_lock", return_value=True),
            patch("scraper.runner.run_scan_once", return_value=_FakeResult()) as mock_run,
        ):
            assert auto_scan.main([]) == 0
            mock_run.assert_called_once()

    def test_force_bypasses_all_checks(self, clean) -> None:
        with (
            patch.object(auto_scan, "_in_window", return_value=False),
            patch.object(auto_scan, "_db_state", return_value=(datetime.now(UTC), 5)),
            patch.object(auto_scan, "_acquire_lock", return_value=True),
            patch("scraper.runner.run_scan_once", return_value=_FakeResult()) as mock_run,
        ):
            assert auto_scan.main(["--force"]) == 0
            mock_run.assert_called_once()

    def test_lock_prevents_concurrent_run(self, clean) -> None:
        with (
            patch.object(auto_scan, "_in_window", return_value=True),
            patch.object(auto_scan, "_db_state", return_value=None),
            patch.object(auto_scan, "_acquire_lock", return_value=False),
            patch("scraper.runner.run_scan_once") as mock_run,
        ):
            assert auto_scan.main([]) == 0
            mock_run.assert_not_called()

    def test_dry_run_does_not_scan(self, clean) -> None:
        with (
            patch.object(auto_scan, "_in_window", return_value=True),
            patch.object(auto_scan, "_db_state", return_value=None),
            patch("scraper.runner.run_scan_once") as mock_run,
        ):
            assert auto_scan.main(["--dry-run"]) == 0
            mock_run.assert_not_called()

    def test_error_returns_1(self, clean) -> None:
        with (
            patch.object(auto_scan, "_in_window", return_value=True),
            patch.object(auto_scan, "_db_state", return_value=None),
            patch.object(auto_scan, "_acquire_lock", return_value=True),
            patch.object(auto_scan, "_release_lock"),
            patch("scraper.runner.run_scan_once", side_effect=RuntimeError("ağ")),
        ):
            assert auto_scan.main([]) == 1
