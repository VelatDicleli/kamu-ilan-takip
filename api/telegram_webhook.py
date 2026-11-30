"""
api/telegram_webhook.py

Telegram komut botu için webhook uç noktası.

Polling yerine webhook kullanılır: Telegram mesaj geldiğinde bu uca POST atar,
böylece ayrı ve 7/24 açık bir bot süreci gerekmez (ücretsiz planda uygun).

Güvenlik: Telegram `X-Telegram-Bot-Api-Secret-Token` başlığını gönderir;
değer `TELEGRAM_WEBHOOK_SECRET` ortam değişkeniyle eşleşmelidir.
"""

from __future__ import annotations

import logging
import os

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from db.session import SessionLocal
from notifier.telegram_bot import handle_update

logger = logging.getLogger(__name__)

router = APIRouter(tags=["telegram"])

# Telegram aynı güncellemeyi yeniden deneyebilir; tekrar yanıtı önlemek için
# görülen update_id'ler kısa süre bellekte tutulur (bellek içi, süreç başına).
_SEEN_UPDATE_IDS: set[int] = set()
_SEEN_LIMIT = 500


def _claim_update(update_id: object) -> bool:
    """Güncelleme daha önce işlendiyse False döndürür."""
    if not isinstance(update_id, int):
        return True
    if update_id in _SEEN_UPDATE_IDS:
        return False
    _SEEN_UPDATE_IDS.add(update_id)
    if len(_SEEN_UPDATE_IDS) > _SEEN_LIMIT:
        _SEEN_UPDATE_IDS.clear()
    return True


@router.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> JSONResponse:
    """
    Telegram güncellemesini alır ve yanıtı gönderir.

    Her zaman 200 döner (Telegram'ın aynı güncellemeyi yeniden denemesini önlemek
    için), yalnızca secret yanlışsa 403.
    """
    expected = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if expected and x_telegram_bot_api_secret_token != expected:
        raise HTTPException(status_code=403, detail="Geçersiz webhook secret.")

    update = await request.json()
    if not _claim_update(update.get("update_id")):
        return JSONResponse({"ok": True, "skipped": "duplicate"})
    db: Session = SessionLocal()
    try:
        ok = handle_update(update, db)
        if not ok:
            logger.debug("İşlenmeyen Telegram güncellemesi: %s", update.get("update_id"))
    except Exception:  # noqa: BLE001 — Telegram'a her durumda 200 dönmeliyiz
        logger.exception("Telegram webhook hatası")
    finally:
        db.close()
    return JSONResponse({"ok": True})


@router.get("/telegram/health")
def telegram_health() -> dict[str, object]:
    """
    Tanılama: Telegram yapılandırmasının sunucuda tanımlı olup olmadığını gösterir.

    Değerleri ASLA döndürmez; yalnızca var/yok bilgisi verir.
    Bot cevap vermiyorsa ilk bakılacak yer burasıdır.
    """
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()

    def mask(value: str) -> str | None:
        if not value:
            return None
        return f"{value[:6]}…{value[-4:]}" if len(value) > 12 else "***"

    return {
        "bot_token_defined": bool(bot_token),
        "bot_token_hint": mask(bot_token),
        "chat_id_defined": bool(os.getenv("TELEGRAM_CHAT_ID", "").strip()),
        "webhook_secret_defined": bool(
            os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
        ),
        "allowed_chat_ids": os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").strip() or None,
        "web_base_url": os.getenv("WEB_BASE_URL", "").strip() or None,
    }


@router.get("/telegram/setup")
def telegram_setup(request: Request) -> dict[str, str]:
    """
    Webhook'u bu servise bağlamak için kullanılan tek seferlik yardımcı.

    `TELEGRAM_SETUP_TOKEN` ortam değişkeniyle korunur (query: ?token=...).
    Manüel curl ile de yapılabilir; bu uç yalnızca kolaylık sağlar.
    """
    import httpx

    setup_token = os.getenv("TELEGRAM_SETUP_TOKEN", "").strip()
    if not setup_token or request.query_params.get("token") != setup_token:
        raise HTTPException(status_code=403, detail="Yetkisiz.")

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if not bot_token:
        raise HTTPException(status_code=400, detail="TELEGRAM_BOT_TOKEN yok.")

    base = str(request.base_url).rstrip("/")
    url = f"{base}/telegram/webhook"
    payload: dict[str, object] = {"url": url, "allowed_updates": ["message"]}
    if secret:
        payload["secret_token"] = secret

    resp = httpx.post(
        f"https://api.telegram.org/bot{bot_token}/setWebhook",
        json=payload,
        timeout=10.0,
    )
    return {"webhook": url, "response": resp.text[:500]}