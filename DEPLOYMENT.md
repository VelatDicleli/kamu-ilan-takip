# Deploy Rehberi

Bu proje üç parçadan oluşur ve hepsi ücretsiz planla çalışır:

| Parça | Platform | Görev |
|---|---|---|
| **Web sitesi + API** | Render (ücretsiz web servisi) | İlan listesi, detay, `/api/*`, Telegram botu |
| **Günlük tarama** | Yerel bilgisayar + Windows Görev Zamanlayıcı | 10:30–23:59 arası günde en fazla 2 kez tara → Supabase → Telegram |
| **Veritabanı** | Supabase (PostgreSQL) | Kalıcı veri |

> **Neden tarama yerelde:** SBB, Türkiye dışı veri merkezi IP'lerini 403 ile
> engelliyor. Render/GitHub/Vercel'den tarama çalışmaz (ölçüldü).

> Telegram komut botu (`/son`, `/meslek`, `/durum`) Render'daki web servisinin
> webhook ucu üzerinden çalışır — ayrı bir süreç gerekmez.

---

## 0. Ön koşul: yerelde hepsinin çalıştığını doğrula

```bash
pip install -r requirements.txt
pytest -q            # 182+ test ağsız geçmeli
ruff check .
```

---

## 1. Supabase (hazır)

Tabloları uygulama ilk açılışta kendisi oluşturur (`init_db`). Bağlantı dizesi
**pooler** üzerinden olmalı:

```
postgresql+psycopg://postgres.<PROJECT_REF>:<DB_PASSWORD>@aws-1-<REGION>.pooler.supabase.com:6543/postgres?sslmode=require
```

---

## 2. Günlük tarama — yerel Windows Görev Zamanlayıcı

**Neden bulutta değil:** SBB (`kamuilan.sbb.gov.tr`) Türkiye dışındaki veri
merkezi IP'lerini `403 Access Restricted` ile engelliyor. Render, GitHub Actions
ve Vercel'den ölçüldü — hepsi 403. Bu yüzden tarama, Türkiye IP'sinden çıkan
kişisel bilgisayarda çalışır.

### Kurulum (tek sefer)

1. `scripts\install_task.bat` dosyasına **sağ tık → Yönetici olarak çalıştır**
2. "KURULUM TAMAM" yazısını gör

Bu, Windows Görev Zamanlayıcı'ya **her 30 dakikada bir** `scripts\auto_scan.py`
çalıştıran bir görev ekler. Betik kendi karar verir:

| Koşul | Değer |
|---|---|
| Çalışma penceresi | **10:30 – 23:59** (yerel saat) |
| Günlük en fazla tarama | **2** |
| İki tarama arası en az süre | 7 saat |

Yani bilgisayar sabah 11'de açılırsa 1. tarama hemen olur; akşam 18:30'dan
sonra hâlâ açıksa 2. tarama yapılır. Saatler sabit değil — bilgisayarın açık
olduğu ana uyum sağlar.

Ayarları değiştirmek için ortam değişkenleri:

```
AUTO_SCAN_MAX_PER_DAY=2
AUTO_SCAN_MIN_GAP_HOURS=7
```

### Manuel test

```bat
"C:\Users\User\AppData\Local\Programs\Python\Python312\python.exe" scripts\auto_scan.py --force
```

Sonuçlar: `logs\scan.log`

### Kaldırma

```bat
schtasks /Delete /TN "KamuIlanTakip-AutoScan" /F
```

> Görev yalnızca bilgisayar açıkken çalışır. Kapalıyken kaçırılan tur, sonraki
> açılışta "son tarama 7 saatten eski" koşulu sağlanıyorsa telafi edilir.

---

## 2b. (Alternatif) Bulut tetikleyici — yalnızca bilgisayar açıkken

Render'da token korumalı bir uç nokta da vardır; ancak **SBB 403 verdiği için
buluttan tarama çalışmaz**. Bu uç, sadece tanılama amaçlı tutulmuştur:

```
POST /internal/scan          → 202 (arka planda tarama; bulutta 403)
GET  /internal/scan/status   → son sonuç
GET  /internal/sbb-check     → bu sunucudan SBB'ye erişim var mı
```

---

## 3. Render — web servisi

1. Render'da **New → Web Service**, repoyu bağla.
2. Build: `pip install -r requirements.txt`
3. Start: `uvicorn api.main:app --host 0.0.0.0 --port $PORT`
4. Free plan, Health Check: `/health`

### Ortam değişkenleri

| Ad | Açıklama |
|---|---|
| `DATABASE_URL` | Supabase pooler dizesi |
| `PYTHON_VERSION` | `3.12.0` |
| `TELEGRAM_BOT_TOKEN` | BotFather token'ı |
| `TELEGRAM_CHAT_ID` | Bildirim sohbeti |
| `SCAN_TOKEN` | `/internal/scan` için Bearer değeri |
| `WEB_BASE_URL` | `https://<servis>.onrender.com` |
| `OPENROUTER_API_KEY` | Tarama LLM çağrısı için **gerekli** |
| `OPENROUTER_MODEL` | ör. `nvidia/nemotron-3.5-super-vl:free` |

> Ücretsiz plan 15 dk hareketsizlikte uyur; ilk istek ~30–60 sn gecikir.

### Telegram komut botunu bağla (bir kez)

```bash
curl "https://<servis>.onrender.com/telegram/setup?token=<TELEGRAM_SETUP_TOKEN>"
```

Tanılama: `GET /telegram/health` → token/chat tanımlı mı (değer sızdırmaz).

---

## 4. Doğrulama

| Kontrol | Beklenen |
|---|---|
| `GET /health` | `status: ok` |
| `GET /api/ilanlar` | sayfalı JSON |
| `GET /api/meslekler` | 12 alan + sayı |
| `GET /telegram/health` | `bot_token_defined: true` |
| Telegram `/start` | yardım mesajı |
| `POST /internal/scan` | `202 {"status":"started"}` |

---

## Güvenlik notları

- `.env` repoya girmez; tüm sırlar Render panelinde tutulur.
- Telegram token'ı ve Supabase şifresi **sohbet/commit geçmişinde paylaşıldıysa**
  döndürülmesi (rotate) önerilir.
- `.claude/` klasörü yalnızca yerel araç ayarlarıdır; gizli değer içerebilir.
