"""
notifier/error_log.py

Yapılandırılmış hata günlüğü: hangi ilan (kod), hangi aşamada (scrape/extract/db/notify)
ve neden başarısız oldu bilgisini JSONL dosyasına ve standart loglayıcıya yazar.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)

DEFAULT_ERROR_LOG_PATH = Path("logs/errors.jsonl")
StageName = Literal["scrape", "extract", "db", "notify"]


@dataclass(frozen=True)
class ErrorLogEntry:
    """Tek bir başarısızlık kaydı."""

    timestamp: str
    kod: str
    stage: str
    reason: str
    details: str | None = None


def log_failure(
    kod: str,
    stage: StageName,
    reason: str,
    *,
    details: str | None = None,
    log_path: Path | None = None,
) -> ErrorLogEntry:
    """Hatayı JSONL dosyasına ekler ve standart logger ile bildirir.

    Günlük yazımı başarısız olsa bile İSTİSNA FIRLATMAZ: hata kaydı tutamamak,
    izlenen ilanın işlenmesini (ve dolayısıyla tüm tarama turunu) durdurmamalıdır.
    (Örn. Windows'ta dosya başka bir süreç tarafından açıkken PermissionError.)
    """
    target = log_path or DEFAULT_ERROR_LOG_PATH
    entry = ErrorLogEntry(
        timestamp=datetime.now(tz=UTC).isoformat(),
        kod=kod,
        stage=stage,
        reason=reason,
        details=details,
    )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
    except OSError as exc:
        logger.error(
            "Hata günlüğü yazılamadı (%s): %s | kod=%s | asama=%s | neden=%s",
            target,
            exc,
            kod,
            stage,
            reason,
        )

    logger.error(
        "İlan işleme hatası | kod=%s | asama=%s | neden=%s",
        kod,
        stage,
        reason,
    )
    return entry


def read_failures(
    log_path: Path | None = None,
    limit: int = 100,
) -> list[ErrorLogEntry]:
    """Kayıtlı hata günlüklerini en yeniden eskiye doğru döndürür."""
    target = log_path or DEFAULT_ERROR_LOG_PATH
    if not target.exists():
        return []
    lines = [
        line.strip()
        for line in target.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    entries: list[ErrorLogEntry] = []
    for raw in reversed(lines[-limit:]):
        data = json.loads(raw)
        entries.append(
            ErrorLogEntry(
                timestamp=data["timestamp"],
                kod=data["kod"],
                stage=data["stage"],
                reason=data["reason"],
                details=data.get("details"),
            )
        )
    return entries
