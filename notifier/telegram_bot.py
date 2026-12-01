"""
notifier/telegram_bot.py

Telegram bot döngüsü: uzun yoklama (long polling) ile gelen komutları işler.

Komutlar:
    /start, /help        — kullanım bilgisi
    /son [1-10]          — en son eklenen ilanlar
    /meslek <alan> [1-10] — meslek alanına göre son ilanlar
    /durum               — durum ve meslek sayımları

`python -m notifier.telegram_bot` ile çalıştırılır.
Tüm ağ çağrıları `notifier/telegram.py` içindeki zaman aşımı/retry sarmalını kullanır.
"""

from __future__ import annotations

import html
import logging
import os
import time
from collections.abc import Callable
from datetime import date

from sqlalchemy.orm import Session

from db.repository import (
    close_expired_ilanlar,
    get_ilan_status_counts,
    get_meslek_counts,
    list_ilanlar,
)
from db.session import SessionLocal, init_db
from extractor.meslek import MESLEK_LABELS
from notifier.telegram import (
    TelegramConfig,
    get_updates,
    send_telegram,
)

logger = logging.getLogger(__name__)

# Tek yanıtta listelenebilecek azami ilan. Telegram mesaj sınırı 4096
# karakter; her ilan ~2-4 satır tuttuğu için 10 güvenli üst sınır.
# İlan sayısını artırırsan mesaj `notifier.telegram._truncate` ile kesilir.
MAX_LIST_RESULTS = 10


def _allowed_chat_ids() -> set[str]:
    """
    Botun yanıt vereceği sohbetlerin izin listesi.

    - `TELEGRAM_ALLOWED_CHAT_IDS`: virgülle ayrılmış id listesi (opsiyonel)
    - tanımlı değilse bot HERKESE AÇIK çalışır: her sohbet yanıt alır
    - `TELEGRAM_CHAT_ID` burada kullanılmaz; o yalnızca bildirim hedefidir
    """
    raw = os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").strip()
    return {part.strip() for part in raw.split(",") if part.strip()}


def is_chat_allowed(chat_id: object) -> bool:
    """
    Sohbet izin listesinde mi?

    Liste boşsa bot herkese açıktır (varsayılan). Kısıtlamak için
    `TELEGRAM_ALLOWED_CHAT_IDS=111,222` tanımla.
    """
    allowed = _allowed_chat_ids()
    if not allowed:
        return True
    return str(chat_id) in allowed


HELP_TEXT = (
    "<b>Kamu İlan Takip Botu</b>\n\n"
    f"/son [1-{MAX_LIST_RESULTS}] — en son eklenen ilanlar\n"
    f"/meslek &lt;alan&gt; [1-{MAX_LIST_RESULTS}] — mesleğe göre son ilanlar\n"
    "/durum — durum ve meslek sayımları\n"
    "/help — bu mesaj\n\n"
    "Meslek alanları:\n"
    + "\n".join(
        f"• <code>{alan}</code> — {label}" for alan, label in MESLEK_LABELS.items()
    )
)

STATUS_LABELS: dict[str, str] = {
    "bekliyor": "Özet hazırlanıyor",
    "islendi": "Aktif",
    "inceleme_bekliyor": "İnceleme bekliyor",
    "kapandi": "Kapandı",
}


def _parse_command(text: str) -> tuple[str, list[str]]:
    """'/meslek insaat 3' → ('meslek', ['insaat', '3'])."""
    parts = text.strip().split()
    if not parts:
        return "", []
    cmd = parts[0].lstrip("/").split("@")[0].lower()
    return cmd, parts[1:]


def _parse_limit(args: list[str], default: int = 3) -> int:
    """Argümanlardan 1..MAX_LIST_RESULTS arası sayı çıkarır."""
    for arg in args:
        if arg.isdigit():
            return max(1, min(int(arg), MAX_LIST_RESULTS))
    return default


def _format_ilan_list(
    rows: list[object],
    baslik: str,
    web_base_url: str | None = None,
) -> str:
    """İlan satırlarını HTML biçimli metne dönüştürür."""
    from db.models import Ilan

    lines = [f"<b>{html.escape(baslik)}</b>", ""]
    for row in rows:
        assert isinstance(row, Ilan)
        kadro_unvanlari = ", ".join(dict.fromkeys(k.unvan for k in row.kadrolar))
        satir = [f"• <b>{html.escape(row.kurum)}</b> — {html.escape(row.baslik)}"]
        if kadro_unvanlari:
            satir.append(f"  Kadro: {html.escape(kadro_unvanlari)}")
        if row.toplam_kontenjan is not None:
            satir.append(f"  Kontenjan: {row.toplam_kontenjan}")
        if row.basvuru_bitis is not None:
            durum = "kapandı" if row.basvuru_bitis < date.today() else "açık"
            satir.append(
                f"  Son başvuru: {row.basvuru_bitis.strftime('%d.%m.%Y')} ({durum})"
            )
        if web_base_url:
            satir.append(
                f'  <a href="{html.escape(web_base_url.rstrip("/") + f"/ilan/{row.id}", quote=True)}">Özet sayfası</a>'
            )
        satir.append(
            f'  <a href="{html.escape(row.detay_url, quote=True)}">Resmî ilan</a>'
        )
        lines.append("\n".join(satir))
    return "\n\n".join(lines)


def build_reply(
    text: str,
    db: Session,
    *,
    web_base_url: str | None = None,
) -> str:
    """Gelen komut metninden yanıt üretir (ağ yok, sadece DB)."""
    cmd, args = _parse_command(text)
    if cmd in {"start", "help", ""}:
        return HELP_TEXT
    # Web ve API ile tutarlı: süresi geçmiş ilanlar sorgudan önce kapatılır.
    close_expired_ilanlar(db)
    if cmd == "son":
        limit = _parse_limit(args)
        rows, _ = list_ilanlar(db, limit=limit)
        if not rows:
            return "Henüz kayıtlı ilan yok."
        return _format_ilan_list(rows, f"Son {len(rows)} ilan", web_base_url)
    if cmd == "meslek":
        if not args or args[0] not in MESLEK_LABELS:
            return (
                f"Kullanım: <code>/meslek &lt;alan&gt; [1-{MAX_LIST_RESULTS}]</code>\nGeçerli alanlar:\n"
                + "\n".join(f"• <code>{alan}</code>" for alan in MESLEK_LABELS)
            )
        alan = args[0]
        limit = _parse_limit(args[1:])
        rows, total = list_ilanlar(db, meslek=alan, limit=limit)
        if not rows:
            return f"<b>{MESLEK_LABELS[alan]}</b> alanında ilan bulunamadı."
        return _format_ilan_list(
            rows, f"{MESLEK_LABELS[alan]} — son {len(rows)} / {total}", web_base_url
        )
    if cmd == "durum":
        durum = get_ilan_status_counts(db)
        meslek = get_meslek_counts(db)
        lines = ["<b>Durum sayımları</b>", ""]
        for key, label in STATUS_LABELS.items():
            lines.append(f"• {label}: {durum.get(key, 0)}")
        etiketli = [(a, c) for a, c in meslek.items() if c > 0]
        if etiketli:
            lines.extend(["", "<b>Meslek alanları</b>", ""])
            for alan, count in etiketli:
                lines.append(f"• {MESLEK_LABELS[alan]}: {count}")
        return "\n".join(lines)
    return f"Bilinmeyen komut: <code>{html.escape(cmd)}</code>\n\n{HELP_TEXT}"


def handle_update(
    update: dict[str, object],
    db: Session,
    *,
    web_base_url: str | None = None,
    send: Callable[[str, str], bool] = lambda chat_id, text: send_telegram(
        text, chat_id=chat_id
    ),
) -> bool:
    """
    Tek bir Telegram güncellemesini işler.

    Yalnızca metin mesajlarını ele alır; diğerlerini sessizce atlar.
    """
    message = update.get("message")
    if not isinstance(message, dict):
        return False
    text = message.get("text")
    chat = message.get("chat")
    if not isinstance(text, str) or not isinstance(chat, dict):
        return False
    chat_id = chat.get("id")
    if chat_id is None:
        return False
    if not is_chat_allowed(chat_id):
        logger.info("İzin verilmeyen sohbet reddedildi: %s", chat_id)
        return False

    reply = build_reply(text, db, web_base_url=web_base_url)
    return send(str(chat_id), reply)


def _web_base_url() -> str | None:
    """Özet sayfası bağlantıları için genel URL (varsa)."""
    import os

    value = os.getenv("WEB_BASE_URL", "").strip()
    return value or None


def run_bot(config: TelegramConfig | None = None, *, once: bool = False) -> None:
    """
    Botun ana döngüsü. `once=True` ise tek yoklama yapıp döner (test/CI için).
    """
    cfg = config or TelegramConfig.from_env()
    if not cfg.bot_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN tanımlı değil.")

    init_db()
    offset: int | None = None
    logger.info("Telegram botu başladı (uzun yoklama).")
    while True:
        updates = get_updates(cfg, offset=offset)
        for update in updates:
            update_id = update.get("update_id")
            if isinstance(update_id, int):
                offset = update_id + 1
            db = SessionLocal()
            try:
                handle_update(update, db, web_base_url=_web_base_url())
            except Exception:  # noqa: BLE001 — bot döngüsü tek mesaj yüzünden durmamalı
                logger.exception("Güncelleme işlenemedi: %s", update_id)
            finally:
                db.close()
        if once:
            return
        if not updates:
            time.sleep(1)

    # ulaşılmaz; ifade netliği için


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    run_bot()
