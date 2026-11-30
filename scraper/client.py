"""
scraper/client.py

Merkezi HTTP istemcisi.
- Timeout zorunlu (connect + read ayrı ayrı)
- Üstel geri çekilme (exponential backoff) ile yeniden deneme
- Nazik User-Agent
- İstekler arası bekleme (rate limiting)
"""

from __future__ import annotations

import logging
import time
from collections.abc import Generator
from contextlib import contextmanager

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://kamuilan.sbb.gov.tr"
USER_AGENT = (
    "KamuIlanOzetBot/1.0 "
    "(https://github.com/kamuilan-ozet; "
    "public data aggregator; "
    "respectful scraper)"
)
DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/pdf,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
}

# Saniye cinsinden varsayılanlar
CONNECT_TIMEOUT: float = 10.0
READ_TIMEOUT: float = 30.0
INTER_REQUEST_DELAY: float = 2.0  # istekler arası minimum bekleme

# Yeniden deneme ayarları
MAX_RETRIES: int = 3
BACKOFF_BASE: float = 2.0  # 2^attempt saniye bekle


def _backoff_delay(attempt: int) -> None:
    """Üstel geri çekilme: 2^attempt saniye bekle."""
    wait = BACKOFF_BASE**attempt
    logger.debug("Backoff: %s saniye bekleniyor (deneme %s).", wait, attempt)
    time.sleep(wait)


def fetch_with_retry(
    client: httpx.Client,
    url: str,
    *,
    max_retries: int = MAX_RETRIES,
    extra_headers: dict[str, str] | None = None,
) -> httpx.Response:
    """
    Verilen URL'i çeker. Geçici hatalarda (5xx, timeout, ağ hatası)
    üstel geri çekilme ile yeniden dener.

    Args:
        client: Mevcut httpx.Client.
        url: Çekilecek URL.
        max_retries: Maksimum yeniden deneme sayısı.
        extra_headers: İsteğe özgü ek başlıklar.

    Returns:
        httpx.Response nesnesi.

    Raises:
        httpx.HTTPStatusError: Kalıcı HTTP hatası (4xx).
        httpx.HTTPError: Tüm denemeler başarısız olduğunda.
    """
    headers = dict(DEFAULT_HEADERS)
    if extra_headers:
        headers.update(extra_headers)

    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = client.get(url, headers=headers)
            # 4xx → kalıcı hata, yeniden deneme yok
            if 400 <= resp.status_code < 500:
                resp.raise_for_status()
            # 5xx → geçici hata, yeniden dene
            if resp.status_code >= 500:
                raise httpx.HTTPStatusError(
                    f"Sunucu hatası: {resp.status_code}",
                    request=resp.request,
                    response=resp,
                )
            logger.debug("Başarılı: %s (%s)", url, resp.status_code)
            return resp
        except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError) as exc:
            last_exc = exc
            if attempt < max_retries:
                logger.warning(
                    "Hata (deneme %s/%s): %s — %s",
                    attempt + 1,
                    max_retries,
                    type(exc).__name__,
                    exc,
                )
                _backoff_delay(attempt + 1)
            else:
                logger.error("Tüm denemeler başarısız: %s", url)

    raise last_exc  # type: ignore[misc]


@contextmanager
def build_client(
    inter_request_delay: float = INTER_REQUEST_DELAY,
) -> Generator[httpx.Client, None, None]:
    """
    Proje genelinde kullanılacak httpx.Client'ı oluşturur ve yönetir.

    Usage:
        with build_client() as client:
            resp = fetch_with_retry(client, url)
    """
    timeout = httpx.Timeout(connect=CONNECT_TIMEOUT, read=READ_TIMEOUT, write=10.0, pool=5.0)
    transport = httpx.HTTPTransport(retries=0)  # yeniden denemeyi kendimiz yönetiyoruz

    with httpx.Client(
        base_url=BASE_URL,
        timeout=timeout,
        transport=transport,
        follow_redirects=True,
        headers=DEFAULT_HEADERS,
    ) as client:
        # İstekler arası gecikme için olay kancası
        _last_request_time: list[float] = [0.0]

        original_send = client.send

        def _rate_limited_send(request: httpx.Request, **kwargs):  # type: ignore[no-untyped-def]
            elapsed = time.monotonic() - _last_request_time[0]
            if elapsed < inter_request_delay:
                time.sleep(inter_request_delay - elapsed)
            result = original_send(request, **kwargs)
            _last_request_time[0] = time.monotonic()
            return result

        client.send = _rate_limited_send  # type: ignore[method-assign]
        yield client
