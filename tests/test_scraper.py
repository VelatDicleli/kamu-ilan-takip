"""
tests/test_scraper.py

Scraper modülü testleri.
Ağa bağlanmaz — fixtures/ klasöründeki kayıtlı dosyaları kullanır.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Proje kökünü sys.path'e ekle
sys.path.insert(0, str(Path(__file__).parent.parent))

from scraper.downloader import RawIlan, _extract_text, download_ilan
from scraper.listing import classify_baslik, parse_listing_html
from scraper.storage import already_stored, load_raw_text, save_raw_ilan

FIXTURES = Path(__file__).parent.parent / "fixtures"


# ---------------------------------------------------------------------------
# Yardımcı fonksiyonlar
# ---------------------------------------------------------------------------


def _load_fixture_html(name: str) -> str:
    """Fixture HTML dosyasını yükler."""
    path = FIXTURES / name
    if not path.exists():
        pytest.skip(f"Fixture bulunamadı: {path}")
    return path.read_text(encoding="utf-8")


def _load_fixture_pdf(name: str) -> bytes:
    """Fixture PDF dosyasını yükler."""
    path = FIXTURES / name
    if not path.exists():
        pytest.skip(f"Fixture PDF bulunamadı: {path}")
    return path.read_bytes()


# ---------------------------------------------------------------------------
# listing.py testleri
# ---------------------------------------------------------------------------


class TestParseListing:
    def test_ana_sayfa_fixture_yukleniyor(self) -> None:
        """Ana sayfa fixture'ı yüklenebilmeli."""
        html = _load_fixture_html("ana_sayfa.html")
        assert len(html) > 1000, "HTML çok kısa, fixture bozuk olabilir."

    def test_ilan_kartlari_cikariliyor(self) -> None:
        """Ana sayfa HTML'sinden en az 1 ilan kartı çıkarılmalı."""
        html = _load_fixture_html("ana_sayfa.html")
        cards = parse_listing_html(html)
        assert len(cards) > 0, "Hiç ilan kartı bulunamadı."

    def test_ilan_kartlari_tekil(self) -> None:
        """Çıkarılan ilan kodları tekil olmalı."""
        html = _load_fixture_html("ana_sayfa.html")
        cards = parse_listing_html(html)
        kods = [c.kod for c in cards]
        assert len(kods) == len(set(kods)), "Tekrarlanan ilan kodu var."

    def test_ilan_kart_alanlari_dolu(self) -> None:
        """İlk kartın zorunlu alanları boş olmamalı."""
        html = _load_fixture_html("ana_sayfa.html")
        cards = parse_listing_html(html)
        card = cards[0]
        assert card.kod, "kod boş."
        assert card.kurum, "kurum boş."
        assert card.baslik, "baslik boş."
        assert card.detay_url.startswith("http"), "detay_url geçersiz."

    def test_detay_url_tam_url(self) -> None:
        """detay_url mutlak URL olmalı."""
        html = _load_fixture_html("ana_sayfa.html")
        cards = parse_listing_html(html)
        for card in cards[:5]:
            assert card.detay_url.startswith("https://"), (
                f"Göreceli URL: {card.detay_url}"
            )

    def test_bos_html_bos_liste(self) -> None:
        """Boş HTML → boş liste, hata vermemeli."""
        cards = parse_listing_html("")
        assert cards == []

    def test_ilan_linki_olmayan_html(self) -> None:
        """İlan linki olmayan HTML → boş liste."""
        cards = parse_listing_html("<html><body><p>Merhaba</p></body></html>")
        assert cards == []

    @pytest.mark.parametrize(
        "fixture_name",
        [
            "ana_sayfa.html",
        ],
    )
    def test_buyuk_fixture_performans(self, fixture_name: str) -> None:
        """Büyük HTML dosyası 2 saniye içinde ayrıştırılmalı."""
        import time

        html = _load_fixture_html(fixture_name)
        t0 = time.monotonic()
        parse_listing_html(html)
        elapsed = time.monotonic() - t0
        assert elapsed < 2.0, f"Ayrıştırma çok yavaş: {elapsed:.2f}s"

    @pytest.mark.parametrize(
        ("baslik", "expected"),
        [
            ("40 DEVLET GELİR UZMAN YARDIMCISI ALACAK", "a_grubu"),
            ("35 MÜFETTİŞ YARDIMCISI ALACAK", "a_grubu"),
            ("10 STAJYER HAZİNE KONTROLÖRÜ ALACAK", "a_grubu"),
            ("60 KAYMAKAM ADAYI ALACAK", "a_grubu"),
            ("7 AFET VE ACİL DURUM YÖNETİMİ DENETÇİ YARDIMCISI ALACAK", "a_grubu"),
            ("8 MEMUR ALACAK", "b_grubu"),
            ("7 SÖZLEŞMELİ PERSONEL ALACAK", "sozlesmeli"),
            ("22 SÖZLEŞMELİ AVUKAT ALACAK", "sozlesmeli"),
            ("4 SÖZLEŞMELİ UZMAN PERSONEL ALACAK", "sozlesmeli"),
            ("100 SüREKLİ İŞÇİ ALACAK", None),
            ("7 ENGELLİ VE 6 ESKİ HÜKÜMLÜ İŞÇİ ALACAK", None),
            ("9000 UZMAN ERBAŞ TEMİN EDİLECEKTİR.", None),
            ("500 SÖZLEŞMELİ ER TEMİN EDİLECEKTİR", None),
            ("2 BİLİŞİM PERSONELİ ALACAK", None),
        ],
    )
    def test_classify_baslik(self, baslik: str, expected: str | None) -> None:
        """Yalnızca A Grubu, B Grubu ve Sözleşmeli Personel ilanları kabul edilmeli."""
        assert classify_baslik(baslik) == expected

    def test_parse_listing_kapsam_disi_atlar(self) -> None:
        """parse_listing_html işçi ve erbaş ilanlarını atlamalı, kategori atamalı."""
        html = """
        <html><body>
            <a href="ilanDetay.aspx?kod=kod1"><h5><span>KURUM A</span><span>10 UZMAN YARDIMCISI ALACAK</span><span>01-15 Aralık</span></h5></a>
            <a href="ilanDetay.aspx?kod=kod2"><h5><span>KURUM B</span><span>50 SÜREKLİ İŞÇİ ALACAK</span><span>01-15 Aralık</span></h5></a>
            <a href="ilanDetay.aspx?kod=kod3"><h5><span>KURUM C</span><span>5 MEMUR ALACAK</span><span>01-15 Aralık</span></h5></a>
            <a href="ilanDetay.aspx?kod=kod4"><h5><span>KURUM D</span><span>1000 UZMAN ERBAŞ TEMİNİ</span><span>01-15 Aralık</span></h5></a>
            <a href="ilanDetay.aspx?kod=kod5"><h5><span>KURUM E</span><span>12 SÖZLEŞMELİ PERSONEL ALACAK</span><span>01-15 Aralık</span></h5></a>
        </body></html>
        """
        cards = parse_listing_html(html)
        assert [c.kod for c in cards] == ["kod1", "kod3", "kod5"]
        assert [c.kategori for c in cards] == ["a_grubu", "b_grubu", "sozlesmeli"]


# ---------------------------------------------------------------------------
# downloader.py testleri
# ---------------------------------------------------------------------------


class TestExtractText:
    def test_fixture_pdf_metin_cikariliyor(self) -> None:
        """Fixture PDF'inden metin çıkarılabilmeli."""
        pdf_bytes = _load_fixture_pdf("ilan_1.pdf")
        text, page_count, ocr_needed = _extract_text(pdf_bytes)
        assert page_count >= 1, "Sayfa sayısı 0."
        assert len(text) > 20, "Metin çok kısa."
        assert not ocr_needed, "OCR gerekli olarak işaretlendi (taranmış PDF?)."

    @pytest.mark.parametrize("fixture_num", [1, 2, 3, 4, 5])
    def test_fixture_pdfleri_okunuyor(self, fixture_num: int) -> None:
        """Her fixture PDF'i okunabilmeli ve metin içermeli."""
        pdf_bytes = _load_fixture_pdf(f"ilan_{fixture_num}.pdf")
        text, page_count, _ocr_needed = _extract_text(pdf_bytes)
        assert page_count >= 1
        assert len(text) > 50, (
            f"ilan_{fixture_num}.pdf metin çok kısa: {len(text)} karakter"
        )

    def test_bozuk_pdf_hata_firlatiyor(self) -> None:
        """Geçersiz PDF verisi hata fırlatmalı."""
        with pytest.raises(Exception, match="."):
            _extract_text(b"bu bir PDF degil")

    def test_pdf_sha256_tutarli(self) -> None:
        """Aynı PDF için sha256 her seferinde aynı olmalı."""
        pdf_bytes = _load_fixture_pdf("ilan_1.pdf")
        h1 = hashlib.sha256(pdf_bytes).hexdigest()
        h2 = hashlib.sha256(pdf_bytes).hexdigest()
        assert h1 == h2

    def test_download_ilan_mock(self) -> None:
        """download_ilan ağa bağlanmadan mock response ile çalışmalı."""
        pdf_bytes = _load_fixture_pdf("ilan_1.pdf")

        mock_resp = MagicMock()
        mock_resp.headers = {"content-type": "application/pdf; charset=utf-8"}
        mock_resp.content = pdf_bytes

        mock_client = MagicMock()

        with patch("scraper.downloader.fetch_with_retry", return_value=mock_resp):
            raw = download_ilan(
                mock_client,
                "test_kod_123",
                "https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=test",
            )

        assert raw.kod == "test_kod_123"
        assert raw.pdf_bytes == pdf_bytes
        assert len(raw.text) > 0
        assert raw.pdf_sha256 == hashlib.sha256(pdf_bytes).hexdigest()
        assert not raw.ocr_needed

    def test_download_ilan_yanlis_content_type(self) -> None:
        """PDF olmayan yanıt → ValueError fırlatmalı."""
        mock_resp = MagicMock()
        mock_resp.headers = {"content-type": "text/html"}
        mock_resp.content = b"<html>404</html>"

        mock_client = MagicMock()

        with (
            patch("scraper.downloader.fetch_with_retry", return_value=mock_resp),
            pytest.raises(ValueError, match="Beklenmeyen içerik türü"),
        ):
            download_ilan(
                mock_client,
                "test",
                "https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=x",
            )


# ---------------------------------------------------------------------------
# storage.py testleri
# ---------------------------------------------------------------------------


class TestStorage:
    def _make_raw_ilan(self, pdf_bytes: bytes | None = None) -> RawIlan:
        if pdf_bytes is None:
            pdf_bytes = _load_fixture_pdf("ilan_1.pdf")
        text, page_count, ocr_needed = _extract_text(pdf_bytes)
        return RawIlan(
            kod="test_kod_abcdef123",
            detay_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=test",
            pdf_bytes=pdf_bytes,
            pdf_sha256=hashlib.sha256(pdf_bytes).hexdigest(),
            text=text,
            page_count=page_count,
            ocr_needed=ocr_needed,
        )

    def test_save_and_load(self) -> None:
        """Kaydedilen ilan metni geri yüklenebilmeli."""
        raw = self._make_raw_ilan()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest = save_raw_ilan(raw, base)
            assert dest.exists()
            loaded = load_raw_text(raw.kod, base)
            assert loaded == raw.text

    def test_already_stored(self) -> None:
        """Kaydedilmiş ilan 'already_stored' döndürmeli."""
        raw = self._make_raw_ilan()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            assert not already_stored(raw.kod, base)
            save_raw_ilan(raw, base)
            assert already_stored(raw.kod, base)

    def test_idempotent_save(self) -> None:
        """Aynı sha256 ile ikinci kayıt mevcut dosyayı değiştirmemeli."""
        raw = self._make_raw_ilan()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest1 = save_raw_ilan(raw, base)
            mtime1 = (dest1 / "meta.json").stat().st_mtime

            import time

            time.sleep(0.05)  # zaman damgası farkı için

            dest2 = save_raw_ilan(raw, base)
            mtime2 = (dest2 / "meta.json").stat().st_mtime

            assert mtime1 == mtime2, "İdempotency ihlali: dosya değişti."

    def test_meta_json_alanlari(self) -> None:
        """meta.json zorunlu alanları içermeli."""
        raw = self._make_raw_ilan()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest = save_raw_ilan(raw, base)
            meta = json.loads((dest / "meta.json").read_text(encoding="utf-8"))
            for field in ["kod", "detay_url", "pdf_sha256", "page_count", "scraped_at"]:
                assert field in meta, f"meta.json'da '{field}' eksik."

    def test_pdf_binary_kaydediliyor(self) -> None:
        """PDF binary olarak kaydedilmeli ve aynı byte'ları içermeli."""
        raw = self._make_raw_ilan()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest = save_raw_ilan(raw, base)
            saved_bytes = (dest / "ilan.pdf").read_bytes()
            assert saved_bytes == raw.pdf_bytes

    def test_load_raw_text_yoksa_none(self) -> None:
        """Kayıt yoksa load_raw_text None döndürmeli."""
        with tempfile.TemporaryDirectory() as tmp:
            result = load_raw_text("var_olmayan_kod", Path(tmp))
            assert result is None

    def test_farkli_kodlar_farkli_dizinler(self) -> None:
        """Farklı kodlar farklı dizinlere kaydedilmeli."""
        pdf = _load_fixture_pdf("ilan_1.pdf")
        text, pc, ocr = _extract_text(pdf)

        raw1 = RawIlan(
            "kod_aaa", "http://x", pdf, hashlib.sha256(pdf).hexdigest(), text, pc, ocr
        )
        raw2 = RawIlan(
            "kod_bbb", "http://y", pdf, hashlib.sha256(pdf).hexdigest(), text, pc, ocr
        )

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            d1 = save_raw_ilan(raw1, base)
            d2 = save_raw_ilan(raw2, base)
            assert d1 != d2, "Farklı kodlar aynı dizine kaydedildi."
