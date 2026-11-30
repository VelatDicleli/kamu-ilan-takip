"""
scripts/cleanup_raw.py

raw_data/ altında biriken ham PDF'leri temizler.

Her ilan için ilan.pdf, ilan.txt ve meta.json saklanır; zamanla disk büyür
(ilan başına ~280 KB). Bu betik, belirli günden eski ilan dizinlerini siler.

Güvenlik:
- Yalnızca RAW_DATA_DIR altında, meta.json içeren dizinleri siler.
- `--dry-run` ile hiçbir şey silmeden ne silineceğini gösterir.

Kullanım:
    python scripts/cleanup_raw.py                # 180 günden eski (varsayılan)
    python scripts/cleanup_raw.py --days 90
    python scripts/cleanup_raw.py --dry-run
    python scripts/cleanup_raw.py --max-mb 200   # toplam 200 MB'ı aşarsa en eskiden sil
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

RAW_DATA_DIR = PROJECT_ROOT / "raw_data"
DEFAULT_DAYS = 180


def _log(message: str) -> None:
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(line)
    log_dir = PROJECT_ROOT / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / "cleanup.log").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def _ilan_dirs(base: Path) -> list[tuple[Path, datetime, int]]:
    """(dizin, kaydedilme zamanı, boyut bayt) listesi — meta.json olan dizinler."""
    items: list[tuple[Path, datetime, int]] = []
    if not base.exists():
        return items
    for meta_path in base.glob("*/meta.json"):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            raw_ts = meta.get("scraped_at")
            if raw_ts:
                ts = datetime.fromisoformat(raw_ts)
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=UTC)
            else:
                ts = datetime.fromtimestamp(meta_path.stat().st_mtime, tz=UTC)
        except (json.JSONDecodeError, OSError, ValueError):
            ts = datetime.fromtimestamp(meta_path.stat().st_mtime, tz=UTC)
        directory = meta_path.parent
        size = sum(f.stat().st_size for f in directory.rglob("*") if f.is_file())
        items.append((directory, ts, size))
    return items


def _dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Eski ham ilan dosyalarını temizler")
    parser.add_argument(
        "--days", type=int, default=DEFAULT_DAYS, help="Kaç günden eski silinsin"
    )
    parser.add_argument(
        "--max-mb",
        type=float,
        default=None,
        help="Toplam boyut bu MB'ı aşarsa en eskiden silmeye başla",
    )
    parser.add_argument("--dry-run", action="store_true", help="Sadece göster")
    args = parser.parse_args(argv)

    base = RAW_DATA_DIR
    dirs = _ilan_dirs(base)
    if not dirs:
        _log("raw_data/ boş veya meta.json bulunamadı.")
        return 0

    cutoff = datetime.now(UTC) - timedelta(days=args.days)
    to_delete: list[tuple[Path, datetime, int]] = [
        item for item in dirs if item[1] < cutoff
    ]
    reason = f"{args.days} günden eski"

    # Boyut sınırı verildiyse, kalanlar içinden en eskiden başlayarak sil
    if args.max_mb is not None:
        limit_bytes = int(args.max_mb * 1024 * 1024)
        remaining = [item for item in dirs if item not in to_delete]
        total = sum(size for _, _, size in remaining)
        for item in sorted(remaining, key=lambda x: x[1]):
            if total <= limit_bytes:
                break
            to_delete.append(item)
            total -= item[2]
        reason += f" veya toplam {args.max_mb:.0f} MB sınırı"

    if not to_delete:
        total_size = sum(size for _, _, size in dirs)
        _log(
            f"Silinecek dosya yok ({len(dirs)} ilan, "
            f"{total_size / 1024 / 1024:.1f} MB)."
        )
        return 0

    freed = sum(size for _, _, size in to_delete)
    _log(
        f"{len(to_delete)} ilan dizini silinecek ({freed / 1024 / 1024:.1f} MB) — {reason}."
    )

    if args.dry_run:
        for directory, ts, size in sorted(to_delete, key=lambda x: x[1])[:20]:
            _log(f"  [kuru] {directory.name}  {ts:%Y-%m-%d}  {size / 1024:.0f} KB")
        if len(to_delete) > 20:
            _log(f"  … ve {len(to_delete) - 20} tane daha.")
        _log("Kuru çalıştırma: hiçbir şey silinmedi.")
        return 0

    deleted = 0
    for directory, _, _ in to_delete:
        # Güvenlik: yalnızca raw_data altındaki ve meta.json içeren dizinler
        try:
            resolved = directory.resolve()
            if base.resolve() not in resolved.parents or not (
                directory / "meta.json"
            ).exists():
                _log(f"  ATLANDI (güvenlik): {directory}")
                continue
            shutil.rmtree(directory)
            deleted += 1
        except OSError as exc:
            _log(f"  HATA: {directory.name}: {exc}")

    _log(f"Tamamlandı: {deleted} dizin silindi, {freed / 1024 / 1024:.1f} MB boşaltıldı.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
