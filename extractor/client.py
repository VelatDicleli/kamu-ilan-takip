"""
extractor/client.py

OpenRouter Chat Completions API istemcisi (resmi openai Python paketi ile).
- API anahtarı (OPENROUTER_API_KEY) ve model adı (OPENROUTER_MODEL) ortam
  değişkeninden okunur, koda sabit yazılmaz ve günlüklere yazılmaz.
- Ağa çıkan her istekte zaman aşımı, 429 üstel bekleme ve en fazla 2 deneme uygulanır.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable

from dotenv import load_dotenv
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    InternalServerError,
    OpenAI,
    RateLimitError,
)

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
REQUEST_TIMEOUT = 60.0
MAX_ATTEMPTS = 2  # İlk deneme + en fazla 1 yeniden deneme (kota koruması)
BACKOFF_BASE = 2.0


class OpenRouterConfigError(RuntimeError):
    """Eksik veya geçersiz OpenRouter yapılandırması."""


class OpenRouterClient:
    """
    OpenAI SDK tabanlı OpenRouter istemcisi.

    Args:
        api_key: OpenRouter API anahtarı (verilmezse OPENROUTER_API_KEY env'den okunur).
        model: Kullanılacak model adı (verilmezse OPENROUTER_MODEL env'den okunur).
        base_url: OpenRouter taban URL'i (verilmezse OPENROUTER_BASE_URL env'den okunur).
        max_attempts: Bir istek için toplam deneme üst sınırı (varsayılan 2).
        timeout: HTTP istek zaman aşımı (saniye).
        on_attempt: Her API çağrısı denemesinde çağrılan opsiyonel sayaç callback'i.
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        max_attempts: int = MAX_ATTEMPTS,
        timeout: float = REQUEST_TIMEOUT,
        on_attempt: Callable[[], None] | None = None,
    ) -> None:
        load_dotenv()
        self.api_key = (
            api_key if api_key is not None else os.getenv("OPENROUTER_API_KEY", "")
        ).strip()
        self.model = (
            model if model is not None else os.getenv("OPENROUTER_MODEL", "")
        ).strip()
        self.base_url = (
            base_url
            if base_url is not None
            else os.getenv("OPENROUTER_BASE_URL", DEFAULT_BASE_URL)
        ).rstrip("/")

        if max_attempts < 1 or max_attempts > MAX_ATTEMPTS:
            raise ValueError(
                f"max_attempts 1 ile {MAX_ATTEMPTS} arasında olmalıdır."
            )
        self.max_attempts = max_attempts
        self.timeout = timeout
        self.on_attempt = on_attempt

        if not self.api_key:
            raise OpenRouterConfigError(
                "OPENROUTER_API_KEY ortam değişkeni tanımlı değil."
            )
        if not self.model:
            raise OpenRouterConfigError(
                "OPENROUTER_MODEL ortam değişkeni tanımlı değil."
            )

        self._client = OpenAI(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=self.timeout,
            max_retries=0,  # Retry ve kota takibini kendimiz yönetiyoruz
            default_headers={
                "HTTP-Referer": "https://github.com/kamuilan-ozet",
                "X-Title": "Kamu Ilan Ozet",
            },
        )

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """
        OpenRouter chat/completions ucuna istek atar ve modelin metin yanıtını döndürür.

        Raises:
            APIStatusError / APITimeoutError / APIConnectionError: Tüm denemeler başarısız olursa.
            ValueError: API yanıt formatı beklenenden farklıysa.
        """
        last_exc: Exception | None = None

        for attempt in range(1, self.max_attempts + 1):
            if self.on_attempt is not None:
                self.on_attempt()
            try:
                response = self._client.chat.completions.create(
                    model=self.model,
                    temperature=0.0,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                )
                content = response.choices[0].message.content
                if not isinstance(content, str):
                    raise TypeError("Model yanıtındaki content string değil.")
                return content
            except (
                RateLimitError,
                APITimeoutError,
                APIConnectionError,
                InternalServerError,
            ) as exc:
                last_exc = exc
                if attempt < self.max_attempts:
                    wait = BACKOFF_BASE**attempt
                    logger.warning(
                        "OpenRouter geçici hata (deneme %d/%d): %s — %.1fs bekleniyor.",
                        attempt,
                        self.max_attempts,
                        type(exc).__name__,
                        wait,
                    )
                    time.sleep(wait)
                else:
                    logger.error(
                        "OpenRouter tüm denemeler başarısız (%d/%d): %s",
                        attempt,
                        self.max_attempts,
                        type(exc).__name__,
                    )
            except APIStatusError as exc:
                # 429 veya 5xx dışındaki 4xx kalıcı hatalarda yeniden deneme yapma
                if exc.status_code == 429 or exc.status_code >= 500:
                    last_exc = exc
                    if attempt < self.max_attempts:
                        wait = BACKOFF_BASE**attempt
                        logger.warning(
                            "OpenRouter geçici durum %d (deneme %d/%d) — %.1fs bekleniyor.",
                            exc.status_code,
                            attempt,
                            self.max_attempts,
                            wait,
                        )
                        time.sleep(wait)
                    else:
                        logger.error("OpenRouter tüm denemeler başarısız: %d", exc.status_code)
                else:
                    raise
            except (IndexError, AttributeError, TypeError) as exc:
                raise ValueError(
                    f"Beklenmeyen OpenRouter yanıt formatı: {exc}"
                ) from exc

        assert last_exc is not None
        raise last_exc
