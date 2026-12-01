"""
scraper/identity.py

İlanın kalıcı kimliği (belge anahtarı).

SBB detay URL'indeki `kod` parametresi KALICI BİR KİMLİK DEĞİLDİR: aynı ana
sayfa arka arkaya iki kez çekildiğinde ilan kodlarının hiçbiri eşleşmez
(ölçüldü: ortak kod sayısı = 0). Yani `kod`, her istekte üretilen geçici bir
erişim anahtarıdır; ilanı tanımlamaz.

Bu yüzden idempotency anahtarı, ilanın kendi içeriğinden türetilir:

    belge_anahtari = "sha256:" + sha256(normalize(ilan_metni))

Aynı ilan → aynı PDF metni → aynı anahtar. PDF metni gerçekten değişirse
(ör. kurum düzeltilmiş ilan yayımlarsa) yeni bir kayıt oluşur; bu doğru
davranıştır.

Normalizasyon `extractor.cache.compute_text_hash` ile aynıdır (boşluklar
tek boşluğa indirilir), böylece çıkarım önbelleği ile kimlik aynı metinden
aynı sonucu görür.
"""

from __future__ import annotations

import hashlib

BELGE_ANAHTARI_PREFIX = "sha256:"
# "sha256:" (7) + 64 hex karakter
BELGE_ANAHTARI_MAX_LENGTH = 80


def belge_anahtari(ilan_metni: str) -> str:
    """İlan metninden deterministik, kalıcı belge anahtarı üretir.

    Args:
        ilan_metni: PDF'ten çıkarılmış ham ilan metni.

    Returns:
        ``"sha256:"`` önekli 71 karakterlik anahtar. Metin boşsa da
        deterministik bir değer döner (boş metinler aynı belge sayılır).
    """
    normalized = " ".join(ilan_metni.split())
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return f"{BELGE_ANAHTARI_PREFIX}{digest}"
