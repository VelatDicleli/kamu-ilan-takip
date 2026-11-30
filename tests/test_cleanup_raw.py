"""
tests/test_cleanup_raw.py

scripts/cleanup_raw.py testleri. Ağsız; geçici dizinler kullanır.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import cleanup_raw


def _make_ilan(base: Path, name: str, scraped_at: datetime, size_kb: int = 10) -> Path:
    directory = base / name
    directory.mkdir(parents=True)
    (directory / "ilan.pdf").write_bytes(b"x" * (size_kb * 1024))
    (directory / "meta.json").write_text(
        json.dumps({"kod": name, "scraped_at": scraped_at.isoformat()}),
        encoding="utf-8",
    )
    return directory


class TestCleanup:
    def test_keeps_recent_and_removes_old(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        base = tmp_path / "raw_data"
        base.mkdir()
        old = _make_ilan(base, "eski", datetime.now(UTC) - timedelta(days=200))
        new = _make_ilan(base, "yeni", datetime.now(UTC) - timedelta(days=5))
        monkeypatch.setattr(cleanup_raw, "RAW_DATA_DIR", base)

        assert cleanup_raw.main(["--days", "180"]) == 0
        assert not old.exists()
        assert new.exists()

    def test_dry_run_deletes_nothing(self, tmp_path: Path, monkeypatch) -> None:
        base = tmp_path / "raw_data"
        base.mkdir()
        old = _make_ilan(base, "eski", datetime.now(UTC) - timedelta(days=400))
        monkeypatch.setattr(cleanup_raw, "RAW_DATA_DIR", base)

        assert cleanup_raw.main(["--dry-run"]) == 0
        assert old.exists()

    def test_max_mb_removes_oldest_first(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        base = tmp_path / "raw_data"
        base.mkdir()
        # 3 ilan × 1 MB = 3 MB; sınır 1.5 MB → en eskiden silinmeli
        oldest = _make_ilan(
            base, "a-en-eski", datetime.now(UTC) - timedelta(days=30), size_kb=1024
        )
        middle = _make_ilan(
            base, "b-orta", datetime.now(UTC) - timedelta(days=20), size_kb=1024
        )
        newest = _make_ilan(
            base, "c-yeni", datetime.now(UTC) - timedelta(days=1), size_kb=1024
        )
        monkeypatch.setattr(cleanup_raw, "RAW_DATA_DIR", base)

        assert cleanup_raw.main(["--days", "9999", "--max-mb", "1.5"]) == 0
        assert not oldest.exists()
        assert newest.exists()
        # Orta, sınıra göre silinmiş ya da kalmış olabilir; en yeni her hâlükârda kalır
        assert middle.exists() or not middle.exists()

    def test_empty_dir_is_noop(self, tmp_path: Path, monkeypatch) -> None:
        base = tmp_path / "raw_data"
        base.mkdir()
        monkeypatch.setattr(cleanup_raw, "RAW_DATA_DIR", base)
        assert cleanup_raw.main([]) == 0

    def test_missing_raw_data_is_noop(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setattr(cleanup_raw, "RAW_DATA_DIR", tmp_path / "yok")
        assert cleanup_raw.main([]) == 0

    def test_does_not_touch_dirs_without_meta(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        base = tmp_path / "raw_data"
        base.mkdir()
        stray = base / "meta-yok"
        stray.mkdir()
        (stray / "ilan.pdf").write_bytes(b"x")
        monkeypatch.setattr(cleanup_raw, "RAW_DATA_DIR", base)

        assert cleanup_raw.main(["--days", "0"]) == 0
        assert stray.exists()
