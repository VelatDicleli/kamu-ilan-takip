"""
tests/test_extractor.py

OpenRouter çıkarım modülü testleri (çoklu kadro + kural tabanlı ayrıştırma).
Ağa bağlanmaz — fixtures/ metinleri ve sahte (mock) API yanıtları kullanır.
"""

from __future__ import annotations

import json
import sys
import tempfile
from collections.abc import Generator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).parent.parent))

from db.models import Base
from db.session import create_engine_from_url
from extractor.budget import DailyBudgetTracker
from extractor.pipeline import extract_ilan
from extractor.prompt import build_user_prompt, parse_json_response
from extractor.rules import parse_date_range, parse_rule_based_fields
from extractor.schemas import IlanExtraction

FIXTURES = Path(__file__).parent.parent / "fixtures"


def _valid_payload(**overrides: object) -> dict[str, object]:
    """Geçerli çoklu kadro örnek JSON çıkarım sözlüğü üretir."""
    base: dict[str, object] = {
        "kurum": "Bandırma Onyedi Eylül Üniversitesi",
        "baslik": "4/B Sözleşmeli Personel Alım İlanı",
        "toplam_kontenjan": 7,
        "basvuru_baslangic": "2026-11-30",
        "basvuru_bitis": "2026-12-15",
        "kadrolar": [
            {
                "unvan": "Mühendis",
                "kadro_tipi": "sozlesmeli",
                "kontenjan": 4,
                "kpss": {"var": True, "puan_turu": "P3", "asgari_puan": 60.0},
                "yds": {"var": False, "asgari_puan": None},
                "bolumler": [
                    "Bilgisayar Mühendisliği",
                    "Elektrik-Elektronik Mühendisliği",
                ],
                "bolum_belirsiz": False,
                "dayanak_alintisi": "2026 KPSS(B) grubu P3 puan türü",
                "guven": "yuksek",
            },
            {
                "unvan": "Hemşire",
                "kadro_tipi": "sozlesmeli",
                "kontenjan": 3,
                "kpss": {"var": True, "puan_turu": "P3", "asgari_puan": 60.0},
                "yds": {"var": False, "asgari_puan": None},
                "bolumler": ["Hemşirelik"],
                "bolum_belirsiz": False,
                "dayanak_alintisi": "Hemşirelik lisans mezunu",
                "guven": "yuksek",
            },
        ],
    }
    base.update(overrides)
    return base


class FakeLLMClient:
    """Sırayla önceden tanımlı yanıtlar döndüren ağsız sahte istemci."""

    def __init__(
        self, responses: list[str], model: str = "nvidia/nemotron-3.5-super-vl:free"
    ) -> None:
        self.responses = list(responses)
        self.model = model
        self.calls: list[tuple[str, str]] = []

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.calls.append((system_prompt, user_prompt))
        if not self.responses:
            raise RuntimeError("FakeLLMClient için yanıt kalmadı.")
        return self.responses.pop(0)


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_ext.db"
    engine = create_engine_from_url(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# Şema ve mantık kuralları testleri
# ---------------------------------------------------------------------------


class TestIlanExtractionSchema:
    def test_gecerli_coklu_kadro_dogrulaniyor(self) -> None:
        obj = IlanExtraction.model_validate(_valid_payload())
        assert obj.kurum == "Bandırma Onyedi Eylül Üniversitesi"
        assert obj.toplam_kontenjan == 7
        assert len(obj.kadrolar) == 2
        assert obj.kontenjan_uyumsuz is False
        assert obj.kadrolar[0].kpss.asgari_puan == 60.0

    def test_kadro_toplami_uyumsuzsa_isaretlenir(self) -> None:
        # toplam_kontenjan=10, ama kadrolar toplamı 4+3=7
        obj = IlanExtraction.model_validate(_valid_payload(toplam_kontenjan=10))
        assert obj.kontenjan_uyumsuz is True

    def test_bitis_tarihi_baslangictan_once_olamaz(self) -> None:
        payload = _valid_payload(
            basvuru_baslangic="2026-12-15",
            basvuru_bitis="2026-11-30",
        )
        with pytest.raises(ValidationError, match="tarihinden önce olamaz"):
            IlanExtraction.model_validate(payload)

    @pytest.mark.parametrize("puan", [-1, 100.5, 150])
    def test_kpss_puani_aralik_disi_reddedilir(self, puan: float) -> None:
        kadrolar = list(_valid_payload()["kadrolar"])  # type: ignore[arg-type]
        k0 = dict(kadrolar[0])
        k0["kpss"] = {"var": True, "puan_turu": "P3", "asgari_puan": puan}
        with pytest.raises(ValidationError):
            IlanExtraction.model_validate(_valid_payload(kadrolar=[k0]))

    @pytest.mark.parametrize("puan", [-5, 101])
    def test_yds_puani_aralik_disi_reddedilir(self, puan: float) -> None:
        kadrolar = list(_valid_payload()["kadrolar"])  # type: ignore[arg-type]
        k0 = dict(kadrolar[0])
        k0["yds"] = {"var": True, "asgari_puan": puan}
        with pytest.raises(ValidationError):
            IlanExtraction.model_validate(_valid_payload(kadrolar=[k0]))

    @pytest.mark.parametrize("kontenjan", [0, -3])
    def test_kontenjan_pozitif_olmali(self, kontenjan: int) -> None:
        with pytest.raises(ValidationError):
            IlanExtraction.model_validate(_valid_payload(toplam_kontenjan=kontenjan))

    def test_bos_kadrolar_reddedilir(self) -> None:
        with pytest.raises(ValidationError):
            IlanExtraction.model_validate(_valid_payload(kadrolar=[]))

    def test_bolumler_tekillesir_ve_temizlenir(self) -> None:
        kadrolar = list(_valid_payload()["kadrolar"])  # type: ignore[arg-type]
        k0 = dict(kadrolar[0])
        k0["bolumler"] = [" Makine Mühendisliği ", "", "Makine Mühendisliği"]
        obj = IlanExtraction.model_validate(_valid_payload(kadrolar=[k0]))
        assert obj.kadrolar[0].bolumler == ["Makine Mühendisliği"]


# ---------------------------------------------------------------------------
# Kural tabanlı ön-ayrıştırma testleri
# ---------------------------------------------------------------------------


class TestRuleBasedParser:
    def test_sayisal_tarih_araligi(self) -> None:
        start, end = parse_date_range("Başvurular 07.12.2026 - 11.12.2026 tarihleri arasındadır.")
        assert start == date(2026, 12, 7)
        assert end == date(2026, 12, 11)

    def test_turkce_ay_araligi(self) -> None:
        start, end = parse_date_range("30 Kasım - 15 Aralık", reference_year=2026)
        assert start == date(2026, 11, 30)
        assert end == date(2026, 12, 15)

    def test_fixture_metinlerden_kurum_ve_ilan_no(self) -> None:
        txt_path = FIXTURES / "ilan_3_text.txt"
        if not txt_path.exists():
            pytest.skip("Fixture bulunamadı.")
        text = txt_path.read_text(encoding="utf-8")
        fields = parse_rule_based_fields(
            text, card_tarih="30 Kasım - 15 Aralık", reference_year=2026
        )
        assert fields.kurum == "Bandırma Onyedi Eylül Üniversitesi Rektörlüğünden"
        assert fields.ilan_no == "2026-02"
        assert fields.basvuru_baslangic == date(2026, 11, 30)
        assert fields.basvuru_bitis == date(2026, 12, 15)


# ---------------------------------------------------------------------------
# Prompt ve JSON ayrıştırma testleri
# ---------------------------------------------------------------------------


class TestPromptAndJsonParse:
    def test_duz_json_parse(self) -> None:
        raw = json.dumps(_valid_payload(), ensure_ascii=False)
        parsed = parse_json_response(raw)
        assert parsed["toplam_kontenjan"] == 7

    def test_markdown_fence_json_parse(self) -> None:
        raw = "İşte sonuç:\n```json\n" + json.dumps(_valid_payload()) + "\n```"
        parsed = parse_json_response(raw)
        assert len(parsed["kadrolar"]) == 2

    def test_bos_yanit_hata(self) -> None:
        with pytest.raises(ValueError):
            parse_json_response("   ")

    def test_build_user_prompt_hata_ekler(self) -> None:
        prompt = build_user_prompt(
            "Örnek ilan metni", validation_error="kontenjan > 0 olmalı"
        )
        assert "kontenjan > 0 olmalı" in prompt


# ---------------------------------------------------------------------------
# Pipeline (önbellek + bütçe + yeniden deneme + inceleme bekliyor) testleri
# ---------------------------------------------------------------------------


class TestExtractionPipeline:
    @pytest.mark.parametrize("fixture_name", ["ilan_1_text.txt", "ilan_3_text.txt"])
    def test_gercek_fixture_metinleri_ile_coklu_kadro_cikarim(
        self, fixture_name: str, db_session: Session
    ) -> None:
        txt_path = FIXTURES / fixture_name
        if not txt_path.exists():
            pytest.skip(f"{fixture_name} bulunamadı.")
        ilan_text = txt_path.read_text(encoding="utf-8")

        fake = FakeLLMClient([json.dumps(_valid_payload(), ensure_ascii=False)])
        budget = DailyBudgetTracker(daily_limit=50, threshold_ratio=0.90)

        res = extract_ilan(
            ilan_text,
            fake,
            card_tarih="30 Kasım - 15 Aralık",
            db=db_session,
            budget_tracker=budget,
        )

        assert not res.needs_review
        assert not res.budget_exhausted
        assert res.data is not None
        assert len(res.data.kadrolar) == 2
        assert res.attempts == 1
        assert len(fake.calls) == 1

        # Aynı metin tekrar gelince DB önbellekten dönmeli, API'ye gitmemeli
        res_cached = extract_ilan(
            ilan_text,
            fake,
            db=db_session,
            budget_tracker=budget,
        )
        assert res_cached.from_cache is True
        assert len(fake.calls) == 1

    def test_butce_dolunca_bekliyor_kalir(self, db_session: Session) -> None:
        budget = DailyBudgetTracker(daily_limit=10, threshold_ratio=0.90)
        now = datetime.now(UTC)
        budget.record_request(db_session, count=9, now_utc=now)  # %90 doldu

        fake = FakeLLMClient([json.dumps(_valid_payload())])
        res = extract_ilan(
            "Yeterince uzun örnek bir kamu personel alım ilanı metni.",
            fake,
            db=db_session,
            budget_tracker=budget,
        )
        assert res.budget_exhausted is True
        assert res.needs_review is False
        assert res.data is None
        assert len(fake.calls) == 0

    def test_gecersiz_ilk_yanitta_bir_kez_yeniden_dener(self) -> None:
        bad_json = json.dumps(_valid_payload(toplam_kontenjan=-5))
        good_json = json.dumps(_valid_payload(toplam_kontenjan=7))
        fake = FakeLLMClient([bad_json, good_json])

        with tempfile.TemporaryDirectory() as tmp:
            res = extract_ilan(
                "Yeterince uzun örnek bir kamu personel alım ilanı metni.",
                fake,
                cache_dir=Path(tmp),
            )

        assert not res.needs_review
        assert res.data is not None
        assert res.data.toplam_kontenjan == 7
        assert res.attempts == 2
        assert len(fake.calls) == 2
        assert "ÖNCEKİ ÇIKTI HATASI" in fake.calls[1][1]

    def test_iki_deneme_de_gecersizse_inceleme_bekliyor(self) -> None:
        bad1 = "Bu geçerli bir JSON değil"
        bad2 = json.dumps(
            _valid_payload(basvuru_baslangic="2026-12-20", basvuru_bitis="2026-12-01")
        )
        fake = FakeLLMClient([bad1, bad2])

        with tempfile.TemporaryDirectory() as tmp:
            res = extract_ilan(
                "Yeterince uzun örnek bir kamu personel alım ilanı metni.",
                fake,
                cache_dir=Path(tmp),
            )

        assert res.needs_review is True
        assert res.data is None
        assert res.error is not None
        assert res.attempts == 2

    def test_kisa_metin_apiye_gitmeden_inceleme_bekliyor(self) -> None:
        fake = FakeLLMClient([])
        with tempfile.TemporaryDirectory() as tmp:
            res = extract_ilan("kısa", fake, cache_dir=Path(tmp))
        assert res.needs_review is True
        assert res.data is None
        assert len(fake.calls) == 0
