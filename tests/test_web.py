"""
tests/test_web.py

R5 SSR web sayfaları (FastAPI + Jinja2) testleri — çoklu kadro kart tasarımı.
Tamamen ağsızdır; geçici SQLite veritabanı ve TestClient kullanır.
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.main import app
from db.models import Base
from db.repository import upsert_ilan_from_extraction, upsert_pending_ilan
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
    bitis = basvuru_bitis or (today + timedelta(days=8))
    if kadrolar is None:
        kadrolar = [
            {
                "unvan": "Mühendis",
                "kadro_tipi": "sozlesmeli",
                "kontenjan": 4,
                "kpss": {"var": True, "puan_turu": "P3", "asgari_puan": 70.0},
                "yds": {"var": True, "asgari_puan": 60.0},
                "bolumler": ["Bilgisayar Mühendisliği", "Makine Mühendisliği"],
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
                "bolum_belirsiz": True,
                "dayanak_alintisi": "5 İİBF mezunu",
                "guven": "orta",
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
    db_file = tmp_path / "test_web.db"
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


class TestWebPages:
    def _seed(self, db_session: Session) -> tuple[int, int, int, int]:
        today = date.today()
        i1 = upsert_ilan_from_extraction(
            db_session,
            kod="web-1", belge_anahtari="sha256:test-web-1",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=web-1",
            result=_make_extraction(),
            yayın_tarihi=today - timedelta(days=1),
        )
        i2 = upsert_pending_ilan(
            db_session,
            kod="web-2", belge_anahtari="sha256:test-web-2",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=web-2",
            card_kurum="Bekleyen Kurum",
            card_baslik="Bekleyen Personel İlanı",
        )
        i3 = upsert_ilan_from_extraction(
            db_session,
            kod="web-3", belge_anahtari="sha256:test-web-3",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=web-3",
            result=_make_extraction(
                kurum="Eski Kurum",
                baslik="Kapanmış İlan",
                basvuru_baslangic=today - timedelta(days=20),
                basvuru_bitis=today - timedelta(days=2),
            ),
        )
        i4 = upsert_ilan_from_extraction(
            db_session,
            kod="web-4", belge_anahtari="sha256:test-web-4",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=web-4",
            result=_make_extraction(
                kurum="Tutarsız Kurum",
                baslik="Kontenjan Uyuşmazlığı İlanı",
                toplam_kontenjan=99,  # kadrolar toplamı 11 != 99
            ),
        )
        return i1.id, i2.id, i3.id, i4.id

    def test_ana_sayfa_coklu_kadro_ve_durumlar(
        self, client: TestClient, db_session: Session
    ) -> None:
        self._seed(db_session)
        resp = client.get("/")
        assert resp.status_code == 200
        html = resp.text

        # Çoklu kadro içeriği
        assert "Örnek Üniversitesi" in html
        assert "11 kişi" in html
        assert "Mühendis:" in html
        assert "4 kişi" in html
        assert "İİBF Mezunu:" in html
        assert "5 kişi" in html
        assert "Hemşire:" in html
        assert "2 kişi" in html
        assert "Bilgisayar Mühendisliği" in html

        # Bekliyor ve Kapandı durumları
        assert "Özet hazırlanıyor" in html
        assert "Bekleyen Kurum" in html
        assert "Kapandı" in html

        # Uyarılar ve footer
        assert "Bu alanı resmî ilandan kontrol edin" in html
        assert "Kadro kontenjanlarının toplamı ilan toplamıyla eşleşmiyor" in html
        assert (
            "Özetler ilan metninden otomatik çıkarılır. Başvurmadan önce resmî ilan metnini kontrol edin."
            in html
        )
        # Resmî sitede arama notu
        assert "Resmî sitede bu bilgilerle ara" in html

        # Filtre/arama kutusu olmamalı
        assert 'name="q"' not in html
        # Kapsam notu
        assert (
            "yalnızca A Grubu, B Grubu ve Sözleşmeli Personel ilanlarının özetleri gösterilir"
            in html
        )

    def test_detay_sayfasi_ve_404(
        self, client: TestClient, db_session: Session
    ) -> None:
        i1_id, _, _, _ = self._seed(db_session)
        resp = client.get(f"/ilan/{i1_id}")
        assert resp.status_code == 200
        html = resp.text
        assert "Örnek Üniversitesi" in html
        assert "Kadro Kırılımı (3 kadro)" in html
        assert "Dayanak alıntısı:" in html

        resp_404 = client.get("/ilan/999999")
        assert resp_404.status_code == 404

    def test_bos_veritabani_ana_sayfa(self, client: TestClient) -> None:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "Şu an kayıtlı ilan bulunmuyor" in resp.text

    def test_sayfalama_birinci_sayfa_navigasyon(
        self, client: TestClient, db_session: Session
    ) -> None:
        """21 ilan → 2 sayfa; sayfa-1'de 'Sonraki' linki görünmeli, 'Önceki' devre dışı."""
        today = date.today()
        for i in range(21):
            upsert_pending_ilan(
                db_session,
                kod=f"page-test-{i}",
                belge_anahtari=f"page-test-{i}",
                detay_url=f"https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=pt{i}",
                card_kurum=f"Kurum {i}",
                card_baslik=f"İlan {i}",
                yayın_tarihi=today,
            )

        resp = client.get("/?page=1")
        assert resp.status_code == 200
        html = resp.text
        # Sayfalama nav görünmeli
        assert "Sonraki →" in html
        # Önceki devre dışı (href olmamalı)
        assert 'href="/?page=0"' not in html
        assert "pagination-btn--disabled" in html
        # Sayfa bilgisi
        assert "1 / 2" in html

    def test_sayfalama_son_sayfa_navigasyon(
        self, client: TestClient, db_session: Session
    ) -> None:
        """21 ilan → sayfa-2'de 'Önceki' linki görünmeli, 'Sonraki' devre dışı."""
        today = date.today()
        for i in range(21):
            upsert_pending_ilan(
                db_session,
                kod=f"page2-test-{i}",
                belge_anahtari=f"page2-test-{i}",
                detay_url=f"https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=p2t{i}",
                card_kurum=f"Kurum {i}",
                card_baslik=f"İlan {i}",
                yayın_tarihi=today,
            )

        resp = client.get("/?page=2")
        assert resp.status_code == 200
        html = resp.text
        # Önceki linki görünmeli
        assert 'href="/?page=1"' in html
        # Sonraki devre dışı
        assert "pagination-btn--disabled" in html
        # Sayfa bilgisi
        assert "2 / 2" in html

    def test_sayfalama_tek_sayfa_gorünmez(
        self, client: TestClient, db_session: Session
    ) -> None:
        """4 ilan → 1 sayfa; sayfalama nav bloğu hiç görünmemeli."""
        self._seed(db_session)
        resp = client.get("/")
        assert resp.status_code == 200
        # 4 ilan < PAGE_SIZE(20) → sayfalama yok
        assert "pagination" not in resp.text

    def test_kapandi_etiketi_ana_sayfada(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Kapandı ilanı 'Kapandı' rozeti ve 'ilan-card--closed' CSS sınıfıyla gösterilmeli."""
        self._seed(db_session)
        resp = client.get("/")
        assert resp.status_code == 200
        html = resp.text
        assert "Kapandı" in html
        assert "ilan-card--closed" in html
        assert "Kapanmış İlan" in html

    def test_gecersiz_sayfa_numarasi_min_1(
        self, client: TestClient, db_session: Session
    ) -> None:
        """page=0 veya negatif → sayfa 1 olarak işlenmeli, 200 dönmeli."""
        self._seed(db_session)
        resp = client.get("/?page=0")
        assert resp.status_code == 200
        resp_neg = client.get("/?page=-5")
        assert resp_neg.status_code == 200

    def test_kontenjan_bosken_tek_basina_kisi_yazmaz(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Toplam kontenjan null iken 'Belirtilmemiş' yazmalı, tek başına 'kişi' görünmemeli."""
        upsert_ilan_from_extraction(
            db_session,
            kod="web-null-kontenjan", belge_anahtari="sha256:test-web-null-kontenjan",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=nullk",
            result=_make_extraction(
                kurum="Kontenjanı Belirsiz Kurum",
                baslik="Uzman Alımı",
                toplam_kontenjan=None,
                kadrolar=[
                    {
                        "unvan": "Uzman",
                        "kadro_tipi": "sozlesmeli",
                        "kontenjan": None,
                        "kpss": {"var": False, "puan_turu": None, "asgari_puan": None},
                        "yds": {"var": False, "asgari_puan": None},
                        "bolumler": [],
                        "bolum_belirsiz": False,
                        "dayanak_alintisi": "Uzman alınacaktır",
                        "guven": "orta",
                    }
                ],
            ),
        )
        resp = client.get("/")
        assert resp.status_code == 200
        html = resp.text
        assert "<strong>Toplam:</strong>\n        \n          Belirtilmemiş" in html or "Belirtilmemiş" in html
        # '<strong></strong>\n           kişi' gibi sayı olmadan 'kişi' olmamalı
        assert "<strong></strong>" not in html
        assert "None kişi" not in html

    def test_islenmemis_ve_inceleme_bekliyor_etiketleri(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Bekliyor ve inceleme_bekliyor ilanlarında yeşil 'Aktif' rozeti olmamalı."""
        upsert_pending_ilan(
            db_session,
            kod="web-pending-only", belge_anahtari="sha256:test-web-pending-only",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=pend",
            card_kurum="Bekleyen Kurum",
            card_baslik="Bekleyen İlan",
        )
        upsert_ilan_from_extraction(
            db_session,
            kod="web-review-only", belge_anahtari="sha256:test-web-review-only",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=rev",
            result=ExtractionResult(
                data=None, needs_review=True, error="Şema doğrulama hatası"
            ),
            card_kurum="İnceleme Kurumu",
            card_baslik="İnceleme İlanı",
        )

        resp = client.get("/")
        assert resp.status_code == 200
        html = resp.text
        assert "Özet hazırlanıyor" in html
        assert "İnceleme Bekliyor" in html
        assert "Resmî ilandan kontrol edin" in html
        # Aktif ilan olmadığı için yeşil Aktif rozeti hiç çıkmamalı
        assert "badge-active" not in html

    def test_tek_sutun_ve_baslikta_kapandi_yok(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Kartlar tek sütunda (.cards-list) olmalı ve başlıkta '(Kapandı)' olmamalı."""
        today = date.today()
        upsert_ilan_from_extraction(
            db_session,
            kod="web-closed-clean", belge_anahtari="sha256:test-web-closed-clean",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=cc",
            result=_make_extraction(
                kurum="Kapalı Kurum",
                baslik="Mühendis Alımı",
                basvuru_baslangic=today - timedelta(days=20),
                basvuru_bitis=today - timedelta(days=2),
            ),
        )
        resp = client.get("/")
        assert resp.status_code == 200
        html = resp.text
        assert 'class="cards-list"' in html
        assert 'class="cards-grid"' not in html
        assert "(Kapandı)" not in html
        assert "Kapandı" in html

    def test_meslek_filtre_cubugu_render(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Filtre çubuğu yalnızca sayısı > 0 olan alanları gösterir."""
        self._seed(db_session)
        resp = client.get("/")
        assert resp.status_code == 200
        html = resp.text

        assert 'class="meslek-filter"' in html
        assert "Yazılım / Bilişim" in html
        assert "Sağlık" in html
        assert "İşletme / İktisat" in html
        # Örnek veride hukuk etiketi yok → çip görünmemeli
        assert ">Hukuk <" not in html
        # Tümü çipi her zaman görünür
        assert "Tümü" in html

    def test_meslek_filtresi_ilanlari_daraltir(
        self, client: TestClient, db_session: Session
    ) -> None:
        """meslek parametresi yalnızca etiketli ilanları getirmeli ve aktif çipi işaretlemeli."""
        self._seed(db_session)
        resp = client.get("/?meslek=saglik")
        assert resp.status_code == 200
        html = resp.text

        # İki ilan hemşire kadrosu taşıyor (i1 ve kapandı i3)
        assert "Örnek Üniversitesi" in html
        assert "Eski Kurum" in html
        assert "Tutarsız Kurum" in html
        # Bekleyen ilanın kadrosu yok → filtrelenmiş listede olmamalı
        assert "Bekleyen Kurum" not in html

        # Aktif çip işaretli ve temizleme linki var
        assert "meslek-chip--aktif" in html
        assert "Filtreyi temizle" in html
        assert "Sağlık</strong>" in html or "Sağlık" in html

        # "Tümü" çipi filtrelenmiş değil, genel ilan sayısını göstermeli (4)
        assert 'Tümü <span class="meslek-chip-count">4</span>' in html

    def test_meslek_filtresi_gecersiz_deger_yoksayilir(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Geçersiz meslek parametresi filtresiz listeye düşer, 200 döner."""
        self._seed(db_session)
        resp = client.get("/?meslek=uzay_bilimi")
        assert resp.status_code == 200
        html = resp.text
        assert "Bekleyen Kurum" in html  # filtresiz → bekleyen de görünür
        # Yalnızca "Tümü" çipi aktif olmalı; meslek çiplerinden hiçbiri aktif değil
        assert html.count('aria-current="page"') == 1

    def test_meslek_filtresi_sayfalamayi_korur(
        self, client: TestClient, db_session: Session
    ) -> None:
        """21 etiketli ilan → sayfa 2 linki meslek parametresini taşımalı."""
        today = date.today()
        for i in range(21):
            upsert_ilan_from_extraction(
                db_session,
                kod=f"mf-page-{i}",
                belge_anahtari=f"mf-page-{i}",
                detay_url=f"https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=mfp{i}",
                result=_make_extraction(
                    kurum=f"Kurum {i}",
                    baslik=f"İlan {i}",
                    basvuru_baslangic=today - timedelta(days=1),
                    basvuru_bitis=today + timedelta(days=5),
                ),
            )

        resp = client.get("/?meslek=saglik")
        assert resp.status_code == 200
        assert 'href="/?page=2&amp;meslek=saglik"' in resp.text

    def test_meslek_filtresinde_bos_sonuc(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Etiketsiz bir alan seçilirse boş durum mesajı ve geri dönüş linki gösterilir."""
        self._seed(db_session)
        # hukuk: hiçbir kadroda yok
        resp = client.get("/?meslek=hukuk")
        assert resp.status_code == 200
        html = resp.text
        assert "alanında etiketlenmiş ilan bulunmuyor" in html
        assert "Tüm ilanlara dön" in html

    def test_kadro_meslek_rozetleri(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Kart ve detay sayfasında meslek rozetleri etiket metniyle görünür."""
        i1_id, _, _, _ = self._seed(db_session)

        home = client.get("/")
        assert home.status_code == 200
        assert 'class="meslek-tags"' in home.text
        assert 'href="/?meslek=yazilim_bilisim"' in home.text

        detail = client.get(f"/ilan/{i1_id}")
        assert detail.status_code == 200
        assert 'class="kadro-header-badges"' in detail.text
        assert "Yazılım / Bilişim" in detail.text
        assert 'href="/?meslek=saglik"' in detail.text
