"""
tests/test_meslek.py

Meslek alanı sınıflandırıcısı testleri.
Tamamen ağsızdır; yalnızca ünvan/bölüm metinleri üzerinde çalışır.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import get_args

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from extractor.meslek import (
    MESLEK_LABELS,
    MeslekAlani,
    normalize_tr,
    siniflandir_meslek,
)


class TestNormalizeTr:
    def test_turkce_karakterler_sadelestirilir(self) -> None:
        assert normalize_tr("İNŞAAT Mühendisliği") == "insaat muhendisligi"

    def test_noktalama_bosluga_doner(self) -> None:
        assert (
            normalize_tr("Elektrik-Elektronik / Yazılım")
            == "elektrik elektronik yazilim"
        )

    def test_bos_metin(self) -> None:
        assert normalize_tr("   ") == ""


class TestMeslekSozlugu:
    def test_on_iki_alan_ve_etiket_tam(self) -> None:
        assert len(MESLEK_LABELS) == 12
        assert set(MESLEK_LABELS) == set(get_args(MeslekAlani))


class TestSiniflandirMeslek:
    @pytest.mark.parametrize(
        ("unvan", "bolumler", "beklenen"),
        [
            (
                "Yazılım Mühendisi",
                ["Bilgisayar Mühendisliği"],
                ["yazilim_bilisim"],
            ),
            ("Mühendis", ["İnşaat Mühendisliği"], ["insaat"]),
            ("Memur", ["İşletme", "İktisat"], ["isletme_iktisat"]),
            ("Hemşire", ["Hemşirelik"], ["saglik"]),
            ("Avukat", ["Hukuk"], ["hukuk"]),
            (
                "Elektrik-Elektronik Mühendisi",
                ["Elektrik-Elektronik Mühendisliği"],
                ["elektrik_elektronik"],
            ),
            ("Makine Mühendisi", ["Mekatronik Mühendisliği"], ["makine"]),
            ("Mimar", ["Mimarlık"], ["mimarlik_sehircilik"]),
            (
                "Harita Mühendisi",
                ["Jeodezi ve Fotogrametri"],
                ["harita_geomatik"],
            ),
            ("Gıda Mühendisi", ["Gıda Mühendisliği"], ["gida_tarim"]),
            ("Ziraat Mühendisi", ["Ziraat Mühendisliği"], ["gida_tarim"]),
            ("Biyolog", ["Biyoloji"], ["fen_temel_bilimler"]),
            ("İstatistikçi", ["İstatistik"], ["fen_temel_bilimler"]),
            ("Psikolog", ["Psikoloji"], ["saglik"]),
            ("Veteriner Hekim", ["Veteriner Hekimliği"], ["saglik"]),
            (
                "Bilgisayar Öğretmeni",
                ["Bilgisayar Mühendisliği"],
                ["yazilim_bilisim", "egitim"],
            ),
            (
                "Matematik Öğretmeni",
                ["Matematik Öğretmenliği"],
                ["egitim", "fen_temel_bilimler"],
            ),
            (
                "Kamu Yönetimi Uzmanı",
                ["Kamu Yönetimi"],
                ["isletme_iktisat"],
            ),
        ],
    )
    def test_alanlar_dogru_eslesir(
        self,
        unvan: str,
        bolumler: list[str],
        beklenen: list[str],
    ) -> None:
        assert siniflandir_meslek(unvan, bolumler) == beklenen

    def test_tek_kadro_birden_fazla_alan_alabilir(self) -> None:
        alanlar = siniflandir_meslek(
            "Mühendis",
            ["İnşaat Mühendisliği", "Bilgisayar Mühendisliği"],
        )
        assert alanlar == ["yazilim_bilisim", "insaat"]

    @pytest.mark.parametrize(
        ("unvan", "bolumler"),
        [
            ("Mühendis", []),
            ("Mühendis", ["Mühendislik"]),
            ("Memur", ["Lise ve Dengi Okul"]),
            ("Endüstri Mühendisi", ["Endüstri Mühendisliği"]),
            ("Uzman", ["İlgili bölümler"]),
            (None, None),
            ("", []),
        ],
    )
    def test_kanit_yoksa_tahmin_etmez(
        self,
        unvan: str | None,
        bolumler: list[str] | None,
    ) -> None:
        assert siniflandir_meslek(unvan, bolumler) == []

    def test_unvan_tek_basina_eslesir(self) -> None:
        assert siniflandir_meslek("Hemşire") == ["saglik"]
        assert siniflandir_meslek("Avukat") == ["hukuk"]
        assert siniflandir_meslek("Öğretmen") == ["egitim"]

    def test_bolum_tek_basina_eslesir(self) -> None:
        assert siniflandir_meslek(None, ["İnşaat Mühendisliği"]) == ["insaat"]
        assert siniflandir_meslek(None, ["Yönetim Bilişim Sistemleri"]) == [
            "yazilim_bilisim"
        ]
