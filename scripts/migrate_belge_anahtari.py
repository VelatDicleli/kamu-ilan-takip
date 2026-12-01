"""
scripts/migrate_belge_anahtari.py

Tek seferlik şema geçişi: `ilanlar` tablosuna kalıcı kimlik kolonu ekler.

Eski durum:
  - `kod` (SBB'nin her istekte değişen erişim parametresi) UNIQUE tutuluyordu.
Yeni durum:
  - `belge_anahtari` VARCHAR(80) UNIQUE eklenir (kalıcı kimlik).
  - `kod` UNIQUE kısıtı kaldırılır, VARCHAR(512)'ye genişletilir.

Kolon önce NULL eklenir; `scripts/dedupe_ilanlar.py` her satıra gerçek değeri
yazdıktan sonra bu betik NULL dışı + UNIQUE kısıtını uygular (--finalize).

Kullanım:
    python scripts/migrate_belge_anahtari.py --check
    python scripts/migrate_belge_anahtari.py            # kolonu ekle
    python scripts/migrate_belge_anahtari.py --finalize # NULL dışı + UNIQUE
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text  # noqa: E402

from db.session import SessionLocal  # noqa: E402


def _var_mi(db, kolon: str) -> bool:  # type: ignore[no-untyped-def]
    return bool(
        db.scalar(
            text(
                "select count(*) from information_schema.columns "
                "where table_name = 'ilanlar' and column_name = :k"
            ).bindparams(k=kolon)
        )
    )


def _check(db) -> None:  # type: ignore[no-untyped-def]
    print("belge_anahtari kolonu:", "VAR" if _var_mi(db, "belge_anahtari") else "YOK")
    print("kaynak_sira kolonu   :", "VAR" if _var_mi(db, "kaynak_sira") else "YOK")
    kod_unique = db.scalar(
        text(
            "select count(*) from pg_indexes where tablename='ilanlar' "
            "and indexname='ix_ilanlar_kod'"
        )
    )
    print("kod UNIQUE indeksi :", "VAR" if kod_unique else "YOK")
    null_sayisi = db.scalar(
        text("select count(*) from ilanlar where belge_anahtari is null")
    )
    print("belge_anahtari NULL satır:", null_sayisi)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="belge_anahtari şema geçişi")
    parser.add_argument("--check", action="store_true", help="Durumu göster")
    parser.add_argument(
        "--finalize",
        action="store_true",
        help="Kolonu NULL dışı + UNIQUE yap (dedupe sonrası)",
    )
    parser.add_argument(
        "--kaynak-sira",
        action="store_true",
        help="kaynak_sira kolonunu ekle (liste sıralaması)",
    )
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        if args.check:
            _check(db)
            return 0

        if args.kaynak_sira:
            if not _var_mi(db, "kaynak_sira"):
                db.execute(text("alter table ilanlar add column kaynak_sira integer"))
                db.commit()
                print("kaynak_sira kolonu eklendi.")
            else:
                print("kaynak_sira kolonu zaten var.")
            return 0

        if args.finalize:
            null_sayisi = int(
                db.scalar(
                    text("select count(*) from ilanlar where belge_anahtari is null")
                )
                or 0
            )
            if null_sayisi:
                print(
                    f"HAVA: {null_sayisi} satırda belge_anahtari NULL — önce dedupe çalıştır."
                )
                return 1
            db.execute(
                text("alter table ilanlar alter column belge_anahtari set not null")
            )
            db.execute(
                text(
                    "create unique index if not exists ux_ilanlar_belge_anahtari "
                    "on ilanlar (belge_anahtari)"
                )
            )
            db.commit()
            print("Kolon NULL dışı + UNIQUE yapıldı.")
            _check(db)
            return 0

        # 1) Kolonu NULL olarak ekle
        if not _var_mi(db, "belge_anahtari"):
            db.execute(
                text("alter table ilanlar add column belge_anahtari varchar(80)")
            )
            print("belge_anahtari kolonu eklendi (NULL).")

        # 2) kod kolonunu genişlet ve UNIQUE kısıtını düşür
        db.execute(text("alter table ilanlar alter column kod type varchar(512)"))
        db.execute(text("drop index if exists ix_ilanlar_kod"))
        db.execute(text("create index if not exists ix_ilanlar_kod on ilanlar (kod)"))
        db.commit()
        print("kod kolonu VARCHAR(512) yapıldı, UNIQUE kısıtı kaldırıldı.")
        _check(db)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
