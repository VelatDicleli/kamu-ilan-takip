"""
tests/conftest.py

Testler AĞA ÇIKMAMALIDIR (AGENTS.md).
`.env` gerçek Supabase URL'i içerse bile testler yerel geçici SQLite kullanır:
bu dosya, uygulama modülleri import edilmeden önce DATABASE_URL'i ezer.
`load_dotenv` varsayılan olarak mevcut ortam değişkenlerini ezmez.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_TEST_DB_DIR = tempfile.mkdtemp(prefix="kamuilan-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB_DIR}/test-global.db"

# Ağa çıkan bileşenlerin test sırasında yanlışlıkla çağrılmasını engelle
os.environ.setdefault("OPENROUTER_API_KEY", "test-key-offline")

# Telegram: yerel .env'deki gerçek değerler testleri etkilemesin.
# Boş string atanır (pop DEĞİL): load_dotenv mevcut değişkenleri ezmediği için
# boş değer ".env"den geri yüklenmeyi engeller.
os.environ["TELEGRAM_ALLOWED_CHAT_IDS"] = ""
os.environ["TELEGRAM_CHAT_ID"] = ""
os.environ["TELEGRAM_BOT_TOKEN"] = ""
os.environ["TELEGRAM_WEBHOOK_SECRET"] = ""
os.environ["TELEGRAM_SETUP_TOKEN"] = ""
