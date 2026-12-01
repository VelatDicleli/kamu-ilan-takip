# Kamu İlan Takip 🔔

**Resmî kamu personel alım ilanlarını tarar, yapay zekâ ile özetler ve Telegram'dan bildirir.**

Kamu İlan Portalı'ndaki (SBB) A Grubu, B Grubu ve Sözleşmeli Personel ilanlarını takip eder.
PDF açmadan; kadro, kontenjan, KPSS/YDS şartı ve son başvuru tarihini tek bakışta görürsün.

---

## 🚀 Ne işe yarar?

| Özellik | Açıklama |
|---|---|
| 🔍 **Otomatik tarama** | Yeni ilanları SBB'den çeker (günde 2 kez) |
| 🤖 **AI özetleme** | PDF metnini LLM ile yapılandırılmış veriye dönüştürür |
| 🏷️ **Meslek filtresi** | 12 meslek alanı (yazılım, inşaat, hukuk, sağlık…) |
| 📱 **Telegram botu** | `/son`, `/meslek`, `/durum` komutlarıyla sorgulama |
| 🔔 **Anlık bildirim** | Yeni ilan yayımlandığında Telegram'a mesaj |
| 🌐 **Web sitesi** | İlan listesi, detay sayfası, meslek filtresi |
| 🔌 **REST API** | JSON formatında programatik erişim |
| ⏰ **Otomatik kapanış** | Son başvuru tarihi geçen ilanlar "Kapandı" olur |

---

## 📱 Telegram Botu (kendi kopyanı oluştur)

Bu proje **herkesin kendi botunu** çalıştırabileceği şekilde tasarlandı.
Paylaşılan tek bir bot yoktur; her kurulum kendi token'ını ve kendi
veritabanını kullanır.

### 3 adımda kendi botun

**1. BotFather'dan token al**
1. Telegram'da [@BotFather](https://t.me/BotFather) → `/newbot`
2. Bir isim ve kullanıcı adı ver
3. BotFather'ın verdiği token'ı kaydet (`123456789:AAE...`)

**2. Sohbet id'ni öğren**
1. Kendi botuna Telegram'dan bir mesaj at (`/start`)
2. Tarayıcıda aç:
   ```
   https://api.telegram.org/bot<TOKEN>/getUpdates
   ```
3. Yanıttaki `"chat":{"id":123456789}` değerini al

**3. `.env` dosyana yaz**

```env
TELEGRAM_BOT_TOKEN=123456789:AAE...
TELEGRAM_CHAT_ID=123456789
```

Bildirimler ve bot komutları bu token ile **senin** kurulumunda çalışır.
Bu proje hiçbir merkezî bot sunmaz.

### Desteklenen komutlar

| Komut | Ne yapar |
|---|---|
| `/son` | En son 3 ilanı gösterir |
| `/son 5` | En son 5 ilan (en fazla 10) |
| `/meslek yazilim_bilisim` | Yazılım alanındaki ilanlar |
| `/meslek insaat 2` | İnşaat alanından 2 ilan (en fazla 10) |
| `/durum` | Durum ve meslek sayımları |
| `/help` | Kullanım rehberi |

Meslek alanları: `yazilim_bilisim`, `insaat`, `isletme_iktisat`, `hukuk`,
`elektrik_elektronik`, `makine`, `saglik`, `egitim`, `mimarlik_sehircilik`,
`harita_geomatik`, `fen_temel_bilimler`, `gida_tarim`

---

## 🏗️ Mimari

```
┌─────────────────┐     ┌──────────────────┐     ┌─────────────────┐
│  SBB Portalı    │────▶│  Tarama + AI     │────▶│   Supabase      │
│  (kamuilan)     │     │  (yerel/TR IP)   │     │   (PostgreSQL)  │
└─────────────────┘     └──────────────────┘     └────────┬────────┘
                                                          │
                              ┌───────────────────────────┼──────────────┐
                              ▼                           ▼              ▼
                      ┌───────────────┐        ┌──────────────┐  ┌──────────┐
                      │  Render       │        │  Telegram    │  │  REST    │
                      │  Web + API    │        │  Bot (senin) │  │  API     │
                      └───────────────┘        └──────────────┘  └──────────┘
```

> **Neden tarama yerelde?** SBB, Türkiye dışındaki veri merkezi IP'lerini
> `403 Access Restricted` ile engelliyor. Buluttan tarama çalışmaz (ölçüldü),
> bu yüzden tarama Türkiye IP'sinde — kişisel bilgisayarda — çalışır.

---

## 🛠️ Teknolojiler

| Katman | Teknoloji |
|---|---|
| Dil | Python 3.12 |
| Web / API | FastAPI + uvicorn |
| Şablon | Jinja2 (SSR) |
| Veritabanı | SQLAlchemy 2 + PostgreSQL (Supabase) |
| AI | OpenRouter (OpenAI uyumlu) |
| Scraper | httpx + BeautifulSoup4 + pdfplumber |
| Bildirim | Telegram Bot API |
| Test | pytest — **203 test, ağsız** |
| Lint | ruff |

---

## ⚡ Hızlı Başlangıç

```bash
# 1. Klonla
git clone https://github.com/VelatDicleli/kamu-ilan-takip.git
cd kamu-ilan-takip

# 2. Sanal ortam
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # Linux / macOS

# 3. Bağımlılıklar
pip install -r requirements.txt

# 4. Ortam değişkenleri
cp .env.example .env
# .env dosyasını doldur (aşağıdaki tabloya bak)

# 5. Sunucu
uvicorn api.main:app --reload
```

Web arayüzü: **http://localhost:8000**
API dokümantasyonu: **http://localhost:8000/docs**

---

## ⚙️ Ortam Değişkenleri

| Değişken | Zorunlu | Açıklama |
|---|---|---|
| `OPENROUTER_API_KEY` | ✅ | OpenRouter API anahtarı |
| `OPENROUTER_MODEL` | ✅ | Model adı (ör. `nvidia/nemotron-3.5-super-vl:free`) |
| `DATABASE_URL` | — | Varsayılan: yerel SQLite. Üretimde Supabase |
| `TELEGRAM_BOT_TOKEN` | — | Telegram bildirimleri için |
| `TELEGRAM_CHAT_ID` | — | Bildirimlerin gideceği sohbet |
| `SCAN_TOKEN` | — | `/internal/scan` Bearer anahtarı |
| `WEB_BASE_URL` | — | Telegram mesajlarındaki site bağlantısı |

> ⚠️ Anahtarlar **yalnızca** `.env` içinde tutulur; koda ve repoya asla yazılmaz.
> `.env` `.gitignore`'dadır. Her kurulum **kendi** anahtarlarını kullanır —
> bu repoda hiçbir çalışan token/anahtar yoktur.

---

## 🍴 Kendi kopyanı kurma (fork rehberi)

Bu projeyi kendi sunucunda/hesabında çalıştırmak için:

| Adım | Yapılacak |
|---|---|
| 1️⃣ | Repoyu **fork**'la (veya klonla) |
| 2️⃣ | [Supabase](https://supabase.com)'de ücretsiz proje aç → `DATABASE_URL` al |
| 3️⃣ | [OpenRouter](https://openrouter.ai) hesabı aç → `OPENROUTER_API_KEY` al |
| 4️⃣ | [@BotFather](https://t.me/BotFather)'dan **kendi** botunu oluştur |
| 5️⃣ | [Render](https://render.com)'da web servisi aç (ücretsiz) |
| 6️⃣ | Taramayı kendi bilgisayarında zamanla (`scripts\install_task.bat`) |

Ayrıntılı adımlar: [`DEPLOYMENT.md`](DEPLOYMENT.md)

> **Not:** Bu projede paylaşılan tek bir canlı kurulum yoktur. Herkes kendi
> kopyasını, kendi veritabanıyla çalıştırır.

---

## 🔌 API Uç Noktaları

| Uç Nokta | Açıklama |
|---|---|
| `GET /` | Web arayüzü — ilan listesi + meslek filtresi |
| `GET /ilan/{id}` | İlan detay sayfası |
| `GET /api/ilanlar` | İlanlar (JSON, sayfalı, `?durum=` ve `?meslek=` filtreli) |
| `GET /api/ilanlar/{id}` | Tek ilan detayı |
| `GET /api/meslekler` | 12 meslek alanı + ilan sayıları |
| `GET /health` | Sağlık kontrolü |
| `GET /status` | Sistem durumu |
| `GET /docs` | Swagger API dokümantasyonu |

**Örnek:**

```bash
curl "https://<servis>.onrender.com/api/ilanlar?meslek=yazilim_bilisim&limit=5"
```

---

## 🧪 Testler

```bash
pytest -q          # 203 test, tamamı ağsız
ruff check .
```

Testler `.env`'deki gerçek veritabanını kullanmaz — `tests/conftest.py` geçici
SQLite'a yönlendirir. Ağ çağrıları mock'lanır.

---

## 🚢 Çalıştırma

### Web sitesi (Render — ücretsiz)

```
Build:  pip install -r requirements.txt
Start:  uvicorn api.main:app --host 0.0.0.0 --port $PORT
Health: /health
```

### Günlük tarama (Windows Görev Zamanlayıcı)

```
scripts\install_task.bat  → sağ tık → Yönetici olarak çalıştır
```

Her 30 dakikada bir kontrol eder; **10:30–23:59** arasında günde **en fazla 2**
tarama yapar. Sonuçlar `logs\scan.log` dosyasında.

```
scripts\auto_scan.py --force      # hemen tara
scripts\auto_scan.py --dry-run    # sadece koşulları kontrol et
```

### Disk temizliği

Ham PDF'ler otomatik temizlenir (180 günden eski):

```
scripts\cleanup_raw.py --dry-run  # ne silineceğini göster
```

Detaylı kurulum: [`DEPLOYMENT.md`](DEPLOYMENT.md)

---

## 📁 Proje Yapısı

```
kamu-ilan-takip/
├── api/            # FastAPI uçları, şemalar, güvenlik, Telegram webhook
├── db/             # SQLAlchemy modelleri ve repository
├── extractor/      # LLM çıkarımı, meslek sınıflandırıcı, önbellek, bütçe
├── scraper/        # SBB tarama, PDF indirme, uçtan uca akış
├── notifier/       # Telegram bildirim ve bot mantığı, hata günlüğü
├── web/            # Jinja2 sayfa route'ları
├── scripts/        # Otomatik tarama, zamanlayıcı kurulumu, temizlik
├── templates/      # HTML şablonları
├── static/         # CSS ve JS
├── tests/          # 203 ağsız test
└── fixtures/       # Test verileri (HTML / PDF örnekleri)
```

---

## 🔒 Gizlilik

- Kişisel veri **toplanmaz** (IP, çerez, kullanıcı hesabı yok)
- Trafik sayacı yalnızca anonim yol/durum istatistiği tutar
- Tüm veriler kamuya açık resmî ilanlardan gelir
- Özetler otomatik üretilir — **başvurmadan önce resmî ilanı kontrol edin**

---

*Bu proje resmî bir kurum uygulaması değildir. Veriler SBB'nin kamuya açık ilanlarından derlenir.*
