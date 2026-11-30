"""
web/routes.py

FastAPI + Jinja2 sunucu taraflı (SSR) web sayfaları.
Her ilan için ayrı SEO URL'i (/ilan/{id}) ve filtresiz tam ilan listesi (/).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from api.schemas import IlanDetail, IlanSummary
from api.traffic import traffic_tracker
from db.repository import (
    close_expired_ilanlar,
    count_ilanlar,
    get_ilan_by_id,
    get_ilan_status_counts,
    get_last_successful_scrape,
    get_meslek_counts,
    list_ilanlar,
)
from db.session import get_db
from extractor.meslek import MESLEK_LABELS
from notifier.error_log import read_failures

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

KADRO_TIPI_LABELS: dict[str, str] = {
    "memur": "Memur",
    "sozlesmeli": "Sözleşmeli Personel",
    "surekli_isci": "Sürekli İşçi",
    "akademik": "Akademik Kadro",
    "diger": "Diğer",
}

KATEGORI_LABELS: dict[str, str] = {
    "a_grubu": "A Grubu",
    "b_grubu": "B Grubu",
    "sozlesmeli": "Sözleşmeli",
}

SINAV_TURU_LABELS: dict[str, str] = {
    "yazili": "Yazılı Sınav",
    "sozlu": "Sözlü Sınav",
    "yazili_sozlu": "Yazılı + Sözlü Sınav",
    "mulakat": "Mülakat",
    "yok": "Sınav Yok",
    "belirsiz": "Belirtilmemiş",
}


def _format_tr_date(value: date | None) -> str:
    """Tarihi GG.AA.YYYY biçiminde döndürür."""
    if value is None:
        return "Belirtilmemiş"
    return value.strftime("%d.%m.%Y")


def _kadro_label(value: str | None) -> str:
    if not value:
        return "Belirtilmemiş"
    return KADRO_TIPI_LABELS.get(value, value)


def _kategori_label(value: str | None) -> str:
    if not value:
        return ""
    return KATEGORI_LABELS.get(value, value)


templates.env.filters["tr_date"] = _format_tr_date
templates.env.filters["kadro_label"] = _kadro_label
templates.env.filters["kategori_label"] = _kategori_label
templates.env.filters["meslek_label"] = lambda value: MESLEK_LABELS.get(value, value)


def _meslek_filtreleri(counts: dict[str, int], aktif: str | None) -> list[dict[str, object]]:
    """Filtre çubuğu için meslek alanlarını etiket, sayım ve aktiflikle hazırlar."""
    return [
        {
            "alan": alan,
            "label": label,
            "count": counts.get(alan, 0),
            "aktif": alan == aktif,
        }
        for alan, label in MESLEK_LABELS.items()
    ]

router = APIRouter(tags=["web"])
DbSession = Annotated[Session, Depends(get_db)]


PAGE_SIZE = 20


@router.get("/", response_class=HTMLResponse)
def home_page(
    request: Request,
    db: DbSession,
    page: int = 1,
    meslek: str | None = None,
) -> HTMLResponse:
    """Ana sayfa: tüm ilanlar en yeniden eskiye sayfalı listelenir.

    Opsiyonel `meslek` parametresi bir meslek alanına göre filtreler;
    geçersiz değer yok sayılır (filtresiz liste). Sayfalama filtreyi korur.
    """
    close_expired_ilanlar(db)
    if meslek is not None and meslek not in MESLEK_LABELS:
        meslek = None

    page = max(1, page)
    offset = (page - 1) * PAGE_SIZE

    rows, total = list_ilanlar(
        db, durum=None, meslek=meslek, limit=PAGE_SIZE, offset=offset
    )
    items = [IlanSummary.model_validate(row) for row in rows]

    total_pages = max(1, -(-total // PAGE_SIZE))  # ceil division
    meslek_counts = get_meslek_counts(db)
    genel_toplam = total if meslek is None else count_ilanlar(db)
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "items": items,
            "total": total,
            "genel_toplam": genel_toplam,
            "page": page,
            "total_pages": total_pages,
            "has_prev": page > 1,
            "has_next": page < total_pages,
            "meslek_filtreleri": _meslek_filtreleri(meslek_counts, meslek),
            "aktif_meslek": meslek,
            "aktif_meslek_label": MESLEK_LABELS.get(meslek) if meslek else None,
            "meslek_toplam": sum(meslek_counts.values()),
            "meslek_query": f"&meslek={meslek}" if meslek else "",
        },
    )


@router.get("/ilan/{ilan_id}", response_class=HTMLResponse)
def ilan_detail_page(
    request: Request,
    ilan_id: int,
    db: DbSession,
) -> HTMLResponse:
    """Tek bir ilan için SEO uyumlu ayrı detay sayfası."""
    close_expired_ilanlar(db)
    row = get_ilan_by_id(db, ilan_id)
    if row is None:
        raise HTTPException(status_code=404, detail="İlan bulunamadı.")

    ilan = IlanDetail.model_validate(row)
    return templates.TemplateResponse(
        request=request,
        name="detail.html",
        context={"ilan": ilan},
    )


@router.get("/status", response_class=HTMLResponse)
def status_page(
    request: Request,
    db: DbSession,
) -> HTMLResponse:
    """Son başarılı toplama zamanını, trafik özetini ve sistem durumunu gösteren dahili sayfa."""
    last_run = get_last_successful_scrape(db)
    counts = get_ilan_status_counts(db)
    recent_errors = read_failures(limit=20)
    traffic = traffic_tracker.snapshot(top_n=10)
    return templates.TemplateResponse(
        request=request,
        name="status.html",
        context={
            "last_run": last_run,
            "counts": counts,
            "recent_errors": recent_errors,
            "traffic": traffic,
        },
    )
