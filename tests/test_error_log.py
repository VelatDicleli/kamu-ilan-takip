"""
tests/test_error_log.py

notifier/error_log.py (yapılandırılmış hata günlüğü) testleri.
Tamamen ağsızdır; geçici dizin kullanır.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from notifier.error_log import log_failure, read_failures


class TestErrorLog:
    def test_log_and_read_failures(self, tmp_path: Path) -> None:
        log_file = tmp_path / "errors.jsonl"
        log_failure("kod-1", "scrape", "HTTP 503", log_path=log_file)
        log_failure(
            "kod-2",
            "extract",
            "Şema hatası",
            details="kontenjan < 1",
            log_path=log_file,
        )

        entries = read_failures(log_path=log_file)
        assert len(entries) == 2
        assert entries[0].kod == "kod-2"
        assert entries[0].stage == "extract"
        assert entries[0].details == "kontenjan < 1"
        assert entries[1].kod == "kod-1"

    def test_read_missing_file_returns_empty(self, tmp_path: Path) -> None:
        assert read_failures(log_path=tmp_path / "yok.jsonl") == []

    def test_limit_returns_newest_first(self, tmp_path: Path) -> None:
        log_file = tmp_path / "errors.jsonl"
        for i in range(5):
            log_failure(f"kod-{i}", "scrape", f"hata {i}", log_path=log_file)

        entries = read_failures(log_path=log_file, limit=2)
        assert [e.kod for e in entries] == ["kod-4", "kod-3"]


class TestLogFailureDayaniklilik:
    """Günlük yazılamasa bile log_failure istisna fırlatmamalı (tarama durmasın)."""

    def test_yazilamayan_dosya_istisna_firlatmaz(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from notifier import error_log

        class _BozukYol(Path):
            def open(self, *args, **kwargs):  # type: ignore[no-untyped-def]
                raise PermissionError("dosya başka süreçte açık")

        hedef = tmp_path / "errors.jsonl"
        monkeypatch.setattr(error_log, "DEFAULT_ERROR_LOG_PATH", _BozukYol(hedef))

        entry = error_log.log_failure("k1", "scrape", "test nedeni")

        assert entry.kod == "k1"  # kayıt döner, istisna yok

    def test_yazilamayan_alt_dizin_istisna_firlatmaz(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from notifier import error_log

        def _patlat(*args, **kwargs):  # type: ignore[no-untyped-def]
            raise OSError("disk dolu")

        monkeypatch.setattr(Path, "mkdir", _patlat)

        entry = error_log.log_failure("k2", "extract", "neden")

        assert entry.stage == "extract"
