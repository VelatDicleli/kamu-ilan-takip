"""
scripts/dedupe_ilanlar.py

Veritabanındaki kopya ilanları tekilleştirir ve eski kayıtlara kalıcı belge
anahtarını (`belge_anahtari`) yazar.

Neden gerekli:
  SBB detay URL'indeki `kod` parametresi kalıcı bir kimlik değildir; her
  taramada değişir. Eski kod, bu parametreyi idempotency anahtarı saydığı
  için aynı ilan her turda yeniden eklendi. Aynı belgeye (aynı PDF metni)
  ait birden fazla satır oluştu.

Ne yapar:
  1. Her kayıt için `belge_anahtari` = sha256(normalize ilan metni) hesaplar.
     Metin, `raw_data/<sha1(kod)>/ilan.txt` dosyasından okunur.
  2. Metni bulunamayan kayıtlara dokunmaz (siler değil; raporda listeler).
  3. Aynı belge anahtarına düşen kayıtlardan EN ESKİ `id`'yi tutar,
     diğerlerini siler (kadro/meslek kayıtları cascade ile gider).
  4. Tutulan kayıtların `kod` ve `detay_url` alanlarını en son görülen
     erişim koduyla günceller.

Kullanım:
    python scripts/dedupe_ilanlar.py --dry-run   # hiçbir şey yazmadan özet
    python scripts/dedupe_ilanlar.py             # uygula
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select  # noqa: E402

from db.models import Ilan  # noqa: E402
from db.session import SessionLocal  # noqa: E402
from scraper.identity import belge_anahtari  # noqa: E402
from scraper.storage import _kod_to_dir  # noqa: E402


def _ilan_metni(kod: str) -> str | None:
    """Kaydın ham ilan metnini diskten okur (yoksa None)."""
    yol = _kod_to_dir(kod) / "ilan.txt"
    if not yol.exists():
        return None
    return yol.read_text(encoding="utf-8")


def _rapor(gruplar: dict[str, list[Ilan]], bulunamayan: list[Ilan]) -> None:
    print(
        f"\nDB satır sayısı       : {sum(len(v) for v in gruplar.values()) + len(bulunamayan)}"
    )
    print(f"Metni bulunan satır   : {sum(len(v) for v in gruplar.values())}")
    print(f"Metni bulunamayan     : {len(bulunamayan)}")
    print(f"Tekil belge (anahtar) : {len(gruplar)}")
    silinecek = sum(len(v) - 1 for v in gruplar.values())
    print(f"Silinecek kopya satır : {silinecek}")
    print()
    print("En çok kopyalanan belgeler:")
    for anahtar, satirlar in sorted(gruplar.items(), key=lambda x: -len(x[1]))[:8]:
        if len(satirlar) < 2:
            continue
        tutulan = min(satirlar, key=lambda r: r.id)
        print(
            f"  {len(satirlar)} kayıt | tutulacak id={tutulan.id} | "
            f"{tutulan.kurum[:28]} — {tutulan.baslik[:34]}"
        )
    if bulunamayan:
        print()
        print("Ham metni bulunamayan kayıtlar (DOKUNULMAZ):")
        for r in bulunamayan[:20]:
            print(f"  id={r.id} | {r.kurum[:28]} — {r.baslik[:34]}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Kopya ilanları tekilleştir")
    parser.add_argument("--dry-run", action="store_true", help="Sadece göster")
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        satirlar = list(db.scalars(select(Ilan).order_by(Ilan.id)))
        gruplar: dict[str, list[Ilan]] = defaultdict(list)
        bulunamayan: list[Ilan] = []
        for ilan in satirlar:
            metin = _ilan_metni(ilan.kod)
            if metin is None:
                bulunamayan.append(ilan)
                continue
            gruplar[belge_anahtari(metin)].append(ilan)

        _rapor(gruplar, bulunamayan)

        if args.dry_run:
            print("\nKuru çalıştırma: hiçbir şey yazılmadı.")
            return 0

        silinen = 0
        for anahtar, ilan_listesi in gruplar.items():
            ilan_listesi.sort(key=lambda r: r.id)
            tutulan = ilan_listesi[0]
            tutulan.belge_anahtari = anahtar
            # En son görülen erişim kodunu/URL'ini sakla (en yüksek id).
            son = max(ilan_listesi, key=lambda r: r.id)
            tutulan.kod = son.kod
            tutulan.detay_url = son.detay_url
            for kopya in ilan_listesi[1:]:
                db.delete(kopya)
                silinen += 1

        db.commit()
        print(f"\nUygulandı: {silinen} kopya silindi, {len(gruplar)} ilan güncellendi.")
        if bulunamayan:
            print(f"{len(bulunamayan)} kayıt metin yokluğu nedeniyle atlandı.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
