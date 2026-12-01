# PROGRESS — Kamu İlan Özet Projesi

> Her aşama bittikten sonra bu dosya güncellenir. Durum: `🔲 bekliyor` · `🔄 devam ediyor` · `✅ tamamlandı` · `⛔ engellendi`

---

## Genel durum

**Son güncelleme:** 2026-12-01  
**Aktif çalışma:** Kalıcı ilan kimliği düzeltmesi tamamlandı (aşağıdaki bölüm)

---

## Kalıcı İlan Kimliği — Eski İlan / Kopya Düzeltmesi (2026-12-01)

> Kullanıcı bildirimi: "telegramdan bakınca eski ilanları gösteriyor".

**Kök neden:** SBB detay URL'indeki `kod` parametresi kalıcı kimlik değildi — aynı
ana sayfa iki kez çekildiğinde kodların hiçbiri eşleşmiyordu (ortak kod = 0).
Kod idempotency anahtarı sayıldığı için aynı ilan her taramada yeniden ekleniyordu.

| Adım | İçerik | Durum |
|------|--------|-------|
| K1 | `scraper/identity.py`: `belge_anahtari = sha256(normalize metin)` | ✅ tamamlandı |
| K2 | `ilanlar.belge_anahtari` kolonu + UNIQUE; `kod` UNIQUE kaldırıldı | ✅ tamamlandı |
| K3 | Runner/repository/storage kalıcı anahtara göre idempotent | ✅ tamamlandı |
| K4 | `scripts/migrate_belge_anahtari.py` + `scripts/dedupe_ilanlar.py` | ✅ tamamlandı |
| K5 | Mevcut DB onarıldı: 79 → 30-31 satır, 49 kopya silindi | ✅ tamamlandı |
| K6 | `log_failure` PermissionError artık taramayı durdurmuyor | ✅ tamamlandı |
| K7 | Telegram `/son`, süresi dolanları web/API gibi kapatıyor | ✅ tamamlandı |

- **Canlı doğrulama:** Tur 1 → 28 kart / **1 yeni** / 27 atlanan / 0 hata;
  Tur 2 → **0 yeni** / 28 atlanan. (Önce her turda ~26 "yeni" ekleniyordu.)
- **Ham veri:** 99 dizin → 31 dizin (28 MB → 8.4 MB); tekilleştirme belge anahtarına göre.
- **Test:** 200 ağsız ✅, ruff temiz.
- **Yedek:** `backups/pre-migration-*.json` (migration öncesi tam veri).

---

## Liste Sırası ve `/son` Limiti (2026-12-01)

> Kullanıcı bildirimi: "son 15 yazdım sadece 5 ilan geliyor, en güncelleri gelmiyor".

İki ayrı hata:

1. **Limit 5'e sabitlenmişti** — `MAX_LIST_RESULTS = 5`; `/son 15` yazılsa da kırpılıyordu.
2. **Yanlış sıralama** — `created_at DESC` (ilanın DB'ye eklenme anı) kullanılıyordu.
   SBB `yayın_tarihi` vermediği için "en yeni" sinyali sitedeki feed sırasıdır.
   Bandırma feed'de 3., Sağlık 4. sıradaydı; listede 17. ve 5. görünüyordu.

| Adım | İçerik | Durum |
|------|--------|-------|
| L1 | `IlanCard.sira` — kartın ana sayfadaki sırası | ✅ tamamlandı |
| L2 | `ilanlar.kaynak_sira` kolonu + migration bayrağı | ✅ tamamlandı |
| L3 | `list_ilanlar` sıralaması: `kaynak_sira` ASC (NULL sona) | ✅ tamamlandı |
| L4 | Her turda mevcut kayıtların sırasını tazeleyen `_refresh_kaynak_sira` | ✅ tamamlandı |
| L5 | `MAX_LIST_RESULTS` 5 → 10; yardım metinleri güncellendi | ✅ tamamlandı |

- **Doğrulama:** Feed sırası iki çekimde de aynı. Liste artık MEB, Gelir İdaresi,
  Bandırma, Sağlık, HSK… sırasında; `/son 10` 10 ilan döndürüyor (3744 karakter < 4096).
- **Not:** Feed'de artık olmayan 3 ilanın sırası NULL; listenin sonunda kalıyor.
- **Test:** 203 ağsız ✅, ruff temiz.

---

## Supabase Veritabanı Geçişi (2026-11-30)

| Adım | İçerik | Durum |
|------|--------|-------|
| S1 | `psycopg` sürücüsü + `requirements.txt` geri getirme | ✅ tamamlandı |
| S2 | `db/session.py` PostgreSQL ayarları (pre-ping, recycle, pooler) | ✅ tamamlandı |
| S3 | Supabase'de tabloların oluşturulması + yazma/okuma doğrulaması | ✅ tamamlandı |
| S4 | Testlerin ağa çıkmaması için `tests/conftest.py` | ✅ tamamlandı |
| S5 | Dokümantasyon (README, `.env.example`) | ✅ tamamlandı |

- **Bölge/baglantı:** Proje `ap-southeast-2` (Sydney). Pooler host: `aws-1-ap-southeast-2.pooler.supabase.com:6543` (IPv4). Doğrudan host yalnızca IPv6.
- **Tablolar (Supabase public):** `ilanlar`, `kadrolar`, `kadro_meslekleri`, `scrape_runs`, `extraction_cache`, `daily_api_usage`.
- **Gecikme:** İlk bağlantı ~6 sn, havuzdan sonraki ~1.3 sn (Sydney uzaklığı). `pool_pre_ping` + `pool_recycle=1800` eklendi.
- **Gizlilik:** Şifre/anahtarlar yalnızca `.env` içinde; `.env` `.gitignore`'da. `.env.example` değer içermez.
- **Test:** 108/108 ağsız ✅ (`conftest.py` DATABASE_URL'i geçici SQLite'a sabitler), ruff temiz.

---

## Meslek Alanı Filtresi (2026-11-30)

> Kullanıcı talebi: ilanları meslek alanına göre filtrele (yazılım, işletme, inşaat mühendisliği vb.).
> Onaylanan yaklaşım: kural tabanlı sınıflandırma, kadro düzeyinde çoklu etiket, 12 alanlı sözlük.

| Adım | İçerik | Durum |
|------|--------|-------|
| M1 | Meslek sınıflandırıcı + `kadro_meslekleri` tablosu + API alanı + testler | ✅ tamamlandı |
| M2 | Repository/API meslek filtresi + sayımlar | ✅ tamamlandı |
| M3 | Web filtre çubuğu + rozetler + sayfalama uyumu | ✅ tamamlandı |
| M4 | Mevcut veri geri doldurma + dokümantasyon + doğrulama | 🔲 bekliyor |

- **M1 yapılanlar:** `extractor/meslek.py` (12 alan, Türkçe normalizasyon, kanıt yoksa boş sonuç), `db/models.py` `KadroMeslek` çoka-çok tablosu + `Kadro.meslek_alanlari`, `db/repository.py` yazma/cascade temizliği, `api/schemas.py` `KadroOut.meslek_alanlari`, `tests/test_meslek.py` ve `tests/test_api.py` güncellemeleri.
- **M2 yapılanlar:** `list_ilanlar(..., meslek=...)` (JOIN + tekrar eden ilan ayıklama), `get_meslek_counts()` (ilan bazlı, tüm 12 alan sıfır dahil), `GET /api/ilanlar?meslek=...` (geçersiz değer → 422), `GET /api/meslekler` (etiket + sayı), 4 yeni API testi (filtre, 422, sayım, sayfalama/tekilleştirme).
- **M3 yapılanlar:** `web/routes.py` `?meslek=` parametresi (geçersiz değer yok sayılır), `count_ilanlar()` ve `meslek_label` filtresi, `templates/index.html` filtre çubuğu (sayısı >0 olan çipler + etkin çip + "Tümü" genel sayı + temizle linki), kart ve detay sayfası meslek rozetleri, filtreyi koruyan sayfalama (`?page=N&meslek=...`), boş-sonuç mesajı; `static/style.css` çip/rozet stilleri (açık+koyu tema, mobil); `tests/test_web.py` 6 yeni test.
- **Doğrulama:** 108/108 ağsız test ✅, `ruff check .` temiz. `tests/test_scraper.py` bu ortamda `pdfplumber` kurulu olmadığı için toplanamıyor.
- **Karar:** Meslek yalnızca ünvan + bölümlerdeki kanıttan çıkarılır; eşleşme yoksa etiket üretilmez.

---

## Değişiklik Talebi — Yeni Adımlar (2026-11-30)

> Kullanıcı değişiklik talebini onayladı. Eski 6 aşama tamamlanmış olup günlüğe arşivlenmiştir.  
> Talep kapsamı: çoklu kadro desteği, OpenRouter geçişi, filtre/arama kaldırma, SBB link teşhisi.

| Adım | İçerik | Durum |
|------|--------|-------|
| R1 | SBB link teşhisi + OpenRouter model önerisi (kod yok) | ✅ tamamlandı |
| R2 | Veri modeli güncelleme: çoklu kadro tablosu + testler | ✅ tamamlandı |
| R3 | OpenRouter istemcisi, önbellek, bütçe sayacı, retry mantığı | ✅ tamamlandı |
| R4 | Çıkarım: çoklu kadro şema + doğrulama + test | ✅ tamamlandı |
| R5 | Ana sayfa kart tasarımı (çoklu kadro, bekliyor/kapandı durumları) | ✅ tamamlandı |
| R6 | Sayfalama + "Kapandı" etiketi + entegrasyon | ✅ tamamlandı |

### Şu anki adım: R6 tamamlandı ✅

- **Yapılanlar:** `web/routes.py`'e `page` query parametresi (PAGE_SIZE=20), `templates/index.html`'e Önceki/Sonraki sayfalama nav bloğu, `static/style.css`'e `.pagination*` stilleri, `tests/test_web.py`'e 5 yeni test (sayfalama, kapandı etiketi, geçersiz page).
- **Bitti tanımı:** Sayfalama çalışıyor, 51/51 test geçiyor, ruff temiz, `PROGRESS.md` güncel.
- **Bağımlılık:** R5 tamamlandı ✅.

---

## Kararlar

| Tarih | Karar | Gerekçe |
|-------|-------|---------|
| 2026-11-30 | Anthropic → OpenRouter | Kullanıcı tercihi; ücretsiz `:free` modeller kullanılacak |
| 2026-11-30 | Tek kadro → çoklu kadro veri modeli | Bir ilanda birden fazla kadro olabilir |
| 2026-11-30 | Filtre/arama kaldırıldı | Kapsam sadeleştirme; fikirler bölümüne taşındı |
| 2026-11-30 | OpenRouter modeli: `nvidia/nemotron-3.5-super-vl:free` | Kullanıcı tercihi |

---

## Açık sorular / engeller

- SBB sitesi erişilebilir ✅ — detay sayfaları oturum çerezi (ASP.NET_SessionId) ile PDF döndürüyor
- OpenRouter modeli: `nvidia/nemotron-3.5-super-vl:free` (kullanıcı seçti, 2026-11-30)

---

## Test durumu

- Son çalıştırma: 2026-11-30, `tests/` (scraper hariç) **108/108 ✅**, `ruff check .` temiz.
- Komut: `python -m pytest tests/ --ignore=tests/test_scraper.py -q`
- Not: `tests/test_scraper.py` bu ortamda `pdfplumber` kurulu olmadığı için toplanamıyor; `requirements.txt` çalışma ağacından silinmiş durumda.

---

## Fikirler / Kapsam Dışı

- Filtre: meslek grubu, kadro tipi, KPSS var/yok
- Arama kutusu
- Kategori/meslek grubu butonları
- Sıralama seçenekleri
- Kullanıcı hesabı / bildirim aboneliği
- Telegram bildirimi

---

## Adım günlüğü

### 2026-11-30 — Eski aşamalar (tamamlandı)

| Tarih | Aşama | Yapılan | Durum |
|-------|-------|---------|-------|
| 2026-11-30 | 0 | Araştırma raporu + fixtures/ klasörü | ✅ |
| 2026-11-30 | 1 | Scraper modülü (client/listing/downloader/storage/scheduler). 27/27 test. | ✅ |
| 2026-11-30 | 2 | OpenRouter çıkarım (schemas/prompt/cache/client/pipeline). 52/52 test. | ✅ |
| 2026-11-30 | 3 | SQLAlchemy DB + FastAPI (/api/ilanlar, /api/ilanlar/{id}, /health). 61/61 test. | ✅ |
| 2026-11-30 | 4 | Jinja2 SSR web arayüzü (/, /ilan/{id}, açık/koyu tema). 65/65 test. | ✅ |
| 2026-11-30 | 5 | eval/ karşılaştırma + notifier/ e-posta. 74/74 test. | ✅ |
| 2026-11-30 | 6 | Dockerfile + DEPLOYMENT.md (Render) + /health + /status. 77/77 test. | ✅ |

### 2026-11-30 — Değişiklik talebi

| Tarih | Adım | Yapılan | Durum |
|-------|------|---------|-------|
| 2026-11-30 | — | Değişiklik talebi onaylandı. prompt/antigravity-prompt-kamu-ilan.md ve AGENTS.md güncellendi. PROGRESS.md yeniden düzenlendi. | ✅ |
| 2026-11-30 | R1 | SBB teşhisi + OpenRouter model araştırması tamamlandı, `nvidia/nemotron-3.5-super-vl:free` seçildi. | ✅ |
| 2026-11-30 | R2 | Çoklu kadro veri modeli (`ilanlar` + `kadrolar`), Pydantic `Kadro`/`IlanExtraction`, `repository.py`, filtre/aramasız `/api/ilanlar` uçları ve `tests/test_api.py` güncellendi. 9/9 test geçti, ruff temiz. | ✅ |
| 2026-11-30 | R3 | `openai` SDK tabanlı OpenRouterClient (`OPENROUTER_MODEL`, max 2 deneme, 429 üstel bekleme), `DailyBudgetTracker` (UTC günlük sayaç, %90 sınırı) ve `ExtractionCache` DB önbelleği tamamlandı. 18/18 test geçti, ruff temiz. | ✅ |
| 2026-11-30 | R4 | Kural tabanlı ön-ayrıştırma (`extractor/rules.py`), çoklu kadro prompt'u (`extractor/prompt.py`), bütçe+önbellek entegreli `pipeline.py` ve `tests/test_extractor.py` tamamlandı. 43/43 test geçti, ruff temiz. | ✅ |
| 2026-11-30 | R6 | Sayfalama (`page` query param, Önceki/Sonraki nav, PAGE_SIZE=20), `Kapandı` rozet+CSS, geçersiz `page` koruması ve 5 yeni web testi. 51/51 test geçti, ruff temiz. | ✅ |
| 2026-11-30 | Düzeltme | `templates/index.html` çoklu kadro + tek sütun (`.cards-list`) + `Aktif`/`Özet hazırlanıyor`/`İnceleme Bekliyor`/`Kapandı` rozetleri + boş kontenjan düzeltmesi; `scraper/scheduler.py` & `scraper/__main__.py` günde 2 kez (`09:00`, `18:00`); başlıkta `(Kapandı)` temizliği; 83/83 test ✅, ruff temiz. | ✅ |
| 2026-11-30 | Kapsam | Yalnızca A Grubu, B Grubu ve Sözleşmeli Personel ilanları (`scraper/listing.py` `classify_baslik`, `Ilan.kategori`, `IlanSummary.kategori`, `index.html`/`detail.html` rozet, yeniden eskiye listeleme). 110/110 test ✅, ruff temiz. | ✅ |
