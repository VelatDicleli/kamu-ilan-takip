"""
extractor/pipeline.py

İlan metninden yapılandırılmış çoklu kadro veri çıkarım akışı:
1. Metin yeterlilik kontrolü
2. Önbellek kontrolü (önce DB, yoksa dosya) — aynı metin için API çağrısı yapmaz
3. UTC günlük bütçe kontrolü (%90 dolduysa budget_exhausted=True döner, ilan 'bekliyor' kalır)
4. Kural tabanlı ön-ayrıştırma (kurum, başlık, tarihler)
5. OpenRouter LLM çağrısı + JSON ayrıştırma + Pydantic şema doğrulama
6. Geçersizse 1 kez yeniden deneme; yine geçersizse 'needs_review=True'
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol

import httpx
from openai import OpenAIError
from pydantic import ValidationError
from sqlalchemy.orm import Session

from extractor.budget import DailyBudgetTracker
from extractor.cache import (
    DEFAULT_CACHE_DIR,
    load_cached_extraction,
    load_cached_extraction_db,
    save_cached_extraction,
    save_cached_extraction_db,
)
from extractor.prompt import SYSTEM_PROMPT, build_user_prompt, parse_json_response
from extractor.rules import RuleBasedFields, parse_rule_based_fields
from extractor.schemas import ExtractionResult, IlanExtraction

logger = logging.getLogger(__name__)

MIN_TEXT_LENGTH = 30
MAX_VALIDATION_RETRIES = 1


class LLMCompleter(Protocol):
    """Testlerde mock'lanabilir LLM tamamlayıcı arayüzü."""

    model: str

    def complete(self, system_prompt: str, user_prompt: str) -> str: ...


def _merge_rule_fields(
    parsed_dict: dict[str, object],
    rules: RuleBasedFields,
) -> dict[str, object]:
    """Eksik/boş kalan kurum, başlık ve tarih alanlarını kural tabanlı değerlerle tamamlar."""
    merged = dict(parsed_dict)
    if not merged.get("kurum") and rules.kurum:
        merged["kurum"] = rules.kurum
    if not merged.get("baslik") and rules.baslik:
        merged["baslik"] = rules.baslik
    if not merged.get("basvuru_baslangic") and rules.basvuru_baslangic:
        merged["basvuru_baslangic"] = rules.basvuru_baslangic.isoformat()
    if not merged.get("basvuru_bitis") and rules.basvuru_bitis:
        merged["basvuru_bitis"] = rules.basvuru_bitis.isoformat()
    return merged


def extract_ilan(
    ilan_text: str,
    client: LLMCompleter,
    *,
    kurum_hint: str = "",
    baslik_hint: str = "",
    card_tarih: str = "",
    use_cache: bool = True,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    db: Session | None = None,
    budget_tracker: DailyBudgetTracker | None = None,
) -> ExtractionResult:
    """
    İlan metnini yapılandırılmış ve doğrulanmış ExtractionResult'a dönüştürür.

    Model çıktısı Pydantic şemasından geçmeden asla yayınlanmaz.
    """
    cleaned = ilan_text.strip()
    if len(cleaned) < MIN_TEXT_LENGTH:
        return ExtractionResult(
            data=None,
            needs_review=True,
            error=f"İlan metni çıkarım için çok kısa ({len(cleaned)} karakter).",
            model=getattr(client, "model", None),
            attempts=0,
        )

    # 1. Önbellek kontrolü (önce DB, yoksa dosya)
    if use_cache:
        cached = (
            load_cached_extraction_db(db, cleaned)
            if db is not None
            else load_cached_extraction(cleaned, cache_dir=cache_dir)
        )
        if cached is not None:
            logger.info("Çıkarım önbellekten alındı.")
            return ExtractionResult(
                data=cached,
                needs_review=False,
                from_cache=True,
                model=getattr(client, "model", None),
                attempts=0,
            )

    # 2. Günlük bütçe kontrolü (%90 sınırı)
    if (
        db is not None
        and budget_tracker is not None
        and not budget_tracker.can_make_request(db)
    ):
        used, soft_limit = budget_tracker.get_usage(db)
        logger.warning(
            "Günlük OpenRouter bütçesi doldu (%d/%d). İlan bekliyor bırakıldı.",
            used,
            soft_limit,
        )
        return ExtractionResult(
            data=None,
            needs_review=False,
            budget_exhausted=True,
            error=f"Günlük API bütçesi sınırına ulaşıldı ({used}/{soft_limit}).",
            model=getattr(client, "model", None),
            attempts=0,
        )

    # 3. Kural tabanlı ön-ayrıştırma
    rule_fields = parse_rule_based_fields(
        cleaned,
        card_kurum=kurum_hint,
        card_baslik=baslik_hint,
        card_tarih=card_tarih,
    )

    last_error: str | None = None
    total_attempts = 1 + MAX_VALIDATION_RETRIES
    attempt = 0

    for attempt in range(1, total_attempts + 1):
        if (
            db is not None
            and budget_tracker is not None
            and not budget_tracker.can_make_request(db)
        ):
            return ExtractionResult(
                data=None,
                needs_review=False,
                budget_exhausted=True,
                error="Yeniden deneme öncesi günlük API bütçesi doldu.",
                model=getattr(client, "model", None),
                attempts=attempt - 1,
            )

        user_prompt = build_user_prompt(
            cleaned,
            kurum_hint=kurum_hint,
            baslik_hint=baslik_hint,
            rule_fields=rule_fields,
            validation_error=last_error,
        )
        try:
            raw_response = client.complete(SYSTEM_PROMPT, user_prompt)
            if db is not None and budget_tracker is not None:
                budget_tracker.record_request(db, count=1)

            parsed_dict = parse_json_response(raw_response)
            merged_dict = _merge_rule_fields(parsed_dict, rule_fields)
            validated = IlanExtraction.model_validate(merged_dict)

            if use_cache:
                model_name = getattr(client, "model", "unknown")
                if db is not None:
                    save_cached_extraction_db(db, cleaned, validated, model=model_name)
                else:
                    save_cached_extraction(
                        cleaned, validated, model=model_name, cache_dir=cache_dir
                    )

            return ExtractionResult(
                data=validated,
                needs_review=False,
                from_cache=False,
                model=getattr(client, "model", None),
                attempts=attempt,
            )
        except (ValueError, ValidationError) as exc:
            last_error = str(exc)
            logger.warning(
                "Şema/JSON doğrulama başarısız (deneme %d/%d): %s",
                attempt,
                total_attempts,
                last_error,
            )
        except (httpx.HTTPError, OpenAIError, RuntimeError, OSError) as exc:
            if db is not None and budget_tracker is not None:
                budget_tracker.record_request(db, count=1)
            last_error = f"API hatası: {exc}"
            logger.error("Çıkarım sırasında API hatası: %s", exc)
            break

    return ExtractionResult(
        data=None,
        needs_review=True,
        error=last_error or "Bilinmeyen çıkarım hatası.",
        from_cache=False,
        model=getattr(client, "model", None),
        attempts=attempt,
    )
