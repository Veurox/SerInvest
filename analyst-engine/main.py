"""
SerInvest Haber Analiz Motoru (Faz 0)
--------------------------------------
- Türkçe + İngilizce RSS haberleri çeker
- Başlığın yönünü açık kurallarla okur (ton.py — ölçülmüş, yapay zekâ modeli yok)
- BIST hisselerini, altın/gümüş/petrolü ve makro olayları tespit eder
- Yapılandırılmış mesajları RabbitMQ 'news.analyzed' kuyruğuna gönderir
"""

import pika
import json
import re
import time
import calendar
import datetime
import os
import socket
import feedparser
from pathlib import Path

import eslestir
import ton

# RabbitMQ kimlik bilgileri (04.09.2026 güvenlik sertleştirmesi).
# ÖNCEDEN OKUNMUYORDU: pika.ConnectionParameters'a credentials verilmediği için
# pika sessizce kendi varsayılanını (guest/guest) kullanıyordu. Yani compose'daki
# RABBITMQ_USER/RABBITMQ_PASSWORD süs niteliğindeydi — şifre değiştirilince
# TÜM Python servisleri ACCESS_REFUSED alıyordu. Artık gerçekten uygulanıyor.
_RMQ_USER = os.getenv("RABBITMQ_USER", "guest")
_RMQ_PASS = os.getenv("RABBITMQ_PASSWORD", "guest")
_RMQ_CRED = pika.PlainCredentials(_RMQ_USER, _RMQ_PASS)

# RSS feed'leri bazen takılı kalabilir — global timeout 20sn.
# (feedparser timeout argümanı kabul etmez; socket seviyesinden yakalıyoruz.)
socket.setdefaulttimeout(20)

# seen_guids restart sonrası sıfırlanmasın — kalıcı dosyaya kaydet
SEEN_GUIDS_FILE = Path("/app/seen_guids.json")

# ══════════════════════════════════════════════════════════════════════════════
#  Faz 3 (ml v4): OLAY TİPOLOJİSİ + YENİLİK SKORU
#  Ham sentiment zayıf sinyal ("Süper Loto → BULLISH +0.96" vakası). Meta-labeling
#  katmanı yapılandırılmış olay tipi + tekrar-haber cezasıyla beslenir.
# ══════════════════════════════════════════════════════════════════════════════

# Olay tipi → (regex deseni TR+EN, yön ipucu: +1 pozitif / -1 negatif / 0 nötr).
# Sıra ÖNEMLİ: ilk eşleşen kazanır (özgül → genel).
EVENT_PATTERNS: list[tuple[str, str, int]] = [
    ("TEMETTU",        r"temettü|kar payı|kâr payı|dividend", +1),
    ("GERI_ALIM",      r"geri alım|geri alim|pay geri|buyback|share repurchase", +1),
    ("BEDELLI",        r"bedelli|bedelsiz|sermaye artırım|sermaye artirim|rights issue", 0),
    ("KAR_ACIKLAMA",   r"net dönem kar|net donem kar|bilanço|bilanco|finansal sonuç|finansal sonuc|earnings|net profit|quarterly result", 0),
    ("SOZLESME",       r"ihale|sözleşme imza|sozlesme imza|anlaşma imza|anlasma imza|sipariş ald|siparis ald|contract award|new order", +1),
    ("YATIRIM",        r"yatırım karar|yatirim karar|kapasite art|yeni fabrika|tesis aç|tesis ac|üretim tesisi|uretim tesisi|new plant|capacity expansion", +1),
    ("YONETIM",        r"genel müdür|genel mudur|yönetim kurulu başkan|yonetim kurulu baskan|\bceo\b|istifa|atan(dı|di|ma)|resign|appoint", 0),
    ("CEZA_SORUSTURMA", r"soruşturma|sorusturma|spk ceza|rekabet kurumu|idari para ceza|dava aç|dava ac|mahkeme karar|investigation|lawsuit|\bfine[sd]?\b|penalty", -1),
    ("DERECELENDIRME", r"not artır|not artir|not indir|hedef fiyat|kredi notu|tavsiye yükselt|tavsiye yukselt|tavsiye düşür|tavsiye dusur|upgrade|downgrade|price target|\brating", 0),
    ("FAIZ_KARARI",    r"faiz karar|politika faizi|tcmb.*faiz|faiz.*tcmb|merkez bankası faiz|merkez bankasi faiz|fed.*(faiz|rate)|rate (decision|cut|hike)|interest rate", 0),
    ("ENFLASYON",      r"enflasyon|tüfe|tufe|üfe\b|ufe\b|inflation|cpi\b|ppi\b", 0),
    ("JEOPOLITIK",     r"savaş|savas|saldırı|saldiri|yaptırım|yaptirim|çatışma|catisma|füze|fuze|işgal|isgal|\bwar\b|attack|sanction|missile|invasion|conflict", -1),
    ("MAKRO_VERI",     r"büyüme veri|buyume veri|gsyh|işsizlik|issizlik|cari (açık|acik|denge)|pmi\b|sanayi üretim|sanayi uretim|gdp|unemployment|current account", 0),
]
# Desen de metin de katlanır: "İHALE" ile "ihale" aynı sayılsın (str.lower İ'yi bozar)
_EVENT_RE = [(name, re.compile(eslestir.katla(pat)), hint) for name, pat, hint in EVENT_PATTERNS]


def classify_event(text: str) -> str:
    """Haber metni → yapılandırılmış olay tipi. Eşleşme yoksa GENEL."""
    text = eslestir.katla(text)
    for name, rx, _hint in _EVENT_RE:
        if rx.search(text):
            return name
    return "GENEL"


class NoveltyTracker:
    """
    Son 72 saatin başlıklarına Jaccard token benzerliğiyle yenilik skoru:
    novelty = 1 − max_benzerlik. Aynı haberin 15 kaynaktaki tekrarı ≈ 0 alır.
    Restart'a dayanıklı (JSON persist) — Faz 1'deki seen_guids deseniyle aynı.
    """
    FILE = Path("/app/recent_heads.json")
    WINDOW_HOURS = 72
    MAX_ITEMS = 3000

    def __init__(self):
        self.items: list[dict] = []   # [{t: iso, tok: [..]}]
        try:
            if self.FILE.exists():
                self.items = json.loads(self.FILE.read_text(encoding="utf-8"))
        except Exception:
            self.items = []

    @staticmethod
    def _tokens(text: str) -> set:
        words = re.findall(r"[a-zçğıöşü0-9]{3,}", text.lower())
        return set(words)

    def _prune(self):
        cutoff = (datetime.datetime.utcnow()
                  - datetime.timedelta(hours=self.WINDOW_HOURS)).isoformat()
        self.items = [it for it in self.items if it.get("t", "") >= cutoff][-self.MAX_ITEMS:]

    def score_and_add(self, headline: str) -> float:
        """Yenilik skoru [0,1] hesaplar ve başlığı belleğe ekler."""
        toks = self._tokens(headline)
        if not toks:
            return 1.0
        max_sim = 0.0
        for it in self.items:
            prev = set(it.get("tok", []))
            if not prev:
                continue
            inter = len(toks & prev)
            if inter == 0:
                continue
            sim = inter / len(toks | prev)
            if sim > max_sim:
                max_sim = sim
                if max_sim > 0.95:
                    break
        self.items.append({"t": datetime.datetime.utcnow().isoformat(),
                           "tok": sorted(toks)[:40]})
        return round(1.0 - max_sim, 4)

    def save(self):
        try:
            self._prune()
            self.FILE.write_text(json.dumps(self.items, ensure_ascii=False),
                                 encoding="utf-8")
        except Exception as e:
            print(f"[novelty] kaydedilemedi: {e}")


NOVELTY = NoveltyTracker()

# ── BIST Ticker Sözlüğü ────────────────────────────────────────────────────────
RSS_FEEDS = {
    # ── Türkçe Genel Ekonomi ───────────────────────────────────────────────
    "AA Ekonomi":          "https://www.aa.com.tr/tr/rss/default?cat=ekonomi",
    "Bloomberg HT":        "https://www.bloomberght.com/rss",
    "Investing.com TR":    "https://tr.investing.com/rss/news_25.rss",

    # ── Türkçe BIST-Yoğun (denenmiş, çalışan kaynaklar) ──────────────────
    "TRT Haber Eko":       "https://www.trthaber.com/ekonomi_articles.rss",# 60 entry
    "Hürriyet Ekonomi":    "https://www.hurriyet.com.tr/rss/ekonomi",      # 100 entry
    "Milliyet Ekonomi":    "https://www.milliyet.com.tr/rss/rssNew/ekonomiRss.xml",
    "NTV Ekonomi":         "https://www.ntv.com.tr/ekonomi.rss",
    "CNN Türk Ekonomi":    "https://www.cnnturk.com/feed/rss/ekonomi/news",
    "Sabah Ekonomi":       "https://www.sabah.com.tr/rss/ekonomi.xml",
    "Para Analiz":         "https://www.paraanaliz.com/feed/",
    "Ekonomim":            "https://www.ekonomim.com/rss",
    "Bigpara":             "https://bigpara.hurriyet.com.tr/rss/",          # 30 entry, finans odaklı (KAP haberlerini içerir)
    "Haberturk Ekonomi":   "https://www.haberturk.com/rss/ekonomi.xml",    # 30 entry
    "Sozcu Ekonomi":       "https://www.sozcu.com.tr/rss/ekonomi.xml",     # 50 entry
    "Investing.com Hisse": "https://tr.investing.com/rss/news_356.rss",
    "Investing.com Tahvil":"https://tr.investing.com/rss/news_95.rss",

    # ── İngilizce Kaynaklar (makro/global bağlam) ────────────────────────
    "CNBC Economy":        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
    "CNBC Markets":        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839069",
    "Investing.com Comm":  "https://tr.investing.com/rss/news_11.rss",
    "MarketWatch":         "https://feeds.content.dowjones.io/public/rss/mw_realtimeheadlines",
    # NOT: Foreks (403), Dünya Gazetesi/Borsa (404), CNBC World, Bloomberg HT Borsa/Şirket,
    # Mynet, Finans Gündem — test edildi, çalışmıyor, çıkarıldı.
}

# Kaynak güven ağırlıkları — BIST haberi için Türkçe kaynaklar daha güvenilir
SOURCE_WEIGHTS = {
    # Genel TR ekonomi
    "AA Ekonomi":          1.30,
    "Bloomberg HT":        1.30,
    "Dünya Gazetesi":      1.20,
    "Investing.com TR":    1.10,
    # BIST-özel TR (en yüksek güven — direkt borsa/şirket odaklı)
    "Bloomberg HT Borsa":  1.40,
    "Bloomberg HT Şirket": 1.40,
    "Dünya Borsa":         1.35,
    "Dünya Şirketler":     1.35,
    "Investing.com Hisse": 1.25,
    "Investing.com Tahvil":1.10,
    "Mynet Finans":        1.20,
    "Para Analiz":         1.25,
    "Ekonomim":            1.20,
    "Bigpara":             1.30,   # Hürriyet finans alt sitesi, BIST haberleri ağırlıklı
    "Haberturk Ekonomi":   1.20,
    "Sozcu Ekonomi":       1.15,
    "TRT Haber Eko":       1.20,
    "Hürriyet Ekonomi":    1.15,
    "Milliyet Ekonomi":    1.10,
    "NTV Ekonomi":         1.10,
    "CNN Türk Ekonomi":    1.10,
    "Sabah Ekonomi":       1.10,
    # Global EN
    "CNBC Economy":        0.85,
    "CNBC Markets":        0.85,
    "Investing.com Comm":  0.95,  # Emtia için iyi
    "MarketWatch":         0.85,
}


# ── Anomali tetikleyici KALDIRILDI (18.10.2026) ──────────────────────────────
# Güçlü bir haberde Oracle'a "hemen analiz et" diyordu. Oracle artık yalnız
# KAPANMIŞ bardan tahmin üretiyor (bar kapısı, 16.09) ve model haber
# kullanmıyor: seans içindeki her tetikleme 50 hisse indirip hepsini
# reddediyordu. Kâğıt portföyün çıkışları zaten 30 dakikada bir kontrol
# ediliyor. Haber etkisi bir gün modele girerse doğru yer meta-model kapısı.


class NewsAnalyzer:
    def __init__(self):
        self.seen_guids: set[str] = self._load_seen_guids()
        print(f"Haber okuyucu hazır ({len(self.seen_guids)} bilinen GUID yüklendi)")

    @staticmethod
    def _load_seen_guids() -> set[str]:
        """Restart sonrası daha önce işlenen haberleri tekrar göndermemek için."""
        if SEEN_GUIDS_FILE.exists():
            try:
                return set(json.loads(SEEN_GUIDS_FILE.read_text(encoding="utf-8")))
            except Exception as e:
                print(f"  [seen_guids] yükleme hatası: {e}")
        return set()

    def _save_seen_guids(self) -> None:
        try:
            # Son ~3000 GUID yeterli — eski haberler RSS feed'inden zaten kaybolur
            recent = list(self.seen_guids)[-3000:]
            SEEN_GUIDS_FILE.write_text(json.dumps(recent, ensure_ascii=False))
        except Exception as e:
            print(f"  [seen_guids] kaydetme hatası: {e}")

    @staticmethod
    def _entry_published_utc(entry) -> str:
        """RSS entry'nin gerçek yayın zamanı (event_ts) — ISO 8601 UTC.

        Faz 1 (ml v4): eğitimde as-of join için haberin YAYIN zamanı gerekir;
        analiz zamanı ("timestamp" alanı) ingest_ts olarak ayrıca gönderilir.
        feedparser *_parsed alanları UTC struct_time döner. Yoksa şimdiki zaman.
        """
        now = datetime.datetime.now(datetime.timezone.utc)
        for attr in ("published_parsed", "updated_parsed"):
            st = entry.get(attr)
            if st:
                try:
                    ts = datetime.datetime.fromtimestamp(
                        calendar.timegm(st), tz=datetime.timezone.utc
                    )
                    # GELECEK TARİHLİ KAYIT KIRPILIR (08/2026 B1 denetimi).
                    # Bulgu: 30 günde 182 kayıtta (%2) published_at > ingest_at;
                    # tamamı tek kaynaktan (CNN Türk) ve fark tam 3 saate kadar
                    # çıkıyor — kaynak saat dilimi bilgisi olmayan bir pubDate
                    # veriyor, yerel saat (UTC+3) UTC sanılıyor.
                    #
                    # Neden kırpmak DOĞRU çözüm: noktasal-zamanlılığın kuralı
                    # "bir bilgiyi ALDIĞINDAN önce bilmiş sayılamazsın". Kaynak
                    # ne derse desin, o haberi şimdi öğrendik. Kırpmazsak eğitim
                    # verisinde 3 saatlik gizli geleceğe bakma sızıntısı olur.
                    return min(ts, now).isoformat()
                except Exception:
                    pass
        return now.isoformat()

    def fetch_and_analyze(self) -> list[dict]:
        messages = []
        print(f"\n[{datetime.datetime.now().strftime('%H:%M:%S')}] Haberler taranıyor...")

        for source_name, url in RSS_FEEDS.items():
            try:
                feed = feedparser.parse(url)
                # bozuk / boş feed sessizce atlansın (hata yağmuru olmasın)
                if not feed.entries:
                    continue
                # TR kaynaklar için 30, global için 15 entry al.
                # Şirket haberleri feed'in derin kısmında yer alıyor.
                is_tr_source = source_name in SOURCE_WEIGHTS and SOURCE_WEIGHTS[source_name] >= 1.10
                entry_limit = 30 if is_tr_source else 15
                for entry in feed.entries[:entry_limit]:
                    guid = entry.get("id", entry.get("link", ""))
                    if not guid or guid in self.seen_guids:
                        continue
                    self.seen_guids.add(guid)

                    title = getattr(entry, "title", "")
                    summary = getattr(entry, "summary", "")
                    full_text = f"{title}. {summary}"

                    entity, asset_type = eslestir.varlik(title, summary)
                    compound, sentiment_label = ton.puanla(title)
                    is_geopolitical = eslestir.jeopolitik(full_text)

                    # Kaynak güveni: BIST haberi için Türkçe kaynaklar 1.3×,
                    # global/CNBC kaynakları 0.7-0.85×. BIST dışı asset'ler için
                    # ağırlık 1.0 (uygulanmaz).
                    src_weight = SOURCE_WEIGHTS.get(source_name, 1.0)
                    if asset_type == "BIST":
                        weighted = max(-1.0, min(1.0, compound * src_weight))
                    else:
                        weighted = compound  # commodity/macro için kaynak filtrelemesi yok

                    print(f"  [{source_name}] {title[:55]}... → {entity} | {sentiment_label} ({compound:+.2f} → {weighted:+.2f})")

                    messages.append({
                        "source": source_name,
                        "headline": title,
                        "summary": summary[:600],
                        "url": entry.get("link", ""),
                        "entity": entity,
                        "asset_type": asset_type,
                        "sentiment_score": round(weighted, 4),
                        "sentiment_raw":   round(compound, 4),  # kaynak ağırlığı uygulanmamış puan
                        "source_weight":   round(src_weight, 2),
                        "sentiment_label": sentiment_label,
                        "is_geopolitical": is_geopolitical,
                        "timestamp": datetime.datetime.utcnow().isoformat(),
                        # ── Faz 1 (ml v4): point-in-time haber deposu alanları ──
                        "guid": guid[:512],                       # dedupe anahtarı
                        "published_at": self._entry_published_utc(entry),  # event_ts
                        "lang": "tr" if is_tr_source else "en",
                        # ── Faz 3 (ml v4): olay tipolojisi + yenilik ──
                        "event_type": classify_event(full_text),
                        "novelty": NOVELTY.score_and_add(title),
                    })
            except Exception as e:
                print(f"  HATA [{source_name}]: {e}")

        # Eski GUID'leri temizle (bellek sızıntısını önle)
        if len(self.seen_guids) > 5000:
            self.seen_guids = set(list(self.seen_guids)[-2000:])

        # Her döngünün sonunda diske kaydet — restart sonrası dedupe korunur
        self._save_seen_guids()
        NOVELTY.save()   # Faz 3: yenilik belleği de kalıcı

        return messages


# ── KAP (Kamuyu Aydınlatma Platformu) Bildirim Çekici ────────────────────────
# KAP sitesi tamamen client-side rendering yapıyor — doğrudan HTTP ile
# API çağrıları WAF tarafından bloklanıyor. Playwright headless Chromium
# gerçek bir browser gibi sayfayı render edip DOM'dan veriyi çekiyor.
#
# Bildirim tipleri → sentiment yönü:
#   BULLISH: kar/temettü açıklaması, sözleşme, kapasite artışı, rekor satış
#   BEARISH: zarar, uyarı, soruşturma, ortaklık sona erme, üretim durması
#   NEUTRAL: rutin KAP bildirimleri (yönetim değişikliği, genel kurul daveti vb.)

import threading as _threading
import asyncio   as _asyncio

# KAP bildirim türü → (yön_katkısı, ağırlık)
_KAP_TYPE_SIGNALS: dict[str, tuple[float, float]] = {
    # Güçlü pozitif
    "temettü":               (+0.35, 1.5),
    "kar dağıtım":           (+0.35, 1.5),
    "kâr dağıtım":           (+0.35, 1.5),
    "olağanüstü temettü":    (+0.40, 1.6),
    "yeni sözleşme":         (+0.25, 1.3),
    "kapasite artış":        (+0.20, 1.2),
    "rekor":                 (+0.30, 1.4),
    "ihracat artış":         (+0.20, 1.2),
    "sermaye artırım":       (+0.15, 1.1),
    "bedelsiz hisse":        (+0.20, 1.2),
    "kar açıklama":          (+0.25, 1.3),
    "kâr açıklama":          (+0.25, 1.3),
    "büyüme":                (+0.15, 1.1),
    "ihale kazandı":         (+0.25, 1.3),
    # Güçlü negatif
    "zarar":                 (-0.35, 1.5),
    "soruşturma":            (-0.30, 1.4),
    "dava":                  (-0.20, 1.2),
    "uyarı":                 (-0.15, 1.1),
    "görevden":              (-0.20, 1.2),
    "ortaklıktan çıkma":     (-0.20, 1.2),
    "iflas":                 (-0.45, 1.8),
    "üretim dur":            (-0.25, 1.3),
    "faaliyet dur":          (-0.25, 1.3),
    "sözleşme sona":         (-0.20, 1.2),
    "ceza":                  (-0.25, 1.3),
    "borç yapılandırma":     (-0.20, 1.2),
    # Finansal rapor — kendi başına nötr, içerik önemli
    "finansal rapor":        (0.0,   1.0),
    "bilanço":               (0.0,   1.0),
    "çeyrek":                (0.0,   1.0),
    "yıllık rapor":          (0.0,   1.0),
}

# KAP şirket adı → BIST kodu eşleşmesi (sayfa HTML'inden dinamik olarak dolduruluyor)
_KAP_NAME_TO_TICKER: dict[str, str] = {}
_KAP_NAME_MAP_LOCK  = _threading.Lock()

# BIST kodu → KAP şirket adı (ters yönlü arama için)
_KAP_TICKER_MAP_BUILT = False


def _build_kap_name_map(html: str) -> None:
    """
    KAP ana sayfasının HTML'inden şirket adı → BIST ticker eşleşmesini çıkarır.
    Escape edilmiş JSON içinde (\\"stockCode\\":\\"THYAO\\"...\\"kapMemberTitle\\":\\"...\\"
    formatındaki veriyi parse eder.
    """
    global _KAP_TICKER_MAP_BUILT
    import re as _re

    # Örnek: \"stockCode\":\"THYAO\"...\"kapMemberTitle\":\"TÜRK HAVA YOLLARI A.O.\"
    # HTML'de tırnak işaretleri \\\" olarak escape edilmiş
    pairs = _re.findall(
        r'kapMemberTitle\\\":\\\"([^\\]+)\\\".*?stockCode\\\":\\\"([A-Z]{3,8})\\\"',
        html
    )
    if not pairs:
        # Ters sırayla dene
        pairs_rev = _re.findall(
            r'stockCode\\\":\\\"([A-Z]{3,8})\\\".*?kapMemberTitle\\\":\\\"([^\\]+)\\\"',
            html
        )
        pairs = [(title, code) for code, title in pairs_rev]

    with _KAP_NAME_MAP_LOCK:
        for title, code in pairs:
            key = title.lower().strip()
            _KAP_NAME_TO_TICKER[key] = code
            # Kısaltılmış adlar da ekle (A.Ş., A.O., vb. temizlenmiş)
            short = _re.sub(r'\s+(a\.?[şso]\.?|a\.?a\.?|ltd\.?|tic\.?|san\.?|ve?)\s*$', '', key, flags=_re.I).strip()
            if short != key and len(short) > 3:
                _KAP_NAME_TO_TICKER[short] = code

    _KAP_TICKER_MAP_BUILT = bool(pairs)
    if pairs:
        print(f"  [KAP] {len(pairs)} şirket adı→ticker eşleşmesi yüklendi")


def _kap_name_to_ticker(company_name: str) -> str | None:
    """
    KAP'taki şirket adından BIST ticker'ını döndürür.
    Önce tam eşleşme, sonra kısmi/prefix eşleşme dener.
    """
    name_low = company_name.lower().strip()
    with _KAP_NAME_MAP_LOCK:
        # 1. Tam eşleşme
        if name_low in _KAP_NAME_TO_TICKER:
            return _KAP_NAME_TO_TICKER[name_low]
        # 2. Prefix eşleşme (ör. "TAV Havalimanları" → "tav havalimanları holdıng a.ş.")
        for key, ticker in _KAP_NAME_TO_TICKER.items():
            if key.startswith(name_low) or name_low.startswith(key[:min(len(key), 8)]):
                return ticker
    # 3. Fallback: BIST_KEYWORDS sözlüğüne bak
    for kw, ticker in BIST_KEYWORDS.items():
        if kw in name_low:
            return ticker
    return None


class KAPFetcher:
    """
    Playwright Chromium ile KAP bildirim-sorgu sayfasını render eder,
    son bildirimleri çeker ve RabbitMQ'ya göndermek üzere hazırlar.
    Her 30 dakikada bir arka plan thread'inde çalışır.
    """
    CYCLE_MINUTES = 30
    # KAP ana sayfası — "Son Bildirimler" bölümü daha hızlı render olur ve
    # `/tr/Bildirim/{id}` linkleri server-side gelir. `/tr/bildirim-sorgu` ise
    # tamamen client-side React; içerik sadece kullanıcı arama yapınca yüklenir.
    KAP_URL = "https://www.kap.org.tr/tr/"

    def __init__(self, analyzer: "NewsAnalyzer"):
        self.analyzer   = analyzer
        self.seen_ids: set[str] = set()
        self._map_built = False
        print("  [KAP] Playwright KAP çekici hazır (30 dk'da bir çalışır)")

    def _kap_type_boost(self, subject: str, disc_type: str) -> tuple[float, float]:
        """
        Bildirim konusu ve türüne göre sentiment yönü ve kaynak ağırlığı döndürür.
        KAP bildirimleri RSS haberlerinden daha güvenilir (resmi açıklama) → ağırlık ≥ 1.4
        """
        combined = (subject + " " + disc_type).lower()
        boost   = 0.0
        weight  = 1.40   # KAP default: 1.4× (resmi kaynak)

        for kw, (b, w) in _KAP_TYPE_SIGNALS.items():
            if kw in combined:
                boost  += b
                weight  = max(weight, w * 1.2)  # KAP bonus × 1.2

        return round(max(-0.5, min(0.5, boost)), 3), round(min(2.0, weight), 2)

    async def _fetch_async(self) -> list[dict]:
        """
        Playwright ile KAP sayfasını render et ve bildirimleri çek.

        Strateji (sıraya göre denenir):
        1) Network interception — sayfa AJAX/fetch ile JSON çekiyorsa onu yakala.
           KAP'ın iç API yanıtı şirket+tür+tarih içerir; en sağlam yöntem.
        2) DOM tabanlı — sayfada `/tr/Bildirim/{id}` linklerini ve etrafındaki
           text'i parse et. CSS class'ları değişse bile linkler aynı kalır.
        3) Fallback: tablo selektörleri (eski yöntem).

        Audit 04/2026: Eski selektörler (`table tbody tr`) artık 0 sonuç döndürüyordu.
        KAP'ın React arayüzü <table> yerine flex/grid div'leri kullanıyor.
        """
        from playwright.async_api import async_playwright
        import re as _re

        items: list[dict] = []
        captured_json: list = []   # Network'ten yakalanan API yanıtları

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage",
                      "--disable-gpu", "--disable-software-rasterizer"],
            )
            ctx = await browser.new_context(
                locale="tr-TR",
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/122.0.0.0 Safari/537.36"
                ),
            )
            page = await ctx.new_page()

            # ── Strateji 1: Network response interception ────────────────────
            async def _on_response(resp):
                try:
                    url = resp.url.lower()
                    ctype = (resp.headers.get("content-type") or "").lower()
                    if "json" not in ctype:
                        return
                    if not any(k in url for k in ("disclosure", "bildirim", "memberlatest", "kap")):
                        return
                    data = await resp.json()
                    captured_json.append(data)
                except Exception:
                    pass

            page.on("response", lambda r: _asyncio.create_task(_on_response(r)))

            try:
                print("  [KAP] Sayfa yükleniyor...")
                # `networkidle` bazen KAP'ta hiç gerçekleşmiyor (WebSocket/heartbeat).
                # `domcontentloaded` daha güvenilir; içeriği sonradan ek timeout ile bekliyoruz.
                try:
                    await page.goto(self.KAP_URL, wait_until="domcontentloaded", timeout=30000)
                except Exception as ge:
                    print(f"  [KAP] goto uyarısı (devam ediyor): {ge}")

                # Şirket adı-ticker eşleşmesini bir kez yükle
                if not self._map_built:
                    html = await page.content()
                    _build_kap_name_map(html)
                    self._map_built = _KAP_TICKER_MAP_BUILT

                # JS render + AJAX için ek bekleme (5 sn yeterli olmalı)
                await page.wait_for_timeout(5000)

                # ── Strateji 1: Yakalanan JSON yanıtlarını parse et ──────────
                for batch in captured_json:
                    rows = batch if isinstance(batch, list) else (
                        batch.get("disclosures") or batch.get("data") or batch.get("results") or []
                        if isinstance(batch, dict) else []
                    )
                    for row in rows[:80] if isinstance(rows, list) else []:
                        if not isinstance(row, dict):
                            continue
                        # KAP API'sinin yaygın alan adları (varyasyonları dene)
                        company = (row.get("kapMemberTitle") or row.get("memberName")
                                   or row.get("companyName") or row.get("title") or "")
                        subject = (row.get("subject") or row.get("disclosureSubject")
                                   or row.get("summary") or "")
                        dtype   = (row.get("disclosureClass") or row.get("type")
                                   or row.get("category") or "")
                        date    = (row.get("publishDate") or row.get("disclosureDate")
                                   or row.get("date") or "")

                        if not company:
                            continue
                        if not (subject or dtype):
                            continue

                        disc_id = f"kap_{company}_{date}_{subject[:30]}"
                        if disc_id in self.seen_ids:
                            continue
                        self.seen_ids.add(disc_id)

                        ticker = _kap_name_to_ticker(company)
                        if not ticker:
                            continue

                        items.append({
                            "company": company, "ticker": ticker,
                            "subject": subject, "type": dtype, "date": str(date)[:19],
                        })

                if items:
                    print(f"  [KAP] ✓ Network interception ile {len(items)} bildirim yakalandı.")
                    return items

                # ── Strateji 2: DOM'da Bildirim linklerini ara ───────────────
                # Her bildirim sayfasında /tr/Bildirim/{ID} formatında bir link bulunur.
                from bs4 import BeautifulSoup
                html = await page.content()
                soup = BeautifulSoup(html, "html.parser")

                bildirim_links = soup.find_all("a", href=_re.compile(r"/tr/Bildirim/\d+"))
                print(f"  [KAP] DOM'da {len(bildirim_links)} bildirim linki bulundu")

                for link in bildirim_links[:60]:
                    # Link metni genelde "Şirket - Konu" veya benzer formatta
                    link_text = link.get_text(" ", strip=True)
                    if not link_text or len(link_text) < 5:
                        continue

                    # Üst container'ları kontrol et — şirket adı ve tarih genelde
                    # link'in kardeş veya parent div'lerinde olur
                    parent = link.find_parent(["div", "tr", "li"])
                    surrounding = parent.get_text(" | ", strip=True)[:300] if parent else link_text

                    # Şirket adı tespiti — link metni genelde "ŞİRKET BAŞLIK" başlar
                    # Önce surroundingdan bilinen şirket adını ara
                    company = ""
                    for nm in list(_KAP_NAME_TO_TICKER.keys())[:200]:  # ilk 200 ile hızlı match
                        if nm in surrounding:
                            company = nm
                            break
                    # Bulamadıysa, yine de işaretli ticker'ı bul
                    ticker = _kap_name_to_ticker(company) if company else _kap_name_to_ticker(link_text)
                    if not ticker:
                        # Yaygın olmayan şirketler atlanır
                        continue

                    # Tarih tespiti
                    date_match = _re.search(r"(\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})", surrounding)
                    date_val = date_match.group(1) if date_match else ""

                    subject = link_text[:200]
                    disc_id = f"kap_{ticker}_{date_val}_{subject[:30]}"
                    if disc_id in self.seen_ids:
                        continue
                    self.seen_ids.add(disc_id)

                    items.append({
                        "company": company or ticker,
                        "ticker":  ticker,
                        "subject": subject,
                        "type":    "",
                        "date":    date_val,
                    })

                if items:
                    print(f"  [KAP] ✓ DOM link parse ile {len(items)} bildirim yakalandı.")
                    return items

                # ── Strateji 3: Tablolar (eski yöntem, fallback) ─────────────
                tables = soup.find_all("table")
                if tables:
                    print(f"  [KAP] Fallback: {len(tables)} tablo deneniyor")
                    for table in tables:
                        for row in table.find_all("tr")[1:51]:
                            cells = row.find_all(["td", "th"])
                            if len(cells) < 3:
                                continue
                            cell_texts = [c.get_text(strip=True) for c in cells]
                            # İlk hücre şirket varsayımı
                            company_val = cell_texts[0]
                            subject_val = cell_texts[1] if len(cell_texts) > 1 else ""
                            ticker = _kap_name_to_ticker(company_val)
                            if not ticker or not subject_val:
                                continue
                            disc_id = f"kap_{ticker}_{subject_val[:30]}"
                            if disc_id in self.seen_ids:
                                continue
                            self.seen_ids.add(disc_id)
                            items.append({
                                "company": company_val, "ticker": ticker,
                                "subject": subject_val,
                                "type": cell_texts[2] if len(cell_texts) > 2 else "",
                                "date": "",
                            })

                if not items:
                    print("  [KAP] ✗ Hiçbir strateji bildirim üretmedi (KAP yapısı değişmiş olabilir).")

            except Exception as e:
                print(f"  [KAP] Render hatası: {e}")
            finally:
                await browser.close()

        return items

    def fetch(self) -> list[dict]:
        """Senkron wrapper — ana thread'den çağrılabilir."""
        try:
            loop = _asyncio.new_event_loop()
            _asyncio.set_event_loop(loop)
            return loop.run_until_complete(self._fetch_async())
        except Exception as e:
            print(f"  [KAP] fetch() hatası: {e}")
            return []
        finally:
            try:
                loop.close()
            except Exception:
                pass

    def process_disclosures(self, disclosures: list[dict]) -> list[dict]:
        """
        KAP bildirimlerini sentiment pipeline'a dönüştürür.
        KAP = resmi açıklama → kaynak ağırlığı 1.4-2.0× (RSS'ten çok daha güvenilir).
        """
        messages = []
        for d in disclosures:
            subject  = d.get("subject", "")
            dtype    = d.get("type", "")
            ticker   = d.get("ticker", "")
            company  = d.get("company", "")

            # Bildirim türü boost (temettü, zarar, sözleşme vb.)
            type_boost, src_weight = self._kap_type_boost(subject, dtype)

            full_text = f"{company} - {subject}. {dtype}"
            compound, sentiment_label = ton.puanla(subject)

            # Type boost ekle
            compound = round(max(-1.0, min(1.0, compound + type_boost)), 4)
            if compound > 0.15:
                sentiment_label = "BULLISH"
            elif compound < -0.15:
                sentiment_label = "BEARISH"
            else:
                sentiment_label = "NEUTRAL"

            weighted = round(max(-1.0, min(1.0, compound * src_weight)), 4)

            print(f"  [KAP] {ticker} | {subject[:50]}... → {sentiment_label} ({compound:+.2f} → {weighted:+.2f})")

            messages.append({
                "source":           "KAP Bildirimleri",
                "headline":         f"[KAP] {company}: {subject}",
                "summary":          f"Bildirim türü: {dtype}. {subject}",
                "url":              KAPFetcher.KAP_URL,
                "entity":           ticker,
                "asset_type":       "BIST",
                "sentiment_score":  weighted,
                "sentiment_raw":    compound,
                "source_weight":    src_weight,
                "sentiment_label":  sentiment_label,
                "is_geopolitical":  False,
                "timestamp":        datetime.datetime.utcnow().isoformat(),
                # ── Faz 1 (ml v4): KAP scrape anlık olduğundan event_ts ≈ şimdi ──
                "guid":             f"kap:{ticker}:{subject}"[:512],
                "published_at":     datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "lang":             "tr",
                # ── Faz 3 (ml v4): olay tipolojisi + yenilik ──
                "event_type":       classify_event(full_text),
                "novelty":          NOVELTY.score_and_add(f"{company} {subject}"),
            })

        return messages


def connect_rabbitmq() -> pika.BlockingConnection:
    host = os.environ.get("RABBITMQ_HOST", "localhost")
    for attempt in range(15):
        try:
            # heartbeat=0: feedparser veya transformer model ağır olabilir;
            # kopma kontrolünü _ensure_connection() ile yapıyoruz.
            conn = pika.BlockingConnection(
                pika.ConnectionParameters(host=host, heartbeat=0, blocked_connection_timeout=300,
                                          credentials=_RMQ_CRED)
            )
            print(f"RabbitMQ bağlantısı kuruldu: {host}")
            return conn
        except Exception as e:
            print(f"RabbitMQ bekleniyor ({attempt + 1}/15): {e}")
            time.sleep(5)
    raise RuntimeError("RabbitMQ'ya bağlanılamadı")


# Global tutucular — uzun döngülerde bağlantı kopması olursa yeniden kurulur
_CONN: pika.BlockingConnection | None = None
_CHANNEL = None


def _ensure_connection() -> bool:
    """RabbitMQ bağlantısı kapanmışsa yeniden kurar."""
    global _CONN, _CHANNEL
    try:
        if _CONN is not None and _CONN.is_open and _CHANNEL is not None and _CHANNEL.is_open:
            return True
    except Exception:
        pass

    print("[RabbitMQ] Bağlantı kapalı, yeniden kuruluyor...")
    try:
        if _CONN is not None:
            try:
                _CONN.close()
            except Exception:
                pass
        _CONN = connect_rabbitmq()
        _CHANNEL = _CONN.channel()
        _CHANNEL.queue_declare(queue="news.analyzed", durable=True)
        print("[RabbitMQ] ✓ Yeniden bağlanıldı.")
        return True
    except Exception as e:
        print(f"[RabbitMQ] Yeniden bağlanma başarısız: {e}")
        _CHANNEL = None
        return False


def _publish_items(items: list[dict]) -> int:
    """Verilen item listesini RabbitMQ'ya gönderir, gönderilen sayıyı döner."""
    published = 0
    for item in items:
        if not _ensure_connection():
            print("  Yayımlama atlandı: RabbitMQ bağlantısı yok")
            break
        _CHANNEL.basic_publish(
            exchange="",
            routing_key="news.analyzed",
            body=json.dumps(item, ensure_ascii=False),
            properties=pika.BasicProperties(
                delivery_mode=2,
                content_type="application/json",
            ),
        )
        published += 1
    return published


def main():
    print("SerInvest Haber Analiz Motoru başlatılıyor...")
    # Docker ağ DNS'inin tamamen hazırlanması için kısa bekleme
    time.sleep(8)
    if not _ensure_connection():
        raise RuntimeError("İlk RabbitMQ bağlantısı kurulamadı")

    analyzer = NewsAnalyzer()
    kap_fetcher = KAPFetcher(analyzer)

    # ── KAP Arka Plan Döngüsü (her 30 dakikada bir) ───────────────────────────
    def kap_loop():
        # İlk çalışmayı RSS'in ilk taramasından sonraya ertele
        time.sleep(30)
        while True:
            try:
                print("[KAP] Bildirim taraması başlıyor...")
                disclosures = kap_fetcher.fetch()
                if disclosures:
                    messages = kap_fetcher.process_disclosures(disclosures)
                    published = _publish_items(messages)
                    print(f"[KAP] {published}/{len(messages)} bildirim kuyruğa gönderildi.")
                else:
                    print("[KAP] Yeni bildirim bulunamadı.")
            except Exception as e:
                print(f"[KAP] Döngü hatası: {e}")
            time.sleep(KAPFetcher.CYCLE_MINUTES * 60)

    kap_thread = _threading.Thread(target=kap_loop, daemon=True, name="kap-fetcher")
    kap_thread.start()
    print(f"[KAP] Arka plan iş parçacığı başlatıldı (her {KAPFetcher.CYCLE_MINUTES} dakikada bir).")

    # ── Ana RSS Döngüsü ────────────────────────────────────────────────────────
    try:
        while True:
            news_list = analyzer.fetch_and_analyze()
            published = _publish_items(news_list)
            print(f"  {published}/{len(news_list)} haber kuyruğa gönderildi.")
            print("Bir sonraki tarama 3 dakika sonra...")
            time.sleep(180)
    except KeyboardInterrupt:
        print("Durduruluyor...")
    finally:
        try:
            if _CONN is not None:
                _CONN.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
