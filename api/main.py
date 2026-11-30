"""
api/main.py

FastAPI uygulaması ve uç noktaları.

  GET  /                      → SSR ana sayfa (meslek filtresi + sayfalama)
  GET  /ilan/{id}             → SSR detay sayfası
  GET  /status                → dahili durum sayfası
  GET  /health                → sağlık kontrolü
  GET  /api/ilanlar           → sayfalı JSON liste (durum + meslek filtresi)
  GET  /api/ilanlar/{id}      → JSON detay
  GET  /api/meslekler         → 12 meslek alanı ve ilan sayıları
  POST /telegram/webhook      → Telegram komut botu (webhook)
  POST /internal/scan         → token korumalı tarama tetikleyici
  GET  /internal/sbb-check    → bulut IP'sinden SBB'ye erişim tanılaması
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from api.schemas import IlanDetail, IlanListResponse, IlanSummary
from api.security import SecurityAndTrafficMiddleware
from api.internal_scan import router as scan_router
from api.telegram_webhook import router as telegram_router
from db.repository import (
    close_expired_ilanlar,
    get_ilan_by_id,
    get_last_successful_scrape,
    get_meslek_counts,
    list_ilanlar,
)
from db.session import get_db, init_db
from extractor.meslek import MESLEK_LABELS
from web.routes import router as web_router

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

DbSession = Annotated[Session, Depends(get_db)]


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Uygulama başlangıcında veritabanı tablolarını hazırlar."""
    init_db()
    yield


app = FastAPI(
    title="Kamu İlan Özet API",
    description="Cumhurbaşkanlığı Kamu İlan Portalı özetlenmiş personel alım ilanları API'si",
    version="0.2.0",
    lifespan=lifespan,
)
app.add_middleware(SecurityAndTrafficMiddleware)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(web_router)
app.include_router(telegram_router)
app.include_router(scan_router)


@app.get("/health")
def health(db: DbSession) -> dict[str, str | None]:
    """Sağlık kontrolü ve son başarılı toplama zamanını döndürür."""
    last_run = get_last_successful_scrape(db)
    return {
        "status": "ok",
        "last_successful_scrape_at": (
            last_run.finished_at.isoformat() if last_run else None
        ),
    }


@app.get("/api/ilanlar", response_model=IlanListResponse)
def get_ilanlar(
    db: DbSession,
    durum: Literal["bekliyor", "islendi", "inceleme_bekliyor", "kapandi", "tumu"] = Query(
        default="tumu",
        description="İlan durumu (bekliyor, islendi, inceleme_bekliyor, kapandi, tumu)",
    ),
    meslek: str | None = Query(
        default=None,
        description=f"Meslek alanı ({', '.join(MESLEK_LABELS)})",
    ),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> IlanListResponse:
    """Sayfalı kamu ilanları listesini kadrolarıyla döndürür."""
    if meslek is not None and meslek not in MESLEK_LABELS:
        raise HTTPException(status_code=422, detail="Geçersiz meslek alanı.")

    close_expired_ilanlar(db)
    items, total = list_ilanlar(
        db,
        durum=durum if durum != "tumu" else None,
        meslek=meslek,
        limit=limit,
        offset=offset,
    )
    return IlanListResponse(
        total=total,
        limit=limit,
        offset=offset,
        items=[IlanSummary.model_validate(item) for item in items],
    )


@app.get("/api/meslekler")
def get_meslekler(db: DbSession) -> dict[str, dict[str, int | str]]:
    """Meslek alanlarını etiketleriyle ve ilan sayılarıyla döndürür."""
    counts = get_meslek_counts(db)
    return {
        alan: {"label": label, "count": counts[alan]}
        for alan, label in MESLEK_LABELS.items()
    }


@app.get("/api/ilanlar/{ilan_id}", response_model=IlanDetail)
def get_ilan(
    ilan_id: int,
    db: DbSession,
) -> IlanDetail:
    """Tek bir ilanın ayrıntısını kadrolarıyla döndürür."""
    close_expired_ilanlar(db)
    ilan = get_ilan_by_id(db, ilan_id)
    if ilan is None:
        raise HTTPException(status_code=404, detail="İlan bulunamadı.")
    return IlanDetail.model_validate(ilan)
