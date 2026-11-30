"""
notifier/telegram.py

Telegram Bot API üzerinden bildirim gönderir.
- Token ve hedef sohbet yalnızca ortam değişkenlerinden okunur.
- Tüm ağ çağrılarında zaman aşımı ve üstel geri çekilme ile yeniden deneme vardır.
- 429 (rate limit) yanıtında Telegram'ın verdiği `retry_after` süresi beklenir.
- Mesajlar Telegram'ın 4096 karakter sınırına göre kısaltılır.

Ortam değişkenleri:
    TELEGRAM_BOT_TOKEN  — bot token'ı (zorunlu)
    TELEGRAM_CHAT_ID    — bildirimlerin gönderileceği sohbet (sayı veya @kanal)
    TELEGRAM_API_BASE   — varsayılan https://api.telegram.org
"""

from __future__ import annotations

import html
import logging
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

DEFAULT_API_BASE = "https://api.telegram.org"
MAX_MESSAGE_LENGTH = 4096
_SAFE_MESSAGE_LENGTH = MAX_MESSAGE_LENGTH - 8  # kısaltma eki için pay


@dataclass(frozen=True)
class TelegramConfig:
    """Telegram bot yapılandırması."""

    bot_token: str | None
    chat_id: str | None
    api_base: str = DEFAULT_API_BASE
    timeout_seconds: float = 10.0
    poll_timeout_seconds: int = 30
    max_retries: int = 3

    @classmethod
    def from_env(cls) -> TelegramConfig:
        """Ortam değişkenlerinden yapılandırma okur."""
        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or None
        chat = os.getenv("TELEGRAM_CHAT_ID", "").strip() or None
        base = os.getenv("TELEGRAM_API_BASE", "").strip() or DEFAULT_API_BASE
        return cls(
            bot_token=token,
            chat_id=chat,
            api_base=base.rstrip("/"),
            timeout_seconds=float(os.getenv("TELEGRAM_TIMEOUT", "10").strip() or "10"),
            poll_timeout_seconds=int(
                os.getenv("TELEGRAM_POLL_TIMEOUT", "30").strip() or "30"
            ),
            max_retries=max(
                1, int(os.getenv("TELEGRAM_MAX_RETRIES", "3").strip() or "3")
            ),
        )

    def is_configured(self) -> bool:
        """Token ve hedef sohbet tanımlı mı?"""
        return bool(self.bot_token and self.chat_id)


def _truncate(text: str) -> str:
    """Telegram mesaj sınırına göre metni kısaltır."""
    if len(text) <= MAX_MESSAGE_LENGTH:
        return text
    return text[: _SAFE_MESSAGE_LENGTH - 1].rstrip() + "…"


def _url(config: TelegramConfig, method: str) -> str:
    return f"{config.api_base}/bot{config.bot_token}/{method}"


def _retry_after(response: httpx.Response, attempt: int) -> float:
    """429 yanıtındaki retry_after değerini, yoksa üstel bekleme süresini döndürür."""
    try:
        data = response.json()
        value = data.get("parameters", {}).get("retry_after")
        if isinstance(value, int | float) and value > 0:
            return float(value)
    except (ValueError, AttributeError):
        pass
    return min(2.0**attempt, 8.0)


def send_telegram(
    text: str,
    *,
    config: TelegramConfig | None = None,
    chat_id: str | int | None = None,
    parse_mode: str | None = "HTML",
    disable_preview: bool = True,
) -> bool:
    """
    Telegram'a mesaj gönderir.

    Yapılandırma eksikse hata fırlatmaz, False döndürür.
    Geçici hatalarda (429, 5xx, ağ hatası) üstel geri çekilme ile yeniden dener.
    """
    cfg = config or TelegramConfig.from_env()
    target = str(chat_id) if chat_id is not None else cfg.chat_id
    if not cfg.bot_token or not target:
        logger.info("Telegram yapılandırması eksik; bildirim atlandı.")
        return False

    payload: dict[str, object] = {
        "chat_id": target,
        "text": _truncate(text),
        "disable_web_page_preview": disable_preview,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode

    last_exc: Exception | None = None
    for attempt in range(1, cfg.max_retries + 1):
        try:
            resp = httpx.post(
                _url(cfg, "sendMessage"),
                json=payload,
                timeout=cfg.timeout_seconds,
            )
            if resp.status_code == 429:
                wait = _retry_after(resp, attempt)
                logger.warning(
                    "Telegram rate limit (deneme %d/%d); %.0f sn bekleniyor.",
                    attempt,
                    cfg.max_retries,
                    wait,
                )
                if attempt < cfg.max_retries:
                    time.sleep(wait)
                continue
            if resp.status_code >= 500:
                raise httpx.HTTPStatusError(
                    f"Telegram sunucu hatası: {resp.status_code}",
                    request=resp.request,
                    response=resp,
                )
            if resp.status_code == 200 and bool(resp.json().get("ok")):
                logger.info("Telegram bildirimi gönderildi.")
                return True
            logger.error(
                "Telegram gönderimi reddedildi (%s): %s",
                resp.status_code,
                resp.text[:200],
            )
            return False
        except (
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.HTTPStatusError,
        ) as exc:
            last_exc = exc
            logger.warning(
                "Telegram gönderimi başarısız (deneme %d/%d): %s",
                attempt,
                cfg.max_retries,
                exc,
            )
            if attempt < cfg.max_retries:
                time.sleep(min(2.0 ** (attempt - 1), 8.0))

    logger.error("Telegram gönderimi tüm denemelerde başarısız: %s", last_exc)
    return False


def notify_new_ilan(
    *,
    kurum: str,
    unvan: str | None,
    baslik: str,
    detay_url: str,
    local_url: str | None = None,
    config: TelegramConfig | None = None,
) -> bool:
    """Yeni ilan için Telegram bildirimi gönderir (HTML biçimli)."""
    label = unvan or baslik
    lines = [
        "🆕 <b>Yeni Kamu İlanı</b>",
        "",
        f"<b>Kurum:</b> {html.escape(kurum)}",
        f"<b>Kadro:</b> {html.escape(label)}",
        f"<b>Başlık:</b> {html.escape(baslik)}",
        f'<a href="{html.escape(detay_url, quote=True)}">Resmî ilan</a>',
    ]
    if local_url:
        lines.append(f'<a href="{html.escape(local_url, quote=True)}">Özet sayfası</a>')
    return send_telegram("\n".join(lines), config=config)


def notify_needs_review(
    *,
    kod: str,
    detay_url: str,
    reason: str,
    card_kurum: str | None = None,
    config: TelegramConfig | None = None,
) -> bool:
    """Doğrulamadan geçemeyen ilan için uyarı gönderir."""
    lines = [
        "⚠️ <b>İnceleme Bekliyor</b>",
        "",
        f"<b>İlan Kodu:</b> {html.escape(kod)}",
        f"<b>Kurum:</b> {html.escape(card_kurum or 'Bilinmeyen Kurum')}",
        f"<b>Neden:</b> {html.escape(reason)}",
        f'<a href="{html.escape(detay_url, quote=True)}">Resmî ilan</a>',
    ]
    return send_telegram("\n".join(lines), config=config)


def notify_new_ilanlar(
    ilanlar: Sequence[object],
    *,
    web_base_url: str | None = None,
    config: TelegramConfig | None = None,
) -> bool:
    """
    Bir turda bulunan yeni ilanları tek mesajda bildirir.

    Sohbetin boğulmaması için en fazla 10 ilan gösterilir; fazlası "… ve N tane daha"
    satırıyla özetlenir. Mesaj boyutu `send_telegram` içinde kısaltılır.
    """
    from db.models import Ilan

    ilan_list = [i for i in ilanlar if isinstance(i, Ilan)]
    if not ilan_list:
        return False

    baslik_metni = (
        f"🆕 <b>{len(ilan_list)} yeni kamu ilanı</b>"
        if len(ilan_list) > 1
        else "🆕 <b>Yeni kamu ilanı</b>"
    )
    lines = [baslik_metni, ""]
    for ilan in ilan_list[:10]:
        kadro = ", ".join(dict.fromkeys(k.unvan for k in ilan.kadrolar))
        satir = f"• <b>{html.escape(ilan.kurum)}</b> — {html.escape(ilan.baslik)}"
        if kadro:
            satir += f"\n  {html.escape(kadro)}"
        if web_base_url:
            satir += f'\n  <a href="{html.escape(web_base_url.rstrip("/") + f"/ilan/{ilan.id}", quote=True)}">Özet</a>'
        satir += f' · <a href="{html.escape(ilan.detay_url, quote=True)}">Resmî</a>'
        lines.append(satir)
    kalan = len(ilan_list) - 10
    if kalan > 0:
        lines.append(f"\n… ve {kalan} tane daha.")
    return send_telegram("\n\n".join(lines), config=config)


def get_me(config: TelegramConfig | None = None) -> dict[str, object] | None:
    """Botun kimlik bilgilerini döndürür (token doğrulama için)."""
    cfg = config or TelegramConfig.from_env()
    if not cfg.bot_token:
        return None
    try:
        resp = httpx.get(_url(cfg, "getMe"), timeout=cfg.timeout_seconds)
        if resp.status_code == 200 and resp.json().get("ok"):
            result = resp.json().get("result")
            return result if isinstance(result, dict) else None
        logger.error("getMe başarısız: %s", resp.text[:200])
    except (httpx.TimeoutException, httpx.NetworkError) as exc:
        logger.error("getMe ağ hatası: %s", exc)
    return None


def get_updates(
    config: TelegramConfig | None = None,
    *,
    offset: int | None = None,
    timeout: int | None = None,
) -> list[dict[str, object]]:
    """
    Uzun yoklamayla (long polling) yeni güncellemeleri getirir.

    Hata durumunda boş liste döndürür; bot döngüsü devam edebilir.
    """
    cfg = config or TelegramConfig.from_env()
    if not cfg.bot_token:
        return []
    poll_timeout = cfg.poll_timeout_seconds if timeout is None else timeout
    params: dict[str, object] = {"timeout": poll_timeout}
    if offset is not None:
        params["offset"] = offset

    try:
        resp = httpx.get(
            _url(cfg, "getUpdates"),
            params=params,
            # Uzun yoklama süresinden daha uzun HTTP zaman aşımı
            timeout=cfg.timeout_seconds + poll_timeout,
        )
        if resp.status_code == 200 and resp.json().get("ok"):
            result = resp.json().get("result")
            if isinstance(result, list):
                return [item for item in result if isinstance(item, dict)]
            return []
        logger.error("getUpdates başarısız: %s", resp.text[:200])
    except (httpx.TimeoutException, httpx.NetworkError) as exc:
        logger.warning("getUpdates ağ hatası: %s", exc)
    return []
