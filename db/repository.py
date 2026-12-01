"""
db/repository.py

İlan CRUD, idempotent upsert, süresi dolanları kapatma, sayfalı sorgular,
durum ve meslek alanı filtreleri.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from db.models import Ilan, Kadro, KadroMeslek, ScrapeRun
from extractor.meslek import MESLEK_LABELS, siniflandir_meslek
from extractor.schemas import ExtractionResult


def upsert_ilan_from_extraction(
    db: Session,
    *,
    kod: str,
    belge_anahtari: str,
    detay_url: str,
    result: ExtractionResult,
    card_kurum: str = "",
    card_baslik: str = "",
    kategori: str | None = None,
    yayın_tarihi: date | None = None,
    kaynak_sira: int | None = None,
    today: date | None = None,
) -> Ilan:
    """
    Çıkarım sonucunu veritabanına ekler veya günceller.

    Idempotency `belge_anahtari` (ilan metninin SHA-256'sı) üzerindendir;
    SBB'nin her istekte değişen `kod` parametresi kimlik olarak kullanılmaz.

    - needs_review=True ise ilanı 'inceleme_bekliyor' yapar, kadrolar yazılmaz.
    - Kadro kontenjanları toplam_kontenjan ile uyuşmuyorsa kontenjan_uyumsuz=True
      ve status='inceleme_bekliyor' olur (UI uyarı gösterir).
    - Başarılıysa mevcut kadrolar silinip yeniden yazılır (tam yenileme).
    """
    ref_today = today or date.today()

    ilan = db.scalar(select(Ilan).where(Ilan.belge_anahtari == belge_anahtari))
    if ilan is None:
        ilan = Ilan(
            kod=kod,
            belge_anahtari=belge_anahtari,
            detay_url=detay_url,
            kurum=card_kurum or "-",
            baslik=card_baslik or "-",
            kategori=kategori,
        )
        db.add(ilan)
    else:
        # kod/detay_url her taramada değişir; son görülen değeri sakla.
        ilan.kod = kod
        ilan.detay_url = detay_url
        ilan.updated_at = datetime.now(UTC)

    if yayın_tarihi is not None:
        ilan.yayın_tarihi = yayın_tarihi
    if kaynak_sira is not None:
        ilan.kaynak_sira = kaynak_sira

    # Çıkarım başarısız → inceleme bekliyor
    if result.needs_review or result.data is None:
        ilan.kurum = card_kurum or ilan.kurum
        ilan.baslik = card_baslik or ilan.baslik
        ilan.status = "inceleme_bekliyor"
        ilan.error_message = result.error
        db.commit()
        db.refresh(ilan)
        return ilan

    data = result.data

    # İlan düzeyi alanlar
    ilan.kurum = data.kurum
    ilan.baslik = data.baslik
    ilan.toplam_kontenjan = data.toplam_kontenjan
    ilan.basvuru_baslangic = data.basvuru_baslangic
    ilan.basvuru_bitis = data.basvuru_bitis
    ilan.error_message = None

    # Kadro toplamı tutarsızlığı kontrolü
    ilan.kontenjan_uyumsuz = data.kontenjan_uyumsuz

    # Durum belirle
    if data.kontenjan_uyumsuz:
        ilan.status = "inceleme_bekliyor"
    elif data.basvuru_bitis is not None and data.basvuru_bitis < ref_today:
        ilan.status = "kapandi"
    else:
        ilan.status = "islendi"

    # Mevcut kadroları sil, yeniden yaz (tam yenileme).
    # ORM üzerinden silinir; kadro_meslekleri kayıtları cascade ile temizlenir.
    db.flush()  # ilan.id'nin var olduğundan emin ol
    for eski_kadro in list(ilan.kadrolar):
        db.delete(eski_kadro)
    db.flush()

    for k in data.kadrolar:
        kadro = Kadro(
            ilan_id=ilan.id,
            unvan=k.unvan,
            kadro_tipi=k.kadro_tipi,
            kontenjan=k.kontenjan,
            kpss_var=k.kpss.var,
            kpss_puan_turu=k.kpss.puan_turu,
            kpss_asgari_puan=k.kpss.asgari_puan,
            yds_var=k.yds.var,
            yds_asgari_puan=k.yds.asgari_puan,
            bolumler=list(k.bolumler),
            bolum_belirsiz=k.bolum_belirsiz,
            dayanak_alintisi=k.dayanak_alintisi,
            guven=k.guven,
            meslek_kayitlari=[
                KadroMeslek(meslek_alani=alan)
                for alan in siniflandir_meslek(k.unvan, k.bolumler)
            ],
        )
        db.add(kadro)

    db.commit()
    db.refresh(ilan)
    return ilan


def upsert_pending_ilan(
    db: Session,
    *,
    kod: str,
    belge_anahtari: str,
    detay_url: str,
    card_kurum: str,
    card_baslik: str,
    kategori: str | None = None,
    yayın_tarihi: date | None = None,
    kaynak_sira: int | None = None,
) -> Ilan:
    """
    Henüz işlenmemiş (scraper tarafından yeni yakalanan) ilanı 'bekliyor'
    durumunda kaydeder. Belge anahtarı zaten kayıtlıysa dokunmaz.
    """
    ilan = db.scalar(select(Ilan).where(Ilan.belge_anahtari == belge_anahtari))
    if ilan is None:
        ilan = Ilan(
            kod=kod,
            belge_anahtari=belge_anahtari,
            detay_url=detay_url,
            kurum=card_kurum,
            baslik=card_baslik,
            kategori=kategori,
            yayın_tarihi=yayın_tarihi,
            kaynak_sira=kaynak_sira,
            status="bekliyor",
        )
        db.add(ilan)
        db.commit()
        db.refresh(ilan)
    return ilan


def close_expired_ilanlar(db: Session, *, today: date | None = None) -> int:
    """
    Başvuru bitiş tarihi geçmiş 'islendi' ilanları 'kapandi' olarak işaretler.
    Güncellenen kayıt sayısını döndürür.
    """
    ref_today = today or date.today()
    stmt = (
        update(Ilan)
        .where(
            Ilan.status == "islendi",
            Ilan.basvuru_bitis.is_not(None),
            Ilan.basvuru_bitis < ref_today,
        )
        .values(status="kapandi", updated_at=datetime.now(UTC))
    )
    res = db.execute(stmt)
    db.commit()
    return int(res.rowcount or 0)


def list_ilanlar(
    db: Session,
    *,
    durum: str | None = None,
    meslek: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Ilan], int]:
    """
    Sayfalı ilan listesi — SBB ana sayfadaki sıraya göre (yeniden eskiye).

    Sıralama `kaynak_sira` (SBB ana sayfadaki sıra) üzerinden yapılır; SBB
    `yayın_tarihi` vermediği için "en yeni ilan" sinyali budur. Sırası henüz
    bilinmeyen kayıtlar listenin sonuna düşer.

    durum filtresi: bekliyor | islendi | inceleme_bekliyor | kapandi | None (hepsi)
    meslek filtresi: bir kadrosu bu meslek alanına etiketlenmiş ilanlar.

    meslek verilirse JOIN kullanılır; aynı ilanda eşleşen birden fazla kadro
    olsa bile ilan tek kez döner (distinct).
    """
    stmt = select(Ilan)

    if durum and durum != "tumu":
        stmt = stmt.where(Ilan.status == durum)

    if meslek:
        stmt = stmt.where(
            Ilan.id.in_(
                select(Kadro.ilan_id)
                .join(KadroMeslek, KadroMeslek.kadro_id == Kadro.id)
                .where(KadroMeslek.meslek_alani == meslek)
            )
        )

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = int(db.scalar(count_stmt) or 0)

    # kaynak_sira NULL olanlar sona; eşitlikte en son eklenen önde.
    items_stmt = (
        stmt.order_by(
            Ilan.kaynak_sira.is_(None),
            Ilan.kaynak_sira.asc(),
            Ilan.created_at.desc(),
        )
        .limit(limit)
        .offset(offset)
    )
    items = list(db.scalars(items_stmt).all())
    return items, total


def count_ilanlar(db: Session, *, meslek: str | None = None) -> int:
    """Verilen meslek filtresine uyan ilan sayısını döndürür (liste çekmeden)."""
    stmt = select(func.count()).select_from(Ilan)
    if meslek:
        stmt = stmt.where(
            Ilan.id.in_(
                select(Kadro.ilan_id)
                .join(KadroMeslek, KadroMeslek.kadro_id == Kadro.id)
                .where(KadroMeslek.meslek_alani == meslek)
            )
        )
    return int(db.scalar(stmt) or 0)


def get_meslek_counts(db: Session) -> dict[str, int]:
    """
    Meslek alanı başına kaç ilan etiketli olduğunu döndürür.

    Sıfır sayımlar dahil tüm bilinen alanlar anahtar olarak yer alır;
    böylece arayüz filtresinde sabit bir çubuk çizilebilir.
    """
    counts: dict[str, int] = {alan: 0 for alan in MESLEK_LABELS}
    rows = db.execute(
        select(KadroMeslek.meslek_alani, func.count(func.distinct(Kadro.ilan_id)))
        .join(Kadro, Kadro.id == KadroMeslek.kadro_id)
        .group_by(KadroMeslek.meslek_alani)
    ).all()
    for alan, cnt in rows:
        counts[str(alan)] = int(cnt)
    return counts


def get_ilan_by_id(db: Session, ilan_id: int) -> Ilan | None:
    """ID'ye göre tek bir ilan döndürür (kadrolarıyla birlikte)."""
    return db.scalar(select(Ilan).where(Ilan.id == ilan_id))


def record_scrape_run(
    db: Session,
    *,
    success: bool,
    new_count: int = 0,
    error_message: str | None = None,
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
) -> ScrapeRun:
    """Bir toplama çalışmasının sonucunu veritabanına kaydeder."""
    now = datetime.now(UTC)
    run = ScrapeRun(
        started_at=started_at or now,
        finished_at=finished_at or now,
        success=success,
        new_count=new_count,
        error_message=error_message,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def get_last_successful_scrape(db: Session) -> ScrapeRun | None:
    """En son başarılı toplama çalışmasını döndürür."""
    stmt = (
        select(ScrapeRun)
        .where(ScrapeRun.success.is_(True))
        .order_by(ScrapeRun.finished_at.desc(), ScrapeRun.id.desc())
        .limit(1)
    )
    return db.scalar(stmt)


def get_ilan_status_counts(db: Session) -> dict[str, int]:
    """Durumlara göre ilan sayılarını döndürür."""
    rows = db.execute(
        select(Ilan.status, func.count(Ilan.id)).group_by(Ilan.status)
    ).all()
    counts: dict[str, int] = {
        "bekliyor": 0,
        "islendi": 0,
        "inceleme_bekliyor": 0,
        "kapandi": 0,
    }
    for status_name, cnt in rows:
        counts[str(status_name)] = int(cnt)
    return counts
