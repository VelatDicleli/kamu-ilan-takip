"""
tests/test_identity.py

Kalıcı ilan kimliği (scraper/identity.py) testleri.

Neden: SBB detay URL'indeki `kod` her istekte değişiyor; idempotency bu koda
dayanamaz. Bu testler kimliğin metinden deterministik türediğini doğrular.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from extractor.cache import compute_text_hash
from scraper.identity import BELGE_ANAHTARI_MAX_LENGTH, belge_anahtari


class TestBelgeAnahtari:
    def test_ayni_metin_ayni_anahtar(self) -> None:
        metin = "GELİR İDARESİ BAŞKANLIĞI\n40 DEVLET GELİR UZMAN YARDIMCISI ALACAK"
        assert belge_anahtari(metin) == belge_anahtari(metin)

    def test_bosluk_farklari_anahtari_degistirmez(self) -> None:
        """PDF metni boşluk/satır sonu farkıyla gelebilir; kimlik etkilenmemeli."""
        a = "Kurum   adı\n\nilan   metni"
        b = "Kurum adı ilan metni"
        assert belge_anahtari(a) == belge_anahtari(b)

    def test_farkli_metin_farkli_anahtar(self) -> None:
        assert belge_anahtari("Birinci ilan") != belge_anahtari("İkinci ilan")

    def test_onek_ve_uzunluk(self) -> None:
        anahtar = belge_anahtari("herhangi bir ilan metni")
        assert anahtar.startswith("sha256:")
        assert len(anahtar) <= BELGE_ANAHTARI_MAX_LENGTH
        # "sha256:" + 64 hex
        assert len(anahtar) == len("sha256:") + 64

    def test_cikarim_onbellegi_ile_tutarli(self) -> None:
        """Kimlik ile çıkarım önbelleği aynı metinden aynı sonucu üretmeli."""
        metin = "Kamu ilanı  metni\n ikinci satır"
        assert belge_anahtari(metin) == f"sha256:{compute_text_hash(metin)}"
