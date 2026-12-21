"""
SerInvest — Piyasa Yorumu Motoru (kural-bazlı yerel sentez)
============================================================
Dört gerçek sinyal kaynağını gerekçeli Türkçe piyasa yorumuna dönüştürür:
  1. REJİM      — XU100 vs EMA200 (ml_live.market_regime) + endeks momentumu
  2. GENİŞLİK   — kaç hisse artıda/ekside (önceki kapanışa göre) + RSI dağılımı
  3. HACİM      — XU100 hacmi bugün vs 20 günlük ortalama (yfinance)
  4. HABER      — borsa haberlerinin tonu (/signals/tone) + şirket olayları.
                  Yalnız ANLATILIR; görünümün yönüne puan KATMAZ (21.12.2026:
                  87 işlem gününde ertesi gün getirisiyle ilişkisi 0,07)
  + AI          — modelin kalibre AL sinyalleri özeti

Harici LLM YOK — deterministik kural + şablon sentezi (proje ilkesi).
Çıktı JSON: headline + paragraphs[{topic,text}] + stance{direction,confidence}
+ drivers/risks + disclaimer. 15 dk modül-içi cache (?refresh=1 ile bypass).

NOT: Bu bölüm otomatik piyasa DEĞERLENDİRMESİDİR, yatırım tavsiyesi değildir —
çıktının kendisi de bu uyarıyı taşır.
"""
import datetime
import threading

import yfinance as yf

import bicim
import infra

# ── Cache ────────────────────────────────────────────────────────────────────
_CACHE: dict = {"ts": None, "payload": None}
_CACHE_TTL_MIN = 15
_LOCK = threading.Lock()



# ═════════════════════════════════════════════════════════════════════════════
#  VERİ TOPLAMA
# ═════════════════════════════════════════════════════════════════════════════

def _breadth(assets: list) -> dict:
    """Genişlik: önceki kapanışa göre artıda/ekside hisse oranı + RSI aşırılıkları."""
    bist = [a for a in assets if a.get("assetType") == "BIST"
            and a.get("close") is not None and a.get("prevClose")]
    up = sum(1 for a in bist if a["close"] > a["prevClose"])
    down = sum(1 for a in bist if a["close"] < a["prevClose"])
    rsis = [a["rsi"] for a in bist if a.get("rsi") is not None]
    oversold = sum(1 for r in rsis if r < 30)
    overbought = sum(1 for r in rsis if r > 70)
    return {
        "n": len(bist), "up": up, "down": down,
        "up_pct": round(100 * up / len(bist)) if bist else 0,
        "oversold": oversold, "overbought": overbought,
        "avg_rsi": round(sum(rsis) / len(rsis), 1) if rsis else None,
    }


def _volume_context() -> dict:
    """XU100 hacmi: son işlem günü vs önceki 20 günün ortalaması."""
    out = {"ok": False}
    try:
        df = yf.download("XU100.IS", period="3mo", interval="1d",
                         auto_adjust=True, progress=False, threads=False)
        if df is None or len(df) < 25:
            return out
        vol = df["Volume"].squeeze().dropna()
        vol = vol[vol > 0]
        if len(vol) < 21:
            return out
        today, base = float(vol.iloc[-1]), float(vol.iloc[-21:-1].mean())
        close = df["Close"].squeeze().dropna()
        out.update(ok=True,
                   ratio=round(today / base, 2) if base else None,
                   chg_5d=round(100 * (float(close.iloc[-1]) / float(close.iloc[-6]) - 1), 2)
                          if len(close) >= 6 else None)
    except Exception as e:
        print(f"[commentary] hacim verisi alınamadı: {e}")
    return out


def _news_context() -> dict:
    """Borsa haberlerinin tonu (TEK KAYNAK: /signals/tone) + şirket olayları."""
    ton = infra.api_get("/api/signals/tone?hours=48") or {}
    rows = infra.api_get("/api/signals/aggregate?hours=48") or []
    # "Şirket olayı" yalnız şirket haberinden sayılır; savaş haberi şirket olayı değildir.
    sirket = [r for r in rows if r.get("assetType") == "BIST"]
    return {
        "ton": ton,
        "geo": sum(int(r.get("geoCount") or 0) for r in rows),
        "pos_events": sum(int(r.get("positiveEvents") or 0) for r in sirket),
        "neg_events": sum(int(r.get("negativeEvents") or 0) for r in sirket),
    }


def _ai_context(oracle_rows: list) -> dict:
    """Modelin güncel duruşu: sembol başına en yeni analiz → AL özeti."""
    latest: dict = {}
    for o in oracle_rows or []:
        s = o.get("symbol")
        if s and (s not in latest or (o.get("analyzedAt") or "") > (latest[s].get("analyzedAt") or "")):
            latest[s] = o
    buys = [o for o in latest.values() if "ALIM" in (o.get("recommendation") or "")]
    buys.sort(key=lambda o: -(o.get("confidence") or 0))
    return {
        "n": len(latest), "buys": len(buys),
        "buy_pct": round(100 * len(buys) / len(latest)) if latest else 0,
        "avg_conf": round(100 * sum(o.get("confidence") or 0 for o in buys) / len(buys)) if buys else None,
        "top": [o["symbol"] for o in buys[:3]],
    }


# ═════════════════════════════════════════════════════════════════════════════
#  SENTEZ (kural + şablon)
# ═════════════════════════════════════════════════════════════════════════════

def _haber_metni(news: dict) -> str:
    ton = news.get("ton") or {}
    n = int(ton.get("toplam") or 0)
    if not n:
        return "Son 48 saatte borsayla ilgili haber yok."
    metin = (f"Son 48 saatte borsa ve şirketlerle ilgili {n} haber çıktı: {ton.get('olumlu', 0)} olumlu, "
             f"{ton.get('olumsuz', 0)} olumsuz, {ton.get('yansiz', 0)} yansız")
    metin += f" (genel ton: {ton['etiket'].lower()}, {ton['puan']}/100). " if ton.get("puan") is not None else ". "
    if news.get("pos_events") or news.get("neg_events"):
        metin += (f"Şirketlerden {news['pos_events']} temettü/geri alım/sözleşme/yatırım haberi, "
                  f"{news['neg_events']} ceza/soruşturma haberi var. ")
    if news.get("geo"):
        metin += f"Savaş ve yaptırım konulu {news['geo']} başlık geçti. "
    return metin + "Haberlerin tonu fiyatın yönünü göstermez; görünüm hesabına katılmaz."


def _compose(regime: dict, br: dict, volc: dict, news: dict, ai: dict) -> dict:
    drivers, risks, paragraphs = [], [], []

    # ── Duruş skoru: her kaynak −2..+2 katkı ──────────────────────────────────
    score = 0.0

    # 1) Rejim + endeks momentumu
    risk_on = regime.get("regime") == "RISK_ON"
    if regime.get("regime") == "RISK_ON":
        score += 1.5
        drivers.append("XU100, 200 günlük ortalamasının üzerinde (rejim: RISK-ON)")
    elif regime.get("regime") == "RISK_OFF":
        score -= 2.0
        risks.append("XU100, 200 günlük ortalamasının altında — düşen piyasa rejimi")
    chg5 = volc.get("chg_5d")
    if chg5 is not None:
        if chg5 > 1.5: score += 0.5
        elif chg5 < -1.5: score -= 0.5
    reg_txt = (
        f"Endeks tarafında {regime.get('detail', 'rejim verisi yok')}. "
        + (f"Son 5 işlem gününde XU100 {bicim.yuzde(abs(chg5), 1)} {'yükseldi' if chg5 >= 0 else 'geriledi'}. " if chg5 is not None else "")
        + ("Trend filtresi yeni alımlara izin veriyor." if risk_on
           else "Trend filtresi devrede: model düşen piyasada yeni alım açmaz, mevcut pozisyonlar bariyerle yönetilir."
           if regime.get("regime") == "RISK_OFF" else "")
    )
    paragraphs.append({"topic": "Piyasa Yönü & Rejim", "text": reg_txt.strip()})

    # 2) Genişlik + hacim
    upp = br["up_pct"]
    if upp >= 60: score += 1.0; drivers.append(f"Genişlik pozitif: hisselerin %{upp}'i günü artıda geçiriyor")
    elif upp <= 40: score -= 1.0; risks.append(f"Genişlik zayıf: hisselerin yalnızca %{upp}'i artıda")
    vr = volc.get("ratio")
    vol_txt = ""
    if vr is not None:
        if vr >= 1.3:
            vol_txt = f"Endeks hacmi 20 günlük ortalamasının %{round((vr-1)*100)} üzerinde — hareketin arkasında katılım var."
            score += 0.5 if upp >= 50 else -0.5
            (drivers if upp >= 50 else risks).append("Yüksek hacim mevcut yönü teyit ediyor")
        elif vr <= 0.7:
            vol_txt = f"Endeks hacmi ortalamanın %{round((1-vr)*100)} altında — katılım zayıf, hareketlerin kalıcılığı şüpheli."
            risks.append("Düşük hacim: sinyallerin teyidi zayıf")
        else:
            vol_txt = "Endeks hacmi 20 günlük ortalamasına yakın seyrediyor."
    ext = ""
    if br["oversold"] >= max(3, br["n"] // 10):
        ext = f" {br['oversold']} hisse aşırı satım bölgesinde (RSI<30) — tepki alımı potansiyeli izlenebilir."
    elif br["overbought"] >= max(3, br["n"] // 10):
        ext = f" {br['overbought']} hisse aşırı alım bölgesinde (RSI>70) — kâr satışı riski artıyor."
    paragraphs.append({
        "topic": "Genişlik & Hacim",
        "text": f"Takip edilen {br['n']} hissenin {br['up']}'i artıda, {br['down']}'i ekside "
                f"(ortalama RSI {br['avg_rsi']}). {vol_txt}{ext}".strip(),
    })

    # 3) Haberler — anlatılır, görünümün yönüne PUAN KATMAZ (bkz. modül başlığı).
    #    Eskiden jeopolitik sayacı 98 günün 80'inde −0,7 yazıyordu: "faiz",
    #    "enflasyon", "merkez" geçen her haber jeopolitik sayılıyordu.
    paragraphs.append({"topic": "Haberler", "text": _haber_metni(news)})

    # 4) Modelin duruşu
    ai_txt = ""
    if ai["n"]:
        ai_txt = (f"Model {ai['n']} sembolün {ai['buys']}'inde (%{ai['buy_pct']}) alım sinyali taşıyor"
                  + (f"; kalibre ortalama güven %{ai['avg_conf']}" if ai["avg_conf"] else "") + ". ")
        if ai["top"]:
            ai_txt += f"En yüksek güvenli adaylar: {', '.join(ai['top'])}. "
        if ai["buy_pct"] >= 60:
            ai_txt += "Sinyal genişliği yüksek — teknik tablo evrenin genelinde benzer yönlü."
            score += 0.5
        elif ai["buy_pct"] <= 15:
            ai_txt += "Model büyük ölçüde kenarda (NÖTR) bekliyor."
    paragraphs.append({"topic": "Modelin Duruşu", "text": ai_txt.strip() or "Model analizi bekleniyor."})

    # ── Duruş → yön + güven ───────────────────────────────────────────────────
    if score >= 1.5: direction, dir_txt = "YUKARI", "yukarı yönlü"
    elif score <= -1.5: direction, dir_txt = "AŞAĞI", "aşağı yönlü"
    else: direction, dir_txt = "YATAY", "yatay/kararsız"
    confidence = "yüksek" if abs(score) >= 3 else "orta" if abs(score) >= 1.5 else "düşük"

    headline = (
        f"Kısa vadeli görünüm {dir_txt} ({confidence} güven): "
        + (drivers[0] if direction == "YUKARI" and drivers
           else risks[0] if direction == "AŞAĞI" and risks
           else "sinyaller karışık, teyit bekleniyor")
        + "."
    )

    return {
        "generated_at": datetime.datetime.utcnow().isoformat() + "Z",
        "headline": headline,
        "stance": {"direction": direction, "confidence": confidence,
                   "score": round(score, 2), "horizon": "1-2 hafta"},
        "paragraphs": paragraphs,
        "drivers": drivers[:4],
        "risks": risks[:4],
        "disclaimer": "Bu bölüm verilerden otomatik üretilen piyasa değerlendirmesidir; yatırım tavsiyesi değildir.",
    }


# ═════════════════════════════════════════════════════════════════════════════
#  GİRİŞ NOKTASI
# ═════════════════════════════════════════════════════════════════════════════

def build_commentary(force: bool = False) -> dict:
    """Yorumu üretir (15 dk cache). Veri kaynakları düşerse kısmi ama geçerli çıktı."""
    with _LOCK:
        now = datetime.datetime.utcnow()
        if (not force and _CACHE["payload"] is not None and _CACHE["ts"] is not None
                and (now - _CACHE["ts"]).total_seconds() < _CACHE_TTL_MIN * 60):
            return _CACHE["payload"]

    import ml_live   # döngüsel importu önlemek için fonksiyon içinde
    regime = ml_live.market_regime()
    assets = infra.api_get("/api/market/overview") or []
    oracle = infra.api_get("/api/oracle/overview") or []
    payload = _compose(regime, _breadth(assets), _volume_context(), _news_context(),
                       _ai_context(oracle))

    with _LOCK:
        _CACHE["ts"] = now
        _CACHE["payload"] = payload
    return payload
