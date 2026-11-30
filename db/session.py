"""
db/session.py

SQLAlchemy motoru ve oturum yönetimi.
Başlangıçta SQLite kullanır; DATABASE_URL değiştirilerek PostgreSQL'e geçilebilir.
"""

from __future__ import annotations

import os
from collections.abc import Generator

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

DEFAULT_DATABASE_URL = "sqlite:///./kamuilan.db"


def get_database_url() -> str:
    """Ortam değişkeninden veritabanı URL'ini okur."""
    load_dotenv()
    return (
        os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL).strip() or DEFAULT_DATABASE_URL
    )


def create_engine_from_url(database_url: str | None = None) -> Engine:
    """Verilen URL için SQLAlchemy Engine oluşturur.

    SQLite için thread ayarı; PostgreSQL (Supabase) için bağlantı öncesi
    kontrolü (pre-ping) ve bağlantıyı tazeleme ayarları kullanılır.
    Supabase pooler'ı kullanılıyorsa statement cache kapatılır.
    """
    url = database_url or get_database_url()
    connect_args: dict[str, object] = {}
    engine_kwargs: dict[str, object] = {"future": True}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    else:
        # Uzun ömürlü bağlantılarda kopmalara karşı
        engine_kwargs["pool_pre_ping"] = True
        engine_kwargs["pool_recycle"] = 1800
        # Supabase pgbouncer transaction modunda prepared statement sorun çıkarır
        connect_args["prepare_threshold"] = None
    return create_engine(url, connect_args=connect_args, **engine_kwargs)


engine = create_engine_from_url()
SessionLocal = sessionmaker(
    bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
)


def init_db(target_engine: Engine | None = None) -> None:
    """Veritabanı tablolarını oluşturur."""
    from db.models import Base

    Base.metadata.create_all(bind=target_engine or engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency: her istek için veritabanı oturumu açar ve kapatır."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
