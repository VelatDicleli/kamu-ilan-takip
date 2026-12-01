"""
tests/test_api.py

Veritabanı ve FastAPI uçları testleri (çoklu kadro veri modeli).
Tamamen ağsızdır; geçici SQLite dosyası kullanır.
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.main import app
from db.models import Base, KadroMeslek
from db.repository import (
    close_expired_ilanlar,
    upsert_ilan_from_extraction,
    upsert_pending_ilan,
)
from db.session import create_engine_from_url, get_db
from extractor.schemas import ExtractionResult, IlanExtraction


def _make_extraction(
    *,
    kurum: str = "Örnek Üniversitesi",
    baslik: str = "Personel Alım İlanı",
    toplam_kontenjan: int | None = 11,
    basvuru_baslangic: date | None = None,
    basvuru_bitis: date | None = None,
    kadrolar: list[dict[str, object]] | None = None,
) -> ExtractionResult:
    today = date.today()
    baslangic = basvuru_baslangic or (today - timedelta(days=2))
    bitis = basvuru_bitis or (today + timedelta(days=10))
    if kadrolar is None:
        kadrolar = [
            {
                "unvan": "Mühendis",
                "kadro_tipi": "sozlesmeli",
                "kontenjan": 4,
                "kpss": {"var": True, "puan_turu": "P3", "asgari_puan": 70.0},
                "yds": {"var": True, "asgari_puan": 60.0},
                "bolumler": [
                    "Bilgisayar Mühendisliği",
                    "Elektrik-Elektronik Mühendisliği",
                ],
                "bolum_belirsiz": False,
                "dayanak_alintisi": "4 Mühendis KPSS P3 70",
                "guven": "yuksek",
            },
            {
                "unvan": "İİBF Mezunu",
                "kadro_tipi": "sozlesmeli",
                "kontenjan": 5,
                "kpss": {"var": True, "puan_turu": "P3", "asgari_puan": 65.0},
                "yds": {"var": False, "asgari_puan": None},
                "bolumler": ["İktisat", "İşletme"],
                "bolum_belirsiz": False,
                "dayanak_alintisi": "5 İİBF mezunu",
                "guven": "yuksek",
            },
            {
                "unvan": "Hemşire",
                "kadro_tipi": "sozlesmeli",
                "kontenjan": 2,
                "kpss": {"var": True, "puan_turu": "P3", "asgari_puan": 60.0},
                "yds": {"var": False, "asgari_puan": None},
                "bolumler": ["Hemşirelik"],
                "bolum_belirsiz": False,
                "dayanak_alintisi": "2 Hemşire",
                "guven": "yuksek",
            },
        ]
    data = IlanExtraction.model_validate(
        {
            "kurum": kurum,
            "baslik": baslik,
            "toplam_kontenjan": toplam_kontenjan,
            "basvuru_baslangic": baslangic.isoformat(),
            "basvuru_bitis": bitis.isoformat(),
            "kadrolar": kadrolar,
        }
    )
    return ExtractionResult(data=data, needs_review=False)


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_kamuilan.db"
    test_engine = create_engine_from_url(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=test_engine)
    TestingSession = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        test_engine.dispose()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


class TestRepository:
    def test_upsert_coklu_kadro_idempotent(self, db_session: Session) -> None:
        res1 = _make_extraction(toplam_kontenjan=11)
        ilan1 = upsert_ilan_from_extraction(
            db_session,
            kod="kod-1",
            belge_anahtari="sha256:test-kod-1",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=kod-1",
            result=res1,
        )
        assert len(ilan1.kadrolar) == 3
        assert ilan1.status == "islendi"
        assert ilan1.kontenjan_uyumsuz is False

        meslek_map = {k.unvan: k.meslek_alanlari for k in ilan1.kadrolar}
        assert meslek_map["Mühendis"] == ["elektrik_elektronik", "yazilim_bilisim"]
        assert meslek_map["İİBF Mezunu"] == ["isletme_iktisat"]
        assert meslek_map["Hemşire"] == ["saglik"]
        assert db_session.scalar(select(func.count()).select_from(KadroMeslek)) == 4

        # Aynı kod ile güncelleme: kadrolar yenilenmeli, çiftlenmemeli
        res2 = _make_extraction(
            toplam_kontenjan=6,
            kadrolar=[
                {
                    "unvan": "Uzman Yardımcısı",
                    "kadro_tipi": "memur",
                    "kontenjan": 6,
                    "kpss": {"var": True, "puan_turu": "P3", "asgari_puan": 75.0},
                    "yds": {"var": False, "asgari_puan": None},
                    "bolumler": ["Hukuk"],
                    "bolum_belirsiz": False,
                    "guven": "yuksek",
                }
            ],
        )
        ilan2 = upsert_ilan_from_extraction(
            db_session,
            kod="kod-1",
            belge_anahtari="sha256:test-kod-1",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=kod-1",
            result=res2,
        )
        assert ilan1.id == ilan2.id
        assert ilan2.toplam_kontenjan == 6
        assert len(ilan2.kadrolar) == 1
        assert ilan2.kadrolar[0].unvan == "Uzman Yardımcısı"
        assert ilan2.kadrolar[0].meslek_alanlari == ["hukuk"]

        # Eski kadro-meslek kayıtları cascade ile temizlenmiş olmalı
        assert db_session.scalar(select(func.count()).select_from(KadroMeslek)) == 1

    def test_kontenjan_uyumsuz_inceleme_bekliyor(self, db_session: Session) -> None:
        # toplam_kontenjan=20 ama kadrolar toplamı=11
        res = _make_extraction(toplam_kontenjan=20)
        ilan = upsert_ilan_from_extraction(
            db_session,
            kod="kod-mismatch",
            belge_anahtari="sha256:test-kod-mismatch",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=kod-mismatch",
            result=res,
        )
        assert ilan.kontenjan_uyumsuz is True
        assert ilan.status == "inceleme_bekliyor"

    def test_inceleme_bekliyor_kaydi(self, db_session: Session) -> None:
        bad = ExtractionResult(
            data=None, needs_review=True, error="Şema doğrulama hatası"
        )
        ilan = upsert_ilan_from_extraction(
            db_session,
            kod="kod-bad",
            belge_anahtari="sha256:test-kod-bad",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=kod-bad",
            result=bad,
            card_kurum="Örnek Kurum",
            card_baslik="Örnek Başlık",
        )
        assert ilan.status == "inceleme_bekliyor"
        assert ilan.error_message == "Şema doğrulama hatası"
        assert ilan.kurum == "Örnek Kurum"

    def test_bekliyor_ilan_kaydi(self, db_session: Session) -> None:
        ilan = upsert_pending_ilan(
            db_session,
            kod="kod-pending",
            belge_anahtari="sha256:test-kod-pending",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=kod-pending",
            card_kurum="Bekleyen Kurum",
            card_baslik="Bekleyen İlan",
        )
        assert ilan.status == "bekliyor"
        assert ilan.kadrolar == []

    def test_suresi_dolan_ilan_otomatik_kapanir(self, db_session: Session) -> None:
        today = date.today()
        expired_res = _make_extraction(
            basvuru_baslangic=today - timedelta(days=10),
            basvuru_bitis=today - timedelta(days=1),
        )
        expired_ilan = upsert_ilan_from_extraction(
            db_session,
            kod="kod-exp",
            belge_anahtari="sha256:test-kod-exp",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=kod-exp",
            result=expired_res,
            today=today - timedelta(days=5),
        )
        assert expired_ilan.status == "islendi"

        closed_count = close_expired_ilanlar(db_session, today=today)
        assert closed_count == 1
        db_session.refresh(expired_ilan)
        assert expired_ilan.status == "kapandi"


class TestApiEndpoints:
    def _seed(self, db_session: Session) -> tuple[int, int, int]:
        today = date.today()
        i1 = upsert_ilan_from_extraction(
            db_session,
            kod="k1",
            belge_anahtari="sha256:test-k1",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=k1",
            result=_make_extraction(
                kurum="Örnek Üniversitesi",
                baslik="Personel Alım İlanı",
                basvuru_baslangic=today - timedelta(days=1),
                basvuru_bitis=today + timedelta(days=7),
            ),
        )
        i2 = upsert_pending_ilan(
            db_session,
            kod="k2",
            belge_anahtari="sha256:test-k2",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=k2",
            card_kurum="Eti Maden",
            card_baslik="Bekleyen İlan",
        )
        i3 = upsert_ilan_from_extraction(
            db_session,
            kod="k3",
            belge_anahtari="sha256:test-k3",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=k3",
            result=_make_extraction(
                kurum="Eski Kurum",
                baslik="Süresi Dolmuş İlan",
                basvuru_baslangic=today - timedelta(days=20),
                basvuru_bitis=today - timedelta(days=2),
            ),
        )
        return i1.id, i2.id, i3.id

    def test_health(self, client: TestClient) -> None:
        resp = client.get("/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert "last_successful_scrape_at" in body

    def test_liste_kaynak_sirasina_gore_gelir(self, db_session: Session) -> None:
        from db.repository import list_ilanlar

        today = date.today()
        # Eklenme sırası ile yayın sırası kasıtlı olarak TERS.
        for idx, sira in enumerate([3, 1, 2]):
            upsert_ilan_from_extraction(
                db_session,
                kod=f"sira-{idx}",
                belge_anahtari=f"sha256:test-sira-{idx}",
                detay_url=f"https://x/s{idx}",
                result=_make_extraction(
                    kurum=f"Kurum {idx}",
                    baslik=f"İlan {idx}",
                    basvuru_baslangic=today,
                    basvuru_bitis=today + timedelta(days=5),
                ),
                kaynak_sira=sira,
            )

        rows, _ = list_ilanlar(db_session, limit=10)
        assert [r.kaynak_sira for r in rows] == [1, 2, 3]
        assert [r.kurum for r in rows] == ["Kurum 1", "Kurum 2", "Kurum 0"]

    def test_listeleme_sayfali_ve_ic_ice_kadrolar(
        self, client: TestClient, db_session: Session
    ) -> None:
        self._seed(db_session)
        resp = client.get("/api/ilanlar", params={"limit": 2, "offset": 0})
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 3
        assert len(body["items"]) == 2
        assert body["limit"] == 2
        assert body["offset"] == 0

        # En yeni veya kadrolu öğe kontrolü
        islendi_resp = client.get("/api/ilanlar", params={"durum": "islendi"})
        assert islendi_resp.status_code == 200
        islendi_body = islendi_resp.json()
        assert islendi_body["total"] == 1
        item = islendi_body["items"][0]
        assert len(item["kadrolar"]) == 3
        assert item["toplam_kontenjan"] == 11
        assert item["kalan_gun"] is not None

        muhendis = next(k for k in item["kadrolar"] if k["unvan"] == "Mühendis")
        assert muhendis["meslek_alanlari"] == [
            "elektrik_elektronik",
            "yazilim_bilisim",
        ]

    def test_listeleme_arsiv_kapandi(
        self, client: TestClient, db_session: Session
    ) -> None:
        self._seed(db_session)
        resp = client.get("/api/ilanlar", params={"durum": "kapandi"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["kurum"] == "Eski Kurum"

    def test_tekil_ilan_detay_ve_404(
        self, client: TestClient, db_session: Session
    ) -> None:
        i1_id, _, _ = self._seed(db_session)
        resp = client.get(f"/api/ilanlar/{i1_id}")
        assert resp.status_code == 200
        detail = resp.json()
        assert detail["id"] == i1_id
        assert len(detail["kadrolar"]) == 3

        resp_404 = client.get("/api/ilanlar/999999")
        assert resp_404.status_code == 404

    def test_meslek_filtresi(self, client: TestClient, db_session: Session) -> None:
        self._seed(db_session)

        # Mühendis kadrosu yazilim_bilisim + elektrik_elektronik etiketli
        # (_seed iki ilan ekliyor: aktif i1 ve süresi dolmuş i3 aynı kadroları taşır)
        yazilim = client.get("/api/ilanlar", params={"meslek": "yazilim_bilisim"})
        assert yazilim.status_code == 200
        body = yazilim.json()
        assert body["total"] == 2
        assert {item["kurum"] for item in body["items"]} == {
            "Örnek Üniversitesi",
            "Eski Kurum",
        }

        # Sağlık yalnızca hemşire kadrosuna ait
        saglik = client.get("/api/ilanlar", params={"meslek": "saglik"})
        assert saglik.status_code == 200
        assert saglik.json()["total"] == 2

        # Etiketsiz alan için boş sonuç
        hukuk = client.get("/api/ilanlar", params={"meslek": "hukuk"})
        assert hukuk.status_code == 200
        assert hukuk.json()["total"] == 0

    def test_meslek_filtresi_gecersiz_deger(self, client: TestClient) -> None:
        resp = client.get("/api/ilanlar", params={"meslek": "uzay_bilimi"})
        assert resp.status_code == 422

    def test_meslek_sayimlari(self, client: TestClient, db_session: Session) -> None:
        self._seed(db_session)
        resp = client.get("/api/meslekler")
        assert resp.status_code == 200
        body = resp.json()

        assert body["yazilim_bilisim"] == {"label": "Yazılım / Bilişim", "count": 2}
        assert body["elektrik_elektronik"]["count"] == 2
        assert body["isletme_iktisat"]["count"] == 2
        assert body["saglik"]["count"] == 2
        # Etiketsiz alanlar sıfırla listelenir
        assert body["hukuk"] == {"label": "Hukuk", "count": 0}
        assert len(body) == 12

    def test_meslek_filtresi_sayfalama(
        self, client: TestClient, db_session: Session
    ) -> None:
        today = date.today()
        for idx in range(3):
            upsert_ilan_from_extraction(
                db_session,
                kod=f"yzl-{idx}",
                belge_anahtari=f"sha256:test-yzl-{idx}",
                detay_url=f"https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=yzl-{idx}",
                result=_make_extraction(
                    kurum=f"Kurum {idx}",
                    baslik=f"Yazılım İlanı {idx}",
                    basvuru_baslangic=today - timedelta(days=1),
                    basvuru_bitis=today + timedelta(days=5),
                ),
            )

        page1 = client.get(
            "/api/ilanlar",
            params={"meslek": "yazilim_bilisim", "limit": 2, "offset": 0},
        )
        assert page1.status_code == 200
        body1 = page1.json()
        assert body1["total"] == 3
        assert len(body1["items"]) == 2

        page2 = client.get(
            "/api/ilanlar",
            params={"meslek": "yazilim_bilisim", "limit": 2, "offset": 2},
        )
        body2 = page2.json()
        assert len(body2["items"]) == 1

        # Aynı ilan birden fazla kadroda eşleşse bile tek kez sayılır
        returned = [i["id"] for i in body1["items"] + body2["items"]]
        assert len(returned) == len(set(returned)) == 3
