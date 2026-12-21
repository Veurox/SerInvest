"""
SerInvest ML v3 — Canlı Katman (Faz 6 Entegrasyonu)
====================================================
Temiz `ml/` paketini canlıya bağlar. Eski sistemin hastalıkları burada YOK:
  • Saf teknik tek model (champion) — füzyon/haber/temel/makro/meta-learner YOK.
  • Hedef/stop EĞİTİMLE AYNI 10g triple-barrier'dan (TP=3×ATR, SL=2×ATR) →
    train/serve tutarlı, gösterilen R:R (1.5) modelin gerçek tanımı.
  • Değerlendirme de AYNI 10g triple-barrier → backtest/canlı metrik tutarlı.
  • Körü körüne retrain YOK: model donuk; yalnızca KORUMALI şampiyon-rakip
    (challenger, bağımsız pencerede şampiyonu net geçerse terfi) ile değişir.

Long-only "kazandıran hisse" mantığı: karar AL / NÖTR (SELL yok).
Akış: champion → her BIST-50 sembolü için P(yukarı) → AL/NÖTR → publish + paper.
"""
import csv
import datetime
import json
import threading
import time

import joblib
import numpy as np
import pandas as pd
import pika
import yfinance as yf

from ml.config import (
    BUY_THRESHOLD,
    CHAMPION_FILE,
    EVAL_MIN_AGE_DAYS,
    FEATURE_NAMES,
    HISTORY_PERIOD,
    HORIZON,
    MAX_TRAIN_ROWS,
    META_FILE,
    ML_DIR,
    POZISYON_BOYUTU,
    PREDICTION_LOG,
    PROMOTE_MIN_FRESH_DAYS,
    PROMOTE_MIN_GUN,
    PROMOTE_MIN_T,
    PROMOTE_MIN_WINDOW_DAYS,
    PROMOTION_LOG,
    REGIME_EMA_SPAN,
    REGIME_FILTER,
    SABIT_POZISYON_PCT,
    SIZE_P_FULL,
    SL_ATR_MULT,
    STRONG_BUY_P,
    TP_ATR_MULT,
    TRAIN_CACHE,
    TRANSACTION_COST_PCT,
    XSEC_RANK,
    tarif_parmak_izi,
)
import ml.atomic as atomic
import bar_durumu
import bicim
from ml.calibration import calibrate, expected_R, kelly_size, load_calibrator
from ml.config import (COVERAGE_TARGET, EV_FILTER, META_ENABLED, META_VETO_P,
                       PROMOTE_WINDOWS, RISK_FILTER_ON)
import ml.golge_sinav as golge_sinav
from ml.experiment_faz3 import gunluk_olcutler, nw
import ml.meta as meta
import ml.monitoring as monitoring
import ml.progress as progress
import ml.registry as registry
import ml.risk_filter as risk_filter
from ml.features import compute_features, fetch_context, xsec_rank_frame, xsec_rank_latest
from ml.labels import clamp_atr_pct, triple_barrier_exit
from ml.model import feature_importance, train_model
from ml.universe import load_universe

import infra
import paper_trading
import takvim
from infra import send_syslog

# ── Sabitler ─────────────────────────────────────────────────────────────────
ML_STATS_FILE = ML_DIR / "live_accuracy.json"   # 10g canlı doğruluk özeti
MAX_POSITION_PCT = 0.10 # tek pozisyon tavanı

# Gölge defter (Faz A1) pozisyon boyutu: EŞİT AĞIRLIK.
# Ana defter sabit boyutla açıyor (15.11.2026'ya dek Kelly); gölge taban tanımı
# ml/experiment_lowvol.py'deki "eşit ağırlık" ile AYNI olmalı ki
# 2027-02-12'deki karşılaştırma çevrimdışı ölçümle aynı dili konuşsun.
SHADOW_POSITION_PCT = round(1.0 / paper_trading.MAX_OPEN_POSITIONS, 4)

# ── Eşzamanlılık koruması (08/2026 — selftest I8 mükerrer kayıt yakaladı) ────
# `analyze-now` admin endpoint'i ayrı bir thread'de run_ml_cycle çağırıyor;
# zamanlanmış döngüyle çakışabiliyor. Log yazımları tüm dosyayı oku-değiştir-yaz
# yaptığı için kilitsiz iki yazar birbirini eziyor ve satır ikizleniyordu.
_LOG_LOCK   = threading.RLock()   # log dosyalarına yazım
_CYCLE_LOCK = threading.Lock()    # aynı anda tek analiz döngüsü

# Açıklamalar için Türkçe özellik etiketleri (21 saf teknik)
FEAT_TR = {
    "rsi": "RSI", "rsi_slope": "RSI eğimi",
    "macd_hist": "MACD histogram", "macd_hist_slope": "MACD ivmesi",
    "bb_pct": "Bollinger pozisyonu", "bb_width": "Bollinger genişliği",
    "ema9_diff": "EMA9-EMA20 farkı", "ema20_diff": "EMA20-EMA50 farkı",
    "ema_alignment": "EMA hizalanması", "above_ema200": "EMA200 üstü",
    "ema200_trend": "EMA200 eğimi", "dist_ema50_z": "EMA50 z-uzaklık",
    "ret_5d": "5g getiri", "ret_20d": "20g getiri", "ret_consistency": "Getiri tutarlılığı",
    "vol_ratio": "Hacim oranı", "atr_pct": "Volatilite (ATR%)",
    "price_vs_52w_high": "52H zirveye uzaklık",
    "rel_strength_5d": "5g göreli güç", "rel_strength_20d": "20g göreli güç",
    "usdtry_ret5": "USDTRY 5g",
}


# ═════════════════════════════════════════════════════════════════════════════
#  CHAMPION YAŞAM DÖNGÜSÜ
# ═════════════════════════════════════════════════════════════════════════════

def load_champion():
    """champion.joblib varsa yükler, yoksa None."""
    if CHAMPION_FILE.exists():
        try:
            return joblib.load(CHAMPION_FILE)
        except Exception as e:
            print(f"[ml_live] champion yüklenemedi: {e}")
    return None


def _cap_training_rows(data: pd.DataFrame) -> pd.DataFrame:
    """
    MAX_TRAIN_ROWS kayan pencere tavanı — RAM güvenliği.

    08/2026 denetimi: bu sabit tanımlıydı ve yorumunda "137 OOM'a karşı" yazıyordu
    ama HİÇBİR YERDE UYGULANMIYORDU. Yani koruma yalnızca yorumdan ibaretti;
    veri seti büyüdükçe konteyner yine 137 (OOM kill) ile ölecekti.

    Kesme EN ESKİ satırlardan yapılır: en yeni rejim korunur, ki bu zaten
    kayan pencere mantığının amacıdır.
    """
    if len(data) <= MAX_TRAIN_ROWS:
        return data
    data = data.sort_values("date")
    trimmed = data.tail(MAX_TRAIN_ROWS).reset_index(drop=True)
    print(f"[ml v3] Eğitim verisi {len(data):,} → {len(trimmed):,} satıra kırpıldı "
          f"(MAX_TRAIN_ROWS={MAX_TRAIN_ROWS:,}); en eski satırlar düşürüldü.")
    return trimmed


def _load_training_data(rebuild: bool = False) -> pd.DataFrame:
    """Önbellekten yükle; yoksa veya rebuild ise BIST-50 veri setini kur."""
    if not rebuild and TRAIN_CACHE.exists():
        return _cap_training_rows(pd.read_csv(TRAIN_CACHE, parse_dates=["date"]))
    from ml.dataset import build_dataset
    ML_DIR.mkdir(parents=True, exist_ok=True)
    data = build_dataset(period=HISTORY_PERIOD, verbose=True)
    data.to_csv(TRAIN_CACHE, index=False)   # önbellek TAM hâli tutar (deneyler için)
    return _cap_training_rows(data)


def prepare_training(data: pd.DataFrame) -> pd.DataFrame:
    """
    Eğitim/doğrulama öncesi özellik dönüşümü. Cache HAM mutlak değerleri tutar
    (deneyler için); XSEC_RANK açıkken burada gün-içi kesitsel rank'e çevrilir.
    Canlı çıkarım xsec_rank_latest ile AYNI dönüşümü uygular.
    """
    if XSEC_RANK:
        return xsec_rank_frame(data)
    return data


def _write_meta(model, data: pd.DataFrame, extra: dict | None = None):
    imp = feature_importance(model)[:8]
    meta = {
        "trained_at":   datetime.datetime.utcnow().isoformat(),
        "n_rows":       int(len(data)),
        "up_pct":       round(100 * float((data["label"] == 1).mean()), 1),
        "date_min":     str(pd.to_datetime(data["date"]).min().date()),
        "date_max":     str(pd.to_datetime(data["date"]).max().date()),
        "horizon":      HORIZON,
        "buy_threshold": BUY_THRESHOLD,
        "tp_atr_mult":  TP_ATR_MULT,
        "sl_atr_mult":  SL_ATR_MULT,
        "xsec_rank":    XSEC_RANK,   # özellikler gün-içi kesitsel percentile mi?
        "tarif":        tarif_parmak_izi(),   # kalibratörle aynı tarif mi — I15
        "top_features": [{"name": n, "pct": p} for n, p in imp],
    }
    if extra:
        meta.update(extra)
    META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def train_champion(rebuild_data: bool = False):
    """Tüm veri setiyle champion'ı eğitir ve kaydeder.

    İlerleme aşama metniyle raporlanır, YÜZDE YOK: veri seti kurulumu tek
    parça bir indirme + etiketleme işi, sayılabilir birimi buradan görünmüyor.
    Uydurma yüzde göstermektense aşama + geçen süre gösterilir."""
    _ptok = progress.start("veri-egitim")
    try:
        progress.update(_ptok, stage=("veri seti sıfırdan kuruluyor (~3-4 dk)"
                                      if rebuild_data else "veri seti yükleniyor"))
        data = prepare_training(_load_training_data(rebuild_data))
        progress.update(_ptok, stage=f"model eğitiliyor ({len(data):,} satır)")
        model = train_model(data[FEATURE_NAMES], data["label"].astype(int), enforce_min=True)
        if model is None:
            send_syslog("[ml v3] Champion eğitilemedi (yetersiz/tek-sınıf veri).", "ERROR")
            progress.finish(_ptok, False, "eğitilemedi: yetersiz veya tek-sınıf veri")
            return None
        ML_DIR.mkdir(parents=True, exist_ok=True)
        # Sürüm defteri: eskisini arşivle + atomik yaz (geri alınabilirlik, D1).
        progress.update(_ptok, stage="kaydediliyor (arşiv + atomik yazım)")
        registry.save_champion(model, reason="yeniden eğitim")
        _write_meta(model, data)
    except Exception as e:
        progress.finish(_ptok, False, str(e))
        raise
    send_syslog(f"[ml v3] Champion eğitildi ve kaydedildi ({len(data):,} satır, 10g ufuk).", "SUCCESS")
    progress.finish(_ptok, True, f"champion eğitildi — {len(data):,} satır")
    return model


def load_or_train_champion():
    """Boot: champion varsa yükle, yoksa eğit."""
    m = load_champion()
    if m is not None:
        send_syslog("✓ Champion model yüklendi (ml v3 — saf teknik, 10g).", "INFO")
        return m
    send_syslog("[ml v3] Champion bulunamadı — sıfırdan eğitiliyor...", "TRAINING")
    return train_champion()


def champion_meta() -> dict:
    if META_FILE.exists():
        try:
            return json.loads(META_FILE.read_text())
        except Exception:
            pass
    return {}


# ═════════════════════════════════════════════════════════════════════════════
#  ÇIKARIM (tek sembol)
# ═════════════════════════════════════════════════════════════════════════════

def _predict_p_up(model, feat: dict):
    """P(yukarı) + besleme matrisi (açıklama için)."""
    X = pd.DataFrame([[feat.get(f, 0.0) for f in FEATURE_NAMES]], columns=FEATURE_NAMES)
    p = float(model.predict_proba(X)[0][1])
    return p, X


def _rec_from_p(p: float, p_cal: float | None = None) -> tuple[str, str]:
    """
    P(yukarı) → (öneri, yön). Long-only: SELL yok.

    AL/NÖTR kararı HAM p ile verilir — champion'ın doğrulanmış davranışı korunur.
    Ama "GÜÇLÜ ALIM" kademesi KALİBRE p'ye bakar (08/2026 düzeltmesi):
    eskiden ham p ≥ 0.65 idi; kalibrasyon o aralıkta ayrım OLMADIĞINI kanıtladığı
    için arayüzde "GÜÇLÜ ALIM %53" ile "NÖTR %53" yan yana çıkıyordu ve evrenin
    %88'i "güçlü alım" etiketi taşıyordu. Kalibre p ayrışmaya başlayınca
    (meta-model) kademe kendiliğinden geri gelir.
    """
    if p < BUY_THRESHOLD:
        return "NÖTR", "NEUTRAL"
    strong_ref = p_cal if p_cal is not None else p
    return ("GÜÇLÜ ALIM" if strong_ref >= STRONG_BUY_P else "ALIM"), "BUY"


def _targets(close: float, atr_pct: float | None) -> tuple[float, float, float]:
    """EĞİTİMLE AYNI triple-barrier: TP=3×ATR, SL=2×ATR → R:R sabit 1.5."""
    ap = clamp_atr_pct(atr_pct)
    tp = round(close * (1 + TP_ATR_MULT * ap), 2)
    sl = round(close * (1 - SL_ATR_MULT * ap), 2)
    rr = round(TP_ATR_MULT / SL_ATR_MULT, 2)
    return tp, sl, rr


def _position_size(p: float, p_cal: float | None = None) -> float:
    """
    AL için pozisyon boyutu; eşik altı 0. Tek pozisyon tavanı %10.

    15.11.2026: varsayılan SABİT boyut (config POZISYON_BOYUTU, gerekçe orada).
    Kalibratör ham p'nin büyük kısmında düz olduğu için Kelly bilgi katmıyor,
    uçlarda ise ölçümün yanlışladığı olasılıkla boyutu ikiye katlıyordu.

    "kelly" seçilirse eski davranış — Faz 2 (07/2026): kalibratör varsa kesirli
    Kelly (p_cal ile). Kalibratör yoksa doğrusal rampa (fallback):
    [BUY_THRESHOLD → SIZE_P_FULL]; kalibre edilmemiş LGBM canlıda 0.70+
    üretmediği için eski 0.90 tavanı fiilen %1'lik pozisyonlar doğuruyordu
    (paper portföy %95 nakit kalıyordu — 06/2026 denetim bulgusu).
    """
    if p < BUY_THRESHOLD:
        return 0.0
    if POZISYON_BOYUTU == "sabit":
        return SABIT_POZISYON_PCT
    if p_cal is not None:
        return kelly_size(p_cal, MAX_POSITION_PCT)
    frac = (p - BUY_THRESHOLD) / (SIZE_P_FULL - BUY_THRESHOLD)
    return round(min(1.0, max(0.0, frac)) * MAX_POSITION_PCT, 4)


def market_regime() -> dict:
    """
    Piyasa rejim kapısı: XU100 kapanışı EMA200'ün altındaysa RISK_OFF —
    yeni AL sinyalleri askıya alınır (mevcut pozisyonlar bariyerle yönetilir).
    Veri alınamazsa UNKNOWN → kapı uygulanmaz (fail-open: sistem donmasın).
    """
    if not REGIME_FILTER:
        return {"regime": "OFF", "detail": "rejim filtresi kapalı"}
    try:
        df = yf.download("XU100.IS", period="2y", interval="1d",
                         auto_adjust=True, progress=False, threads=False)
        if df is None or len(df) < REGIME_EMA_SPAN + 10:
            return {"regime": "UNKNOWN", "detail": "XU100 verisi yetersiz"}
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.droplevel(1)
        return rejim_hesapla(df["Close"].squeeze().dropna())
    except Exception as ex:
        return {"regime": "UNKNOWN", "detail": f"rejim hesaplanamadı: {ex}"}


def rejim_hesapla(close: pd.Series) -> dict:
    """
    Rejim kapısının kararı, verilen XU100 kapanış serisinin SON değerinden.
    Ayrı fonksiyon (03.11.2026): geriye dönük kayıt geçmiş bir T günü için
    seriyi T'ye kadar kesip aynı kararı verir — canlıyla birebir aynı hesap.
    """
    if close is None or len(close) < REGIME_EMA_SPAN + 10:
        return {"regime": "UNKNOWN", "detail": "XU100 verisi yetersiz"}
    ema = close.ewm(span=REGIME_EMA_SPAN, adjust=False).mean()
    last, e = float(close.iloc[-1]), float(ema.iloc[-1])
    risk_on = last >= e
    return {
        "regime": "RISK_ON" if risk_on else "RISK_OFF",
        "xu100": round(last, 2), "ema": round(e, 2),
        "detail": f"XU100 {bicim.tamsayi(last)} {'≥' if risk_on else '<'} EMA{REGIME_EMA_SPAN} {bicim.tamsayi(e)}",
    }


def _explain(model, X: pd.DataFrame, feat: dict) -> tuple[list, list]:
    """Bu tahmin için en etkili 3 özellik (LightGBM pred_contrib) → drivers/risks."""
    pairs = []
    try:
        contrib = model.booster_.predict(X.values, pred_contrib=True)[0]
        pairs = sorted(
            zip(FEATURE_NAMES, [float(c) for c in contrib[:len(FEATURE_NAMES)]]),
            key=lambda t: -abs(t[1]),
        )[:3]
    except Exception:
        pairs = [(n, 0.0) for n, _ in feature_importance(model)[:3]]

    drivers, risks = [], []
    for name, c in pairs:
        tr  = FEAT_TR.get(name, name)
        val = feat.get(name)
        try:
            vs = bicim.sayi(float(val), 2)
        except Exception:
            vs = str(val)
        yon = "yukarı" if c >= 0 else "aşağı"
        txt = f"{tr}: {vs} (model etkisi {'+' if c >= 0 else '−'}{bicim.sayi(abs(c), 2)}, {yon} yönde)"
        (drivers if c >= 0 else risks).append(txt)
    return drivers, risks


# Canlı özellikler eğitimle aynı geçmiş uzunluğundan hesaplanır — bkz. fetch_snapshot.
LIVE_HISTORY_PERIOD = HISTORY_PERIOD


def fetch_snapshot(sym: str, yf_sym: str, ctx: pd.DataFrame):
    """
    Sembol için OHLCV indir + son HAM özellik satırı.
    Döndürür: (df, raw_feat_dict, close, bar_gunu) veya None.

    `bar_gunu` SON BARIN TARİHİ (borsa takvimi, YYYY-MM-DD). Çağıran bununla
    barın tamamlanmış ve yeni olup olmadığına karar verir — bkz. bar_durumu.
    Bu tarih olmadan "son bar" ile "bugünün kapanışı" aynı sanılıyordu;
    16.09.2026 denetiminde ölçülen hata buydu.
    """
    # Geçmiş uzunluğu EĞİTİMLE AYNI (18.10.2026). Eskiden 1y (~252 bar)
    # indiriliyordu: EMA200'ün başlangıç fiyatına verdiği ağırlık 252 barda
    # hâlâ ~%8. Ölçüldü (16.10): 50 hissenin 4'ünde above_ema200 ters,
    # olasılık farkı en çok 0,19. Eğitim 3y ile hesaplanıyor; kalibratör de
    # o özelliklerle kuruldu — canlıyı 3y'ye çekmek canlıyı kalibratöre
    # yaklaştırır, hiçbir sayacı sıfırlamaz.
    df = yf.download(yf_sym, period=LIVE_HISTORY_PERIOD, interval="1d",
                     auto_adjust=True, progress=False, threads=False)
    if df is None or len(df) < 60:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.droplevel(1)
    feat_df = compute_features(df, ctx=ctx)
    feat = feat_df.iloc[-1].to_dict()
    close_s = df["Close"].squeeze().dropna()
    if len(close_s) == 0:
        return None
    try:
        bar_gunu = pd.Timestamp(close_s.index[-1]).strftime("%Y-%m-%d")
    except Exception:
        bar_gunu = None
    return df, feat, float(close_s.iloc[-1]), bar_gunu


def _paper_bars(df: pd.DataFrame, n: int = 40) -> list[dict]:
    """Son n günün OHLC barları — kâğıt portföyün stop/hedef taraması için."""
    recent = df.tail(n)

    def _col(name):
        c = recent[name]
        return c.iloc[:, 0] if hasattr(c, "columns") else c.squeeze()

    _o, _h, _l, _c = _col("Open"), _col("High"), _col("Low"), _col("Close")
    return [
        {"date": d.strftime("%Y-%m-%d"), "open": float(ov) if pd.notna(ov) else None,
         "high": float(hv), "low": float(lv), "close": float(cv)}
        for d, ov, hv, lv, cv in zip(recent.index, _o, _h, _l, _c)
        if pd.notna(hv) and pd.notna(lv) and pd.notna(cv)
    ]


def analyze_symbol(model, sym: str, yf_sym: str, snap: tuple,
                   model_feat: dict | None = None,
                   live_acc: str = "", regime: dict | None = None,
                   cal=None, news_map: dict | None = None, meta_model=None,
                   risk_allowed: set[str] | None = None):
    """
    Karar + mesaj üretimi. snap = fetch_snapshot çıktısı
    (df, ham_feat, close, bar_gunu).
    model_feat: MODELE giren özellikler (XSEC_RANK'te günün kesitsel rank'i);
    None ise ham özellikler kullanılır. Hedef/stop HER ZAMAN ham atr_pct ile
    hesaplanır (percentile ATR ile bariyer hesaplamak anlamsız olur).
    regime RISK_OFF ise AL sinyalleri NÖTR'e indirgenir (yeni pozisyon açılmaz).

    Faz 2: cal = isotonic kalibratör (yoksa kimlik). KARAR ham p ile verilir
    (champion davranışı değişmez); kalibre p → EV filtresi + Kelly boyut + güven.
    """
    df, feat, close, bar_gunu = snap

    p, X = _predict_p_up(model, model_feat if model_feat is not None else feat)

    # ── Faz 2: kalibre olasılık + beklenen değer (ATR birimi) ──────────────────
    p_cal = calibrate(p, cal)
    ev = expected_R(p_cal)

    # Kademe kalibre p'ye bakar (kalibratör yoksa ham p'ye düşer)
    rec, rec_dir = _rec_from_p(p, p_cal if cal is not None else None)

    # ── Rejim kapısı: düşen piyasada (XU100 < EMA200) yeni AL açılmaz ──────────
    gated = False
    if regime is not None and regime.get("regime") == "RISK_OFF" and rec_dir == "BUY":
        gated = True
        rec, rec_dir = "NÖTR", "NEUTRAL"

    # ── Faz 2: EV kapısı — kalibre beklenen değer ≤ 0 ise AL iptal ─────────────
    # Yalnızca gerçek kalibratörle uygulanır (kimlik fallback'te p_cal=p ham
    # olasılıktır; onunla EV kapısı kurmak eşik mantığını bozar).
    ev_gated = False
    if EV_FILTER and cal is not None and rec_dir == "BUY" and ev <= 0:
        ev_gated = True
        rec, rec_dir = "NÖTR", "NEUTRAL"

    atr_pct = feat.get("atr_pct")

    # ── Faz 3: Meta-labeling — haber/rejim özellikleri SADECE bu katmandan ─────
    # Her ham-AL sinyalinin meta-özellikleri KARAR ANINDA loglanır (as-of disiplini;
    # rejim/EV kapısına takılanlar dahil — eğitim verisi kapıdan bağımsız birikir).
    # Meta-model canlıdaysa: p_meta < META_VETO_P → AL veto; değilse boyut çarpanı.
    pm = None
    meta_gated = False
    meta_feats = None
    if p >= BUY_THRESHOLD and news_map is not None:
        try:
            meta_feats = meta.build_features(sym, p, clamp_atr_pct(atr_pct), news_map, regime)
            meta.log_meta_row(sym, meta_feats)
        except Exception as e:
            print(f"  [meta] {sym} özellik/log hatası: {e}")
    # META_ENABLED=False (Faz G): veto ve boyut çarpanı devre dışı. Özellik logu
    # yukarıda yazılmaya devam ediyor — veri birikince katman ölçülüp açılabilsin.
    if META_ENABLED and meta_model is not None and meta_feats is not None and rec_dir == "BUY":
        pm = meta.p_meta(meta_model, meta_feats)
        if pm < META_VETO_P:
            meta_gated = True
            rec, rec_dir = "NÖTR", "NEUTRAL"

    # ── Faz A: RİSK FİLTRESİ — kesitsel "kötüden kaçın" kapısı ────────────────
    # Kural docs/PLAN_2026-08.md §A0'da önceden yazıldı: gün-içi kesitsel
    # rank_pct(-atr_pct) + rank_pct(price_vs_52w_high) skorunda en iyi %30 geçer.
    # DİKKAT: bu kapı modelin tahmin gücünü artırmaz. Model zaten sıralayamıyor;
    # burada yaptığımız, ölçümle KÖTÜ olduğunu gösterebildiğimiz kısmı elemek.
    # risk_allowed None ise filtre ölçülemedi (evren küçük) → karışılmaz.
    # Filtre ÖNCESİ karar — gölge defter (Faz A1) bunu kullanır. İki defterin
    # TEK farkı risk filtresi olsun ki 2027-02-12'deki karşılaştırma filtrenin
    # etkisini ölçsün, başka bir şeyin değil.
    rec_dir_nofilter = rec_dir

    risk_gated = False
    if risk_allowed is not None and rec_dir == "BUY" and sym not in risk_allowed:
        risk_gated = True
        rec, rec_dir = "NÖTR", "NEUTRAL"

    is_buy = rec_dir == "BUY"
    tp, sl, rr = _targets(close, atr_pct)
    pos = _position_size(p, p_cal if cal is not None else None) if is_buy else 0.0
    if is_buy and pos > 0 and pm is not None:
        pos = round(pos * meta.size_multiplier(pm), 4)
    drivers, risks = _explain(model, X, feat)
    # R = riske edilen tutar = stop mesafesi. `ev` ATR biriminde tutulur (skor,
    # günlük); ekrana R diye ATR sayısı yazılıyordu, iki katı görünüyordu.
    ev_r = f"{bicim.sayi(ev / SL_ATR_MULT, 2, isaret=True)}R"

    bias = "YÜKSELİŞ" if is_buy else "YATAY"
    conf_word = "yüksek" if p >= 0.66 else "orta" if p >= 0.55 else "düşük"
    reasoning = (
        f"Saf teknik model, 10 işlem-günü ufkunda yukarı (TP'ye SL'den önce değme) "
        f"olasılığını {bicim.oran_yuzde(p, 0)} ({conf_word}) hesapladı → {rec}."
    )
    if cal is not None:
        reasoning += (
            f" Kalibre olasılık {bicim.oran_yuzde(p_cal, 0)}, işlem başına "
            f"beklenen değer {ev_r} (maliyet dahil)."
        )
    if gated:
        reasoning += (
            f" Model sinyali ALIM'dı; rejim kapısı nedeniyle askıda "
            f"({regime.get('detail', 'XU100 EMA200 altında')})."
        )
        risks = [f"Rejim: {regime.get('detail', 'XU100 EMA200 altında')} — düşen piyasada yeni alım askıda"] + (risks or [])
    if ev_gated:
        reasoning += (
            f" Model sinyali ALIM'dı; EV kapısı iptal etti (kalibre {bicim.oran_yuzde(p_cal, 0)} "
            f"olasılıkla beklenen değer {ev_r} ≤ 0 — "
            f"maliyet sonrası kazanç beklenmiyor)."
        )
        risks = [f"EV kapısı: kalibre olasılık {bicim.oran_yuzde(p_cal, 0)} → "
                 f"beklenen değer {ev_r} ≤ 0"] + (risks or [])
    if risk_gated:
        reasoning += (
            " Model sinyali ALIM'dı; risk filtresi eledi — bu hisse bugünün "
            "evreninde oynaklık/zirveye yakınlık sıralamasının alt kısmında. "
            "(Filtre getiri tahmin etmez; ölçümle kötü çıkan grubu ayıklar.)"
        )
        risks = ["Risk filtresi: yüksek oynaklık ve/veya 52h zirveden uzak"] + (risks or [])
    if pm is not None and not meta_gated and is_buy:
        reasoning += (f" Meta-model (haber/rejim) güveni {bicim.oran_yuzde(pm, 0)}"
                      f" → boyut ×{bicim.sayi(meta.size_multiplier(pm), 2)}.")
    if meta_gated:
        reasoning += (
            f" Model sinyali ALIM'dı; meta-model veto etti (haber/rejim bağlamında "
            f"başarı olasılığı {bicim.oran_yuzde(pm, 0)} < "
            f"{bicim.oran_yuzde(META_VETO_P, 0)})."
        )
        risks = [f"Meta veto: haber/rejim bağlamında P(başarı) "
                 f"{bicim.oran_yuzde(pm, 0)} — eşik altı"] + (risks or [])
    watches = [
        f"Hedef {bicim.sayi(tp)} / Stop {bicim.sayi(sl)} "
        f"(10g triple-barrier, R:R {bicim.sayi(rr)})",
        "Saf teknik sinyal — haber/temel/makro karışımı yok.",
    ]
    if live_acc:
        watches.append(live_acc)
    if not is_buy:
        watches.append("Eşik altı (NÖTR) — pozisyon açılmaz, mevcut pozisyonlar bariyerle yönetilir.")

    msg = {
        "symbol":            sym,
        "asset_type":        "BIST",
        "price_at_analysis": close,
        "recommendation":    rec,
        # Faz 2: kullanıcıya KALİBRE olasılık gösterilir (dürüst güven);
        # kalibratör yoksa p_cal = p (kimlik).
        "confidence":        round(p_cal, 4),
        "short_term_bias":   bias,
        "short_term_target": tp if is_buy else None,
        "short_term_stop":   sl if is_buy else None,
        "position_size_pct": pos,
        "risk_reward_ratio": rr if is_buy else None,
        "long_term_bias":    bias,
        "long_term_target":  round(close * (1 + 2 * TP_ATR_MULT * clamp_atr_pct(atr_pct)), 2) if is_buy else None,
        "reasoning":         reasoning,
        "key_drivers":       json.dumps(drivers or ["Teknik göstergeler nötr"], ensure_ascii=False),
        "risks":             json.dumps(risks or ["Belirgin aşağı-yön sürücüsü yok"], ensure_ascii=False),
        "watch_points":      json.dumps(watches, ensure_ascii=False),
        # Saf teknik sistem: yalnız technical_score anlamlı; diğerleri nötr (kullanılmıyor).
        "technical_score":   round(p, 4),
        "news_score":        0.5,
        "macro_score":       0.5,
        "fundamental_score": 0.5,
        "analyzed_at":       datetime.datetime.utcnow().isoformat(),
    }
    log = {
        "symbol": sym, "yf_sym": yf_sym, "p_up": round(p, 4),
        "p_cal": round(p_cal, 4), "ev": round(ev, 4),
        "rec": rec, "rec_dir": rec_dir, "close": close,
        "target": tp, "stop": sl, "atr_pct": round(clamp_atr_pct(atr_pct), 5),
        # Bu kararın HANGİ BARDAN çıktığı. Kayıt zamanıyla (timestamp)
        # karıştırılmamalı: makine akşam açılırsa ikisi aynı gün olur, ama
        # tatil sonrası açılırsa bar geçmişe aittir ve doğrusu budur.
        "bar_gunu": bar_gunu or "",
        # Filtre ÖNCESİ yön. I11 kapsamı bununla yargılar: filtre yalnız kendi
        # elediği için suçlanabilir. 26.08.2026'da kapsam %0'a düştü ama sebep
        # filtre DEĞİLDİ — ham p'nin tamamı eşiğin altındaydı, filtre hiç
        # devreye girmedi. Bu kolon olmadan I11 farkı göremiyordu.
        "rec_dir_nofilter": rec_dir_nofilter,
    }
    return msg, log, (df, close, rec_dir, p_cal, pos, tp, sl, ev, rec_dir_nofilter)


# ═════════════════════════════════════════════════════════════════════════════
#  CANLI DÖNGÜ
# ═════════════════════════════════════════════════════════════════════════════

def paper_adaylari(sym: str, rec_dir: str, paper_ctx: tuple, bar_gunu: str,
                   son_kapanmis: str, paper_state: dict, shadow_state: dict):
    """
    Bir analizden kâğıt portföy adaylarını kurar: (ana defter, gölge defter);
    aday yoksa None. Canlı döngü ve geriye dönük kayıt ORTAK kullanır
    (03.11.2026) — iki yerde ayrı yazılınca ayrışırdı.

    Sinyal yalnız son kapanmış günün barından geçerlidir (bekleyen emir o
    günün ertesi seansında uygulanır, sonra düşer).

    ── Gölge defter (Faz A1): FİLTRESİZ + EŞİT AĞIRLIK ──
    Boyut eşit ağırlık: taban tanımı experiment_lowvol.py ile aynı tutuluyor ki
    canlı ölçüm çevrimdışı deneyle aynı dili konuşsun. DİKKAT — iki defterin
    farkı YALNIZCA risk filtresi DEĞİL: ana defter Kelly ile boyutlandırdığı
    için sermayenin ~%44'ünü, gölge eşit ağırlıkla ~%75'ini sahaya sürüyor
    (ölçüm: 08/2026). Sharpe bu sabit kaldıraç farkına duyarsızdır, ama "en kötü
    ay" duyarlıdır ve ham hâliyle ana defterin lehine yapısal olarak yanlıdır.
    Bu yüzden 2027-02-12 ölçütü maruziyete göre normalize edilir — bkz.
    docs/PLAN_2026-08.md §A0.
    """
    _df, close, _rd, p_c, pos, tp, sl, ev, rd_nofilter = paper_ctx
    gecerli = bar_gunu == son_kapanmis
    ana = golge = None
    if rec_dir == "BUY" and pos > 0 and gecerli and sym not in paper_state["positions"]:
        ana = {"symbol": sym, "signal_price": close, "conf": p_c,
               "position_pct": pos, "target": tp, "stop": sl,
               "score": ev, "bar_gunu": bar_gunu}
    if rd_nofilter == "BUY" and gecerli and sym not in shadow_state["positions"]:
        golge = {"symbol": sym, "signal_price": close, "conf": p_c,
                 "position_pct": SHADOW_POSITION_PCT,
                 "target": tp, "stop": sl, "score": ev, "bar_gunu": bar_gunu}
    return ana, golge


def _publish(msg: dict) -> bool:
    if not infra._ensure_channel():
        return False
    try:
        infra.GLOBAL_CHANNEL.basic_publish(
            exchange="", routing_key="oracle.analysis",
            body=json.dumps(msg, ensure_ascii=False),
            properties=pika.BasicProperties(delivery_mode=2, content_type="application/json"),
        )
        return True
    except Exception as e:
        print(f"  publish hatası {msg.get('symbol')}: {e}")
        return False


def run_ml_cycle(model_holder: list):
    """
    BIST-50 evrenini champion ile tarar, publish + log + paper trade yapar.

    Aynı anda YALNIZ BİR döngü çalışır: `analyze-now` ile zamanlanmış tur
    çakışırsa ikincisi atlanır (08/2026 — çakışma mükerrer log üretiyordu).
    """
    if not _CYCLE_LOCK.acquire(blocking=False):
        print("[ml cycle] Başka bir döngü çalışıyor — bu tur atlandı.")
        return
    try:
        _run_ml_cycle_locked(model_holder)
    except Exception as e:
        # Çubuk "koşuyor" diye asılı kalmasın — başarısızlık da bir sonuçtur.
        progress.fail_running("analiz", str(e))
        raise
    finally:
        _CYCLE_LOCK.release()


def _run_ml_cycle_locked(model_holder: list):
    if not infra._ensure_channel():
        print("[ml cycle] RabbitMQ yok, atlanıyor.")
        return
    model = model_holder[0]
    if model is None:
        send_syslog("[ml cycle] Champion hazır değil — döngü atlandı.", "WARN")
        return

    # Kaçan akşamların tahmini, o güne kadarki verilerle (03.11.2026). Eksik gün
    # yoksa yalnız günlüğü okuyup çıkar; hata canlı döngüyü durdurmaz.
    try:
        geriye_donuk_doldur(model)
    except Exception as e:
        print(f"[geriye dönük] doldurulamadı (canlıyı etkilemez): {e}")

    ts = datetime.datetime.now().strftime("%H:%M:%S")
    send_syslog(f"[ml v3] Analiz döngüsü başladı (saf teknik, 10g) — {ts}", "INFO")

    try:
        ctx = fetch_context(period=LIVE_HISTORY_PERIOD)
    except Exception as e:
        print(f"[ml cycle] bağlam indirilemedi: {e}")
        ctx = pd.DataFrame()

    # Rejim kapısı — döngü başına 1 kez hesaplanır
    regime = market_regime()
    if regime.get("regime") == "RISK_OFF":
        send_syslog(f"[ml v3] REJİM KAPISI AKTİF — {regime.get('detail')} → yeni AL askıda.", "WARN")
    elif regime.get("regime") == "RISK_ON":
        print(f"[ml cycle] rejim: RISK_ON ({regime.get('detail')})")

    universe = load_universe()
    live_acc = canli_isabet_metni()

    # Faz 2: isotonic kalibratör (walk-forward sonrası oluşur; yoksa kimlik fallback)
    cal = load_calibrator()
    if cal is not None:
        print("[ml cycle] kalibratör aktif — EV filtresi + Kelly boyutlandırma devrede")
    else:
        print("[ml cycle] kalibratör yok — ham p + doğrusal rampa (fallback). "
              "Walk-forward çalıştırınca oluşur.")

    # Faz 3: haber özellikleri (meta-labeling) — hata olursa boş (fail-open)
    try:
        news_map = meta.fetch_news_map(infra.api_get)
        print(f"[ml cycle] haber haritası: {len(news_map)} varlık (48s penceresi)")
    except Exception as e:
        print(f"[ml cycle] haber haritası alınamadı (meta pasif): {e}")
        news_map = {}
    meta_model = meta.load_meta() if META_ENABLED else None
    if meta_model is not None:
        print("[ml cycle] meta-model CANLIDA — AL sinyalleri haber/rejim süzgecinden geçiyor")

    paper_state    = paper_trading.load_state("main")
    shadow_state   = paper_trading.load_state("shadow")   # Faz A1 — karşılaştırma tabanı
    paper_universe = set(paper_trading.get_universe())
    paper_mkt_open = paper_trading.is_market_open()
    # YEREL tarih bilinçli: yfinance bar tarihleri borsa (TR) takvimindedir.
    # Kayıt tarihleri (predictions/feature_log) ise UTC — ikisini karıştırma.
    today_str      = datetime.date.today().isoformat()
    son_kapanmis   = paper_trading.son_kapanmis_gun()
    paper_candidates: list[dict] = []   # AL adayları — bekleyen emir olur, seansta açılır
    shadow_candidates: list[dict] = []  # gölge defterin adayları (filtresiz)
    paper_analizlenen: set[str] = set() # bu turda analiz edilen evren sembolleri

    # İlerleme: iki sembol döngüsü tek çubukta sayılır (toplam 2N gerçek birim).
    # start_if_idle KİBARDIR: kullanıcı o an Doğrulama gibi bir iş başlatmışsa
    # zamanlanmış döngü onun göstergesini çalmaz (jeton None → sessiz).
    _ptok = progress.start_if_idle("analiz")
    _pn = max(1, len(universe))
    progress.update(_ptok, stage="özellikler indiriliyor", done=0, total=2 * _pn)

    # ── Faz 1: evrenin özellik fotoğrafı (ham) ────────────────────────────────
    snaps: dict[str, tuple] = {}
    for _pi, (sym, yf_sym) in enumerate(universe.items()):
        progress.update(_ptok, stage=f"özellikler: {sym}", done=_pi)
        try:
            s = fetch_snapshot(sym, yf_sym, ctx)
            if s is not None:
                snaps[sym] = s
            time.sleep(0.5)
        except Exception as e:
            print(f"  {sym} veri hatası: {e}")
            time.sleep(0.4)

    # ── Faz 2: kesitsel rank (bugünün evreni) — eğitimle AYNI dönüşüm ─────────
    raw_feats = {sym: s[1] for sym, s in snaps.items()}

    model_feats = xsec_rank_latest(raw_feats) if XSEC_RANK else raw_feats
    if XSEC_RANK:
        print(f"[ml cycle] kesitsel rank: {len(model_feats)} sembol bugünün evreninde sıralandı")

    # ── Faz A: risk filtresi — kesitsel, HAM özelliklerden (rank'lenmiş değil) ──
    # Ham değerler kullanılır çünkü ölçüt oynaklığın ve zirveye uzaklığın
    # KENDİSİ; filtre kendi kesitsel sıralamasını içeride yapar.
    risk_allowed: set[str] | None = None
    if RISK_FILTER_ON:
        try:
            risk_allowed = risk_filter.select(raw_feats)
            if risk_allowed is None:
                print(f"[risk filtresi] evren küçük ({len(raw_feats)}) — filtre uygulanmadı")
            else:
                print(f"[risk filtresi] {len(risk_allowed)}/{len(raw_feats)} sembol geçti "
                      f"(hedef kapsam %{COVERAGE_TARGET[0]*100:.0f}-%{COVERAGE_TARGET[1]*100:.0f})")
        except Exception as e:
            # Filtre patlarsa sinyaller SUSTURULMAZ — None "karışma" demektir.
            print(f"[risk filtresi] hata, filtre atlandı: {e}")
            risk_allowed = None

    # ── BAR KAPISI (16.09.2026) ───────────────────────────────────────────
    # Tahmin YALNIZ tamamlanmış ve yeni bardan üretilir. Karar bar_durumu'nda
    # (saf, sınanmış); burada yalnız uygulanıyor.
    #
    # Ölçülen iki hata buydu:
    #   • Seans sürerken koşan döngü yarım barı "kapanış" sanıyordu —
    #     08.09'da THYAO 297,75 loglandı, gerçek kapanış 305,00 (%2,38).
    #   • 07.09'da BIST'te bar yokken elindeki eski barla 50 tahmin üretti.
    #
    # Engellenen sembol için analiz YAPILMAZ: yayınlanmaz, loglanmaz. Ekranda
    # bir önceki tamamlanmış günün analizi durmaya devam eder — yanlış bir
    # sayı göstermektense eski ama DOĞRU sayıyı göstermek yeğdir.
    son_barlar = son_tahmin_barlari()
    engeller: dict[str, str | None] = {}
    for sym, snap in snaps.items():
        engeller[sym] = bar_durumu.bar_engeli(
            bar_gunu=snap[3], bugun=today_str, piyasa_acik=paper_mkt_open,
            son_tahmin_bari=son_barlar.get(sym))
    print(f"[bar kapısı] {bar_durumu.ozet(engeller)}")

    # Faz 4: günün HAM özellik fotoğrafını logla (PSI drift monitörü tabanı).
    #
    # KAPIDAN SONRA ve YALNIZ GEÇENLERLE (25.09.2026). Önce kapıdan önce
    # yazılıyordu: seans içinde tahmin engelleniyordu ama yarım barın
    # özellikleri günlüğe girmeye devam ediyordu. Makine kapanıştan önce
    # kapatılınca o satır kalıcı oluyordu (18.09) ve veri kayması izleyicisi,
    # modelin artık hiç görmediği yarım bar dağılımını eğitimle kıyaslıyordu.
    # Kapının engellediği veri, izlemeye de girmemeli.
    gecen = {s: f for s, f in raw_feats.items() if not engeller.get(s)}
    if gecen:
        try:
            monitoring.log_features(gecen)
        except Exception as e:
            print(f"[ml cycle] özellik logu yazılamadı: {e}")

    # ── KÂĞIT PORTFÖY: AÇIK POZİSYONLAR (bar kapısından BAĞIMSIZ — 17.10.2026) ──
    # Kapı yalnız TAHMİNİ yönetir. Portföy her turda bakılmak zorunda: seans
    # içinde süre çıkışı, her an stop/hedef. Eskiden kapı engellediği sembolü
    # portföyüyle birlikte atlıyordu — bkz. paper_trading "NEDEN İKİ AYRI ADIM".
    for sym, snap in snaps.items():
        for st in (paper_state, shadow_state):
            if sym not in st["positions"]:
                continue
            try:
                paper_trading.manage_position(
                    st, sym, snap[2], _paper_bars(snap[0]),
                    market_open=paper_mkt_open, fresh=snap[3] == today_str,
                    son_kapanmis=son_kapanmis)
            except Exception as e:
                print(f"  [Paper] {sym} çıkış kontrolü: {e}")

    count = buys = 0
    for _pi, (sym, snap) in enumerate(snaps.items()):
        progress.update(_ptok, stage=f"analiz: {sym}", done=_pn + _pi)
        if engeller.get(sym):
            continue
        yf_sym = universe[sym]
        try:
            result = analyze_symbol(model, sym, yf_sym, snap,
                                    model_feat=model_feats.get(sym),
                                    live_acc=live_acc, regime=regime, cal=cal,
                                    news_map=news_map, meta_model=meta_model,
                                    risk_allowed=risk_allowed)
            msg, log, paper_ctx = result
            _publish(msg)
            _log_prediction(log)

            rec_dir = log["rec_dir"]
            if rec_dir == "BUY":
                buys += 1

            # Paper trading — yalnız kullanıcı evrenindeki hisseler.
            # AL sinyali burada YALNIZ aday olur: döngü sonunda bekleyen emir
            # olarak saklanır, seansta gerçek fiyattan EV sırasıyla + portföy
            # kısıtlarıyla açılır (greedy top-k — en iyi fırsata öncelik).
            # Sinyal yalnız son kapanmış günün barından geçerlidir.
            if sym in paper_universe:
                try:
                    paper_analizlenen.add(sym)
                    ana, golge = paper_adaylari(sym, rec_dir, paper_ctx, snap[3], son_kapanmis,
                                                paper_state, shadow_state)
                    if ana:
                        paper_candidates.append(ana)
                    if golge:
                        shadow_candidates.append(golge)
                except Exception as e:
                    print(f"  [Paper] {sym}: {e}")

            count += 1
            print(f"  {sym:<8} {log['close']:>9.2f} → {msg['recommendation']:<11} P(yukarı)={log['p_up']:.0%}")
            time.sleep(0.8)
        except Exception as e:
            print(f"  {sym} hata: {e}")
            time.sleep(0.6)

    # ── Gölge sınav: D modeli (PLAN §4e) — hiçbir karara KARIŞMAZ ─────────────
    # Bu turda tahmini üretilen hisselerin ham özellikleriyle D skoru kaydedilir.
    # Model dosyası yoksa sessizce atlanır; hata canlı döngüyü asla durdurmaz.
    if count and gecen:
        try:
            n_golge = golge_sinav.kaydet_gun(gecen, {s: snaps[s][3] for s in gecen})
            if n_golge:
                print(f"[gölge sınav] D skoru kaydedildi: {n_golge} hisse")
        except Exception as e:
            print(f"[gölge sınav] kaydedilemedi (canlıyı etkilemez): {e}")

    # Bekleyen emirler: bu turun adaylarını sakla, seans açıksa uygula.
    # Fiyat "taze" = bugünün seansına ait (yarım bar da olur — o anki fiyat).
    try:
        quotes = {s: (sn[2], sn[3] == today_str) for s, sn in snaps.items()}
        for st, aday, etiket in ((paper_state, paper_candidates, "Paper"),
                                 (shadow_state, shadow_candidates, "Gölge")):
            paper_trading.queue_candidates(st, paper_analizlenen, aday)
            bekleyen = len(st.get("pending") or {})
            opened = paper_trading.execute_pending(st, quotes, paper_mkt_open, son_kapanmis)
            if opened:
                print(f"  [{etiket}] {opened}/{bekleyen} bekleyen emir pozisyona çevrildi (EV sıralı, kısıtlı)")
            elif st.get("pending"):
                print(f"  [{etiket}] {len(st['pending'])} bekleyen emir — ilk seansta uygulanacak")
    except Exception as e:
        print(f"  [Paper] bekleyen emir hatası: {e}")

    # Paper: equity fotoğrafı (yalnız açıkken) + state kaydet
    try:
        if paper_mkt_open:
            bench_px = None
            try:
                _b = yf.download("XU100.IS", period="5d", interval="1d",
                                 auto_adjust=True, progress=False, threads=False)
                if _b is not None and len(_b) > 0:
                    bench_px = float(_b["Close"].squeeze().dropna().iloc[-1])
            except Exception:
                pass
            paper_trading.snapshot_equity(paper_state, benchmark_price=bench_px)
            paper_trading.snapshot_equity(shadow_state, benchmark_price=bench_px)
        paper_trading.save_state(paper_state)
        paper_trading.save_state(shadow_state)
    except Exception as e:
        print(f"  [Paper] snapshot hatası: {e}")

    send_syslog(f"[ml v3] Döngü bitti — {count}/{len(universe)} sembol, {buys} AL sinyali.", "SUCCESS")
    progress.finish(_ptok, True, f"{count}/{len(universe)} sembol analiz edildi, {buys} AL sinyali")


# ═════════════════════════════════════════════════════════════════════════════
#  GERİYE DÖNÜK KAYIT — kaçan akşamların tahmini (03.11.2026)
# ═════════════════════════════════════════════════════════════════════════════
# NEDEN: tahmin yalnız kapanmış bardan, akşam üretiliyor (bar kapısı). Program
# akşamları kapalı kalınca o günün tahmini hiç oluşmuyordu: 16.10–02.11 arasında
# 11 işlem gününün yalnız 4'ü. Kalibrasyon ölçümü, D gölge sınavı ve veri kayması
# bu hızla aylarca uzayacaktı.
#
# NEDEN SIZINTI DEĞİL: T gününün tahmini YALNIZ T'ye kadarki verilerle hesaplanır
# (df.loc[:T]). Şampiyon ve kalibratör T'den önce kurulmuş; rejim kapısı T'nin
# kapanışıyla, risk filtresi ve kesitsel sıra T'nin kesitiyle. Haber kullanılmıyor
# (META kapalı). Canlı döngü T akşamı aynı sayıyı üretirdi — kayıtlı canlı bir
# gün yeniden hesaplanarak SINANDI. Temettü düzeltmesi geçmiş fiyatları aynı
# oranla çarptığı için oran özelliklerini değiştirmez.
#
# NE YAPMAZ: kâğıt portföyde geçmiş tarihte işlem açmaz/kapatmaz. Yalnız SON
# kapanmış gün için, canlı döngünün yapacağı gibi analizi yayınlar ve bekleyen
# emir kurar (o emir zaten bu seansta uygulanacaktı).
#
# İşaret: predictions.csv ve golge_d.csv'de `geriye_donuk`.

GERIYE_DONUK_BASLANGIC = "2026-09-25"   # kalibratörün kurulduğu gün — ölçümün başladığı yer
GERIYE_DONUK_SAAT = "15:40:00"           # UTC; 18:40 TR — canlı akşam turunun saati
_GERIYE_DENENEN: set[str] = set()        # veri yetmeyen günler — bu süreçte yeniden denenmez


def kacan_gunler_geriye(simdi: datetime.datetime | None = None) -> list[str]:
    """GERIYE_DONUK_BASLANGIC'tan son kapanmış güne, tahmini olmayan işlem günleri."""
    son = datetime.date.fromisoformat(takvim.son_kapanmis_islem_gunu(simdi))
    mevcut: set[str] = set()
    if PREDICTION_LOG.exists():
        with open(PREDICTION_LOG, "r", encoding="utf-8") as f:
            mevcut = {kayit_anahtari(r)[1] for r in csv.DictReader(f)
                      if (r.get("bar_gunu") or "").strip()}
    gunler = []
    d = datetime.date.fromisoformat(GERIYE_DONUK_BASLANGIC)
    while d <= son:
        iso = d.isoformat()
        if takvim.islem_gunu_mu(iso) and iso not in mevcut and iso not in _GERIYE_DENENEN:
            gunler.append(iso)
        d += datetime.timedelta(days=1)
    # Piyasa KAPALIYKEN son kapanmış gün canlı döngünün işidir: anlık veri o günün
    # barında biter ve bar kapısı onu geçirir. Burada alınsaydı akşam analizi
    # "geriye dönük" diye işaretlenirdi. Seans açılınca anlık veri bir sonraki
    # (yarım) bara geçer, canlı döngü dünü artık göremez — o zaman burası tamamlar.
    if gunler and gunler[-1] == son.isoformat() and not takvim.acik_mi(simdi):
        gunler.pop()
    return gunler


def _indir(yf_sym: str, bas: str) -> pd.DataFrame | None:
    df = yf.download(yf_sym, start=bas, interval="1d",
                     auto_adjust=True, progress=False, threads=False)
    if df is None or df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.droplevel(1)
    return df


def _tahminleri_ekle(yeni: list[dict]) -> int:
    """Geriye dönük satırları ekler; var olan (sembol, bar günü) satırına DOKUNMAZ."""
    with _LOG_LOCK:
        rows: list[dict] = []
        if PREDICTION_LOG.exists():
            with open(PREDICTION_LOG, "r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        var = {kayit_anahtari(r) for r in rows}
        eklenen = [r for r in yeni if kayit_anahtari(r) not in var]
        rows.extend(eklenen)
        rows.sort(key=lambda r: r.get("timestamp") or "")
        PREDICTION_LOG.parent.mkdir(parents=True, exist_ok=True)
        atomic.write_csv(PREDICTION_LOG, _LOG_FIELDS, rows)
        return len(eklenen)


def _gun_kesiti(veri: dict, T: str, ctx: pd.DataFrame) -> dict:
    """T gününün kesiti: bar'ı tam T'de biten her hisse için (df≤T, ham özellik, kapanış, T)."""
    snaps: dict[str, tuple] = {}
    for sym, df in veri.items():
        d = df.loc[:T]
        if len(d) < 60:
            continue
        close_s = d["Close"].squeeze().dropna()
        if close_s.empty or pd.Timestamp(close_s.index[-1]).strftime("%Y-%m-%d") != T:
            continue                          # o gün bu hissede bar yok
        feat = compute_features(d, ctx=ctx).iloc[-1].to_dict()
        snaps[sym] = (d, feat, float(close_s.iloc[-1]), T)
    return snaps


def geriye_donuk_doldur(model, gunler: list[str] | None = None, yaz: bool = True) -> dict:
    """
    Kaçan günlerin tahminini o güne kadarki verilerle üretir.

    yaz=False: hiçbir dosyaya yazmaz, yayınlamaz — satırları döndürür (canlı
    bir günü yeniden hesaplayıp karşılaştırmak için).
    """
    gunler = sorted(gunler if gunler is not None else kacan_gunler_geriye())
    if model is None or not gunler:
        return {"gun": 0, "satir": 0}
    if yaz:
        send_syslog(f"[geriye dönük] {len(gunler)} günün tahmini sonradan üretiliyor: "
                    + ", ".join(g[8:10] + "." + g[5:7] for g in gunler[:10]), "INFO")

    universe = load_universe()
    cal = load_calibrator()
    live_acc = canli_isabet_metni()
    bas = (datetime.date.fromisoformat(gunler[0])
           - datetime.timedelta(days=3 * 365 + 30)).isoformat()
    ctx = fetch_context(period="5y")
    xu = _indir("XU100.IS", bas)
    xu_close = xu["Close"].squeeze().dropna() if xu is not None else None
    veri: dict[str, pd.DataFrame] = {}
    for sym, yf_sym in universe.items():
        try:
            df = _indir(yf_sym, bas)
            if df is not None and len(df) >= 60:
                veri[sym] = df
        except Exception as e:
            print(f"  [geriye dönük] {sym} indirilemedi: {e}")
        time.sleep(0.3)

    son_kapanmis = takvim.son_kapanmis_islem_gunu()
    paper_universe = set(paper_trading.get_universe())
    satirlar: list[dict] = []
    ozet: dict[str, str] = {}

    for T in gunler:
        snaps = _gun_kesiti(veri, T, ctx)
        if len(snaps) < 20:
            _GERIYE_DENENEN.add(T)
            ozet[T] = f"yetersiz veri ({len(snaps)} hisse) — kaydedilmedi"
            continue

        raw = {s: v[1] for s, v in snaps.items()}
        model_feats = xsec_rank_latest(raw) if XSEC_RANK else raw
        risk_allowed = None
        if RISK_FILTER_ON:
            try:
                risk_allowed = risk_filter.select(raw)
            except Exception:
                risk_allowed = None           # canlıdaki gibi: filtre patlarsa karışmaz
        if not REGIME_FILTER:
            regime = {"regime": "OFF", "detail": "rejim filtresi kapalı"}
        elif xu_close is None:
            regime = {"regime": "UNKNOWN", "detail": "XU100 verisi yok"}
        else:
            regime = rejim_hesapla(xu_close.loc[:T])

        an = f"{T}T{GERIYE_DONUK_SAAT}"
        son_gun = yaz and T == son_kapanmis
        paper_state = shadow_state = None
        ana_aday: list[dict] = []
        golge_aday: list[dict] = []
        analizlenen: set[str] = set()
        if son_gun:
            paper_state = paper_trading.load_state("main")
            shadow_state = paper_trading.load_state("shadow")

        for sym, snap in snaps.items():
            try:
                msg, log, paper_ctx = analyze_symbol(
                    model, sym, universe[sym], snap, model_feat=model_feats.get(sym),
                    live_acc=live_acc, regime=regime, cal=cal,
                    news_map=None, meta_model=None, risk_allowed=risk_allowed)
            except Exception as e:
                print(f"  [geriye dönük] {sym} {T}: {e}")
                continue
            satirlar.append(_tahmin_satiri(log, an, geriye_donuk=True))
            if son_gun:
                _publish(msg)                 # ekran son kapanmış günün analizini göstersin
                if sym in paper_universe:
                    analizlenen.add(sym)
                    a, g = paper_adaylari(sym, log["rec_dir"], paper_ctx, T, son_kapanmis,
                                          paper_state, shadow_state)
                    if a:
                        ana_aday.append(a)
                    if g:
                        golge_aday.append(g)

        if yaz:
            monitoring.log_features(raw, gun=T, an=an)
            golge_sinav.kaydet_gun(raw, {s: T for s in raw}, geriye_donuk=True)
        if son_gun:
            paper_trading.queue_candidates(paper_state, analizlenen, ana_aday)
            paper_trading.queue_candidates(shadow_state, analizlenen, golge_aday)
            paper_trading.save_state(paper_state)
            paper_trading.save_state(shadow_state)
        ozet[T] = f"{len(snaps)} hisse" + (" · son kapanmış gün: yayınlandı, emir kuyruğu güncellendi"
                                         if son_gun else "")

    eklenen = _tahminleri_ekle(satirlar) if (yaz and satirlar) else 0
    if yaz:
        send_syslog(f"[geriye dönük] {eklenen} tahmin eklendi — "
                    + "; ".join(f"{k[8:10]}.{k[5:7]}: {v}" for k, v in ozet.items()), "INFO")
    return {"gun": len(gunler), "satir": len(satirlar), "eklenen": eklenen,
            "ozet": ozet, "satirlar": None if yaz else satirlar}


# ═════════════════════════════════════════════════════════════════════════════
#  TAHMIN LOG'U (10g değerlendirme için)
# ═════════════════════════════════════════════════════════════════════════════

# `bar_gunu` (16.09.2026): tahminin HANGİ BARDAN üretildiği. Bu kolon olmadan
# "tahmin ne zaman yazıldı" ile "hangi günün kapanışına bakıldı" ayırt
# edilemiyordu — seans içinde koşan döngülerin yarım bar kullandığı ancak
# fiyatlar elle karşılaştırılınca fark edildi. Eski satırlarda boş kalır.
def son_tahmin_barlari() -> dict[str, str]:
    """
    Sembol → günlükte kayıtlı EN SON bar tarihi.

    `bar_gunu` kolonu boş olan eski satırlarda kayıt tarihine düşülür: o
    satırlar hangi bardan üretildiklerini bilmiyor, ama en azından o günden
    öncesine ait oldukları kesin. Böylece geçmiş veri yüzünden yeni kural
    yanlış tetiklenmez.
    """
    son: dict[str, str] = {}
    if not PREDICTION_LOG.exists():
        return son
    try:
        with open(PREDICTION_LOG, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                sym = (r.get("symbol") or "").strip()
                if not sym:
                    continue
                g = (r.get("bar_gunu") or "").strip() or (r.get("timestamp") or "")[:10]
                if g and g > son.get(sym, ""):
                    son[sym] = g
    except Exception as e:
        print(f"[ml cycle] son bar haritası okunamadı: {e}")
    return son


_LOG_FIELDS = ["timestamp", "symbol", "yf_sym", "p_up", "p_cal", "ev",
               "rec", "rec_dir", "rec_dir_nofilter", "close", "target", "stop",
               "atr_pct", "bar_gunu", "eval",
               # 03.11.2026: tahmin o akşam DEĞİL, sonradan o güne kadarki
               # verilerle üretildiyse "1" — bkz. geriye_donuk_doldur.
               "geriye_donuk"]


def kayit_anahtari(r: dict) -> tuple[str, str]:
    """
    Bir tahminin kimliği: (sembol, bar günü). Bar günü olmayan eski satırlarda
    kayıt tarihi (03.11.2026). Eskiden (sembol, kayıt tarihi) kullanılıyordu:
    sabah yapılan analiz DÜNKÜ barı BUGÜNÜN tarihiyle yazdığı için, aynı
    sembolün iki farklı barının tahmini aynı anahtara düşüp biri sessizce
    silinebiliyordu.
    """
    return ((r.get("symbol") or ""),
            (r.get("bar_gunu") or "").strip() or (r.get("timestamp") or "")[:10])


def _tahmin_satiri(log: dict, zaman: str, geriye_donuk: bool = False) -> dict:
    """analyze_symbol'ün log sözlüğünden günlük satırı — canlı ve geriye dönük ORTAK."""
    return {
        "timestamp": zaman,
        "symbol": log["symbol"], "yf_sym": log["yf_sym"],
        "p_up": log["p_up"], "p_cal": log.get("p_cal", ""), "ev": log.get("ev", ""),
        "rec": log["rec"], "rec_dir": log["rec_dir"],
        # 04.09.2026: bu satır 9 gün EKSİKTİ. Kolon _LOG_FIELDS'e ve analyze_symbol'ün
        # log sözlüğüne eklenmişti ama satır anahtar anahtar elle kurulduğu için
        # buraya kopyalanmamıştı → DictWriter boş yazıyordu.
        "rec_dir_nofilter": log.get("rec_dir_nofilter", ""),
        "close": log["close"], "target": log["target"], "stop": log["stop"],
        "atr_pct": log["atr_pct"], "bar_gunu": log.get("bar_gunu", ""), "eval": "",
        "geriye_donuk": "1" if geriye_donuk else "",
    }


def _log_prediction(log: dict):
    """
    Tahmini PREDICTION_LOG'a yazar. Aynı (sembol, bar günü) varsa üzerine yazar.

    KİLİT ZORUNLU (08/2026 bulgusu — selftest I8 yakaladı): burası tüm dosyayı
    oku-değiştir-yaz yapıyor. `analyze-now` ayrı bir thread'de çalıştığı için
    zamanlanmış döngüyle çakışabiliyor; kilitsiz iki yazar birbirinin
    değişikliğini kaybediyor ve mükerrer satır doğuruyordu (ZOREN 2026-07-09).
    """
    with _LOG_LOCK:
        _log_prediction_locked(log)


def _log_prediction_locked(log: dict):
    new_row = _tahmin_satiri(log, datetime.datetime.utcnow().isoformat())
    hedef = kayit_anahtari(new_row)
    rows, found = [], False
    seen: set[tuple[str, str]] = set()      # (sembol, bar günü) — mükerrerleri eritir
    if PREDICTION_LOG.exists():
        with open(PREDICTION_LOG, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                key = kayit_anahtari(r)
                if key in seen:
                    continue                # geçmişten kalan ikizi at (kendi kendini onarır)
                seen.add(key)
                if key == hedef:
                    new_row["eval"] = r.get("eval", "")   # mevcut değerlendirmeyi koru
                    rows.append(new_row); found = True
                else:
                    rows.append(r)
    if not found:
        rows.append(new_row)
    # Yazılan dosyanın KENDİ klasörü oluşturulur (18.10.2026). Eskiden sabit
    # ML_DIR oluşturuluyordu: test günlüğü geçici klasöre yönlendirse bile
    # /app/models'e dokunuyordu — root'ta sessizce geçiyor, CI'da (yetkisiz
    # kullanıcı) izin hatası veriyordu. CI bir aydır bu yüzden kırmızıydı.
    PREDICTION_LOG.parent.mkdir(parents=True, exist_ok=True)
    # Atomik yazım: yarım kalmış dosya = bozuk timestamp (07/2026 bulgusu)
    atomic.write_csv(PREDICTION_LOG, _LOG_FIELDS, rows)


# ═════════════════════════════════════════════════════════════════════════════
#  10 GÜNLÜK DEĞERLENDİRME (eğitimle AYNI triple-barrier)
# ═════════════════════════════════════════════════════════════════════════════

def maturity(ts: datetime.datetime, now: datetime.datetime | None = None) -> dict:
    """
    Bir tahminin olgunluk durumu — TEK KAYNAK (evaluate_ml + admin takvimi).

    Karşılaştırma TAKVİM GÜNÜ üzerinden yapılır, saat üzerinden DEĞİL.
    Gerekçe (07/2026): tahmin akşam 22:08'de yazıldıysa saat-bazlı `(now-ts).days`
    yargıyı ertesi günün 22:08'ine ötelerdi. Oysa kuralın amacı "10 işlem günlük
    triple-barrier penceresi kapandı mı?" — o pencere 20. günden çok önce kapanır
    (ölçüldü: 8 Tem tahmininde pencere 23 Tem'de kapandı, 13 bar mevcuttu).
    Saat hassasiyeti sonucu değiştirmez, yalnızca UI'da anlamsız bekleme yaratır.
    """
    now = now or datetime.datetime.utcnow()
    age = (now.date() - ts.date()).days
    vdate = ts.date() + datetime.timedelta(days=EVAL_MIN_AGE_DAYS)
    return {
        "age_days":     age,
        "matured":      age >= EVAL_MIN_AGE_DAYS,
        "verdict_date": vdate,
        "days_left":    max(0, (vdate - now.date()).days),
    }


def giris_gunu(row: dict, ts: datetime.datetime) -> datetime.date:
    """
    Değerlendirmenin giriş barı: tahminin ÜRETİLDİĞİ bar (18.10.2026).

    Eskiden kayıt zaman damgasının (UTC) tarihi kullanılıyordu. Sabah 10:00'dan
    önce yapılan analiz DÜNKÜ bardan üretilir ama damgası bugündür — tahmin bir
    gün kaymış yargılanırdı. bar_gunu (16.09'dan beri yazılıyor) varsa o esas;
    eski satırlarda damgaya düşülür.
    """
    bg = (row.get("bar_gunu") or "").strip()
    if bg:
        try:
            return datetime.date.fromisoformat(bg)
        except ValueError:
            pass
    return ts.date()


def _sonuc(row: dict, ts: datetime.datetime, dfw: pd.DataFrame | None,
           atr_pct: float | None) -> tuple[str, float, float, float] | None:
    """
    Bir tahminin sonucu: (etiket, 10g kapanış getirisi, gerçekleşen işlem
    getirisi, giriş fiyatı). Ufuk kapanmamışsa ya da veri yoksa None.

    evaluate_ml ve cikis_getirisi_doldur ORTAK kullanır (15.11.2026) — pencere
    ve giriş kuralı iki yerde yazılınca ayrışırdı.

    DÜZELTME TABANI TEKLİĞİ (09/2026 kod incelemesi).

    Eskiden giriş fiyatı LOGDAN (tahmin anında yazılan değer), bariyer
    barları ise ŞİMDİ `auto_adjust=True` ile iniyordu. Araya temettü
    veya bedelsiz girerse yfinance geçmiş fiyatları geriye dönük aşağı
    çeker; log'daki giriş eski tabanda kalır. Sonuç: hisse düşmüş gibi
    görünür ve SAHTE SL tetiklenir — canlı isabet sistematik olarak
    aşağı yanlı olurdu. BIST'te temettü ve bedelsiz sık olduğu için
    bu "eninde sonunda" değil "her ilkbahar" ısıran bir hatadır.

    Çözüm: girişi de AYNI indirmeden al. İki taraf tek düzeltme
    tabanında olunca olay ne olursa olsun bariyerler tutarlı kalır.
    Pencere tahmin GÜNÜNDEN başlar; giriş o günün kapanışıdır ve
    gelecek barlar bir SONRAKİ günden itibaren sayılır (etiketleme
    tanımıyla aynı: ml/labels.py `i+1`).
    Geriye tampon: tahmin hafta sonu/tatilde loglanmış olabilir; o
    zaman giriş barı ÖNCEKİ işlem günüdür. İlk satırı körlemesine
    giriş saymak Pazartesi'yi giriş yapardı.
    """
    if dfw is None or dfw.empty:
        return None
    if isinstance(dfw.columns, pd.MultiIndex):
        dfw = dfw.copy()
        dfw.columns = dfw.columns.droplevel(1)

    idx = pd.to_datetime(dfw.index)
    try:
        idx = idx.tz_localize(None)
    except (TypeError, AttributeError):
        pass
    gunler = np.asarray(idx.normalize())
    pred_gun = np.datetime64(giris_gunu(row, ts))
    oncekiler = np.where(gunler <= pred_gun)[0]
    if len(oncekiler) == 0:
        return None
    i0 = int(oncekiler[-1])          # giriş barı = tahmin gününde ya da öncesinde

    highs_all  = np.asarray(dfw["High"],  dtype=float).flatten()
    lows_all   = np.asarray(dfw["Low"],   dtype=float).flatten()
    closes_all = np.asarray(dfw["Close"], dtype=float).flatten()
    if len(closes_all) <= i0 + HORIZON:
        return None                   # ufuk henüz kapanmamış — dokunma

    entry = float(closes_all[i0])
    # Pencere ml/labels.py ile BİREBİR aynı: i+1 .. i+HORIZON
    highs  = highs_all[i0 + 1 : i0 + 1 + HORIZON]
    lows   = lows_all[i0 + 1 : i0 + 1 + HORIZON]
    final_close = float(closes_all[i0 + HORIZON])

    ret = (final_close - entry) / entry if entry else 0.0
    lab, cikis = triple_barrier_exit(entry, highs, lows, final_close, atr_pct)
    actual = "UP" if lab == 1 else "DOWN" if lab == 0 else "NEUTRAL"
    return actual, ret, (cikis if cikis is not None else ret), entry


def evaluate_ml():
    """
    Bekleyen tahminleri 10g triple-barrier ile değerlendirir (model tanımıyla AYNI).
    AL precision (AL dediğinde TP'ye önce değme oranı) ana metrik → live_accuracy.json.
    """
    if not PREDICTION_LOG.exists():
        return
    now = datetime.datetime.utcnow()

    with open(PREDICTION_LOG, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    # İlerleme: birim = olgunlaşmış, henüz değerlendirilmemiş tahmin.
    # 0 iş de bir SONUÇTUR — kullanıcı "bitti mi, başarılı mı" diye soruyor;
    # "değerlendirilecek olgun tahmin yok" cevabı çubuğun karnesine yazılır.
    def _is_todo(r: dict) -> bool:
        if r.get("eval"):
            return False
        try:
            return maturity(datetime.datetime.fromisoformat(r["timestamp"]), now)["matured"]
        except Exception:
            return False

    # Kurumsal işlem (temettü/bedelsiz) nedeniyle log fiyatı ile bugünkü
    # düzeltilmiş fiyatın ayrıştığı durumlar — artık sonucu bozmuyor, sayılıyor.
    _adj_sapma: list = []

    _ptodo = sum(1 for r in rows if _is_todo(r))
    _ptok = progress.start_if_idle("degerlendirme")
    _pdone = 0
    if _ptodo == 0:
        progress.finish(_ptok, True, "değerlendirilecek olgun tahmin yok")
        _ptok = None
    else:
        progress.update(_ptok, stage="olgun tahminler yargılanıyor", done=0, total=_ptodo)

    updated = False
    for row in rows:
        if row.get("eval"):
            continue
        try:
            ts = datetime.datetime.fromisoformat(row["timestamp"])
        except Exception:
            continue
        if not maturity(ts, now)["matured"]:
            continue
        _pdone += 1
        progress.update(_ptok, stage=f"değerlendiriliyor: {row.get('symbol', '?')}", done=_pdone)
        try:
            atr_pct = float(row.get("atr_pct") or 0.0) or None
            yf_sym  = row["yf_sym"]
            # Pencere, giriş ve düzeltme tabanı kuralları: _sonuc.
            win_start = (ts - datetime.timedelta(days=10)).strftime("%Y-%m-%d")
            win_end   = (ts + datetime.timedelta(days=HORIZON + 12)).strftime("%Y-%m-%d")
            dfw = yf.download(yf_sym, start=win_start, end=win_end, interval="1d",
                              auto_adjust=True, progress=False, threads=False)
            sonuc = _sonuc(row, ts, dfw, atr_pct)
            if sonuc is None:
                continue
            actual, ret, cikis, entry = sonuc

            # Gözlemlenebilirlik: log'daki fiyatla bugünkü düzeltilmiş fiyat
            # ayrışmışsa araya kurumsal işlem (temettü/bedelsiz) girmiştir.
            # Artık sonucu bozmuyor ama KAÇ KEZ olduğunu bilmek istiyoruz.
            try:
                loglu = float(row["close"])
                if loglu > 0 and abs(entry - loglu) / loglu > 0.005:
                    _adj_sapma.append((row.get("symbol"), row["timestamp"][:10],
                                       round(100 * (entry - loglu) / loglu, 2)))
            except Exception:
                pass

            # "etiket|10g kapanış getirisi|gerçekleşen işlem getirisi" (15.11.2026).
            # Üçüncü alan kâğıt portföyün çıkış kuralıyla (bariyer fiyatı ya da
            # ufuk sonu); okuyucular [0] ve [1]'e baktığı için geriye uyumlu.
            row["eval"] = f"{actual}|{ret:.4f}|{cikis:.4f}"
            updated = True
            time.sleep(0.4)
        except Exception as e:
            print(f"  [ml eval] {row.get('symbol')}: {e}")

    if updated:
        atomic.write_csv(PREDICTION_LOG, list(rows[0].keys()), rows)

    if _adj_sapma:
        ornek = ", ".join(f"{s_}@{d_} %{f_:+.1f}" for s_, d_, f_ in _adj_sapma[:5])
        send_syslog(f"[ml eval] {len(_adj_sapma)} tahminde kurumsal işlem düzeltmesi "
                    f"saptandı (temettü/bedelsiz); giriş fiyatı aynı indirmeden "
                    f"alındığı için sonuç bozulmadı. Örnek: {ornek}", "INFO")

    progress.finish(_ptok, True, f"{_pdone} olgun tahmin yargılandı")
    try:
        cikis_getirisi_doldur()
    except Exception as e:
        print(f"[ml eval] gerçekleşen işlem getirisi tamamlanamadı: {e}")
    rebuild_ml_stats()

    # Gölge sınav raporu da yeni değerlendirmelerle tazelenir (PLAN §4e).
    try:
        golge_sinav.rapor()
    except Exception as e:
        print(f"[gölge sınav] rapor yazılamadı: {e}")

    # Faz 3: yeni değerlendirmeler geldiyse meta-modeli eğitmeyi dene.
    # train_meta kendi kapılarını uygular (min örnek + test AUC) — kanıtsız
    # katman canlıya alınmaz; yetersizse sessizce birikmeye devam eder.
    try:
        meta.train_meta()
    except Exception as e:
        print(f"[meta] eğitim denemesi hatası: {e}")


def cikis_getirisi_doldur() -> dict:
    """
    Değerlendirilmiş ama gerçekleşen işlem getirisi (eval'in 3. alanı) olmayan
    satırları tamamlar (15.11.2026). Etiket ve 10g getirisi DEĞİŞMEZ — geçmiş
    yargılara dokunulmaz, yalnız eksik alan eklenir. Sembol başına tek indirme.

    İndirme başarısızsa satır işaretlenmez (sonraki değerlendirmede yeniden
    denenir); veri var ama sonuç hesaplanamıyorsa boş 3. alan yazılır ki her
    akşam yeniden denenmesin.

    Bugünkü hesabın etiketi kayıtlıdan farklıysa da 3. alan BOŞ kalır: ilk
    çalıştırmada 3.299 satırın 158'i böyleydi — çoğu 18.10.2026 giriş günü
    düzeltmesinden önce, bir gün kaymış girişle yargılanmıştı. Getiri yazılsa
    etiketle çelişirdi (UP etiketli satıra stop getirisi).
    """
    if not PREDICTION_LOG.exists():
        return {"eksik": 0, "doldurulan": 0}
    with open(PREDICTION_LOG, "r", encoding="utf-8") as f:
        eksik = [r for r in csv.DictReader(f)
                 if r.get("eval") and len(r["eval"].split("|")) == 2]
    if not eksik:
        return {"eksik": 0, "doldurulan": 0}

    gruplar: dict[str, list[dict]] = {}
    for r in eksik:
        gruplar.setdefault(r.get("yf_sym") or "", []).append(r)
    hesap: dict[tuple[str, str], str] = {}
    uyusmaz = 0
    for yf_sym, grup in gruplar.items():
        zamanlar = []
        for r in grup:
            try:
                zamanlar.append(datetime.datetime.fromisoformat(r["timestamp"]))
            except Exception:
                pass
        if not yf_sym or not zamanlar:
            continue
        bas = (min(zamanlar) - datetime.timedelta(days=10)).strftime("%Y-%m-%d")
        son = (max(zamanlar) + datetime.timedelta(days=HORIZON + 12)).strftime("%Y-%m-%d")
        try:
            dfw = yf.download(yf_sym, start=bas, end=son, interval="1d",
                              auto_adjust=True, progress=False, threads=False)
        except Exception as e:
            print(f"  [ml eval] {yf_sym} indirilemedi: {e}")
            continue
        if dfw is None or dfw.empty:
            continue
        for r in grup:
            try:
                sonuc = _sonuc(r, datetime.datetime.fromisoformat(r["timestamp"]), dfw,
                               float(r.get("atr_pct") or 0.0) or None)
            except Exception:
                sonuc = None
            if sonuc is None:
                hesap[kayit_anahtari(r)] = ""
                continue
            if sonuc[0] != r["eval"].split("|")[0].strip():
                uyusmaz += 1          # eski etiket korunur, getiri kullanılmaz
                hesap[kayit_anahtari(r)] = ""
                continue
            hesap[kayit_anahtari(r)] = f"{sonuc[2]:.4f}"
        time.sleep(0.3)

    n = 0
    with _LOG_LOCK:
        with open(PREDICTION_LOG, "r", encoding="utf-8") as f:
            okuyucu = csv.DictReader(f)
            alanlar = list(okuyucu.fieldnames or _LOG_FIELDS)
            rows = list(okuyucu)
        for r in rows:
            ev = r.get("eval") or ""
            k = kayit_anahtari(r)
            if k in hesap and len(ev.split("|")) == 2:
                r["eval"] = f"{ev}|{hesap[k]}"
                n += 1
        if n:
            atomic.write_csv(PREDICTION_LOG, alanlar, rows)
    if n:
        send_syslog(f"[ml eval] {n} eski değerlendirmeye gerçekleşen işlem getirisi eklendi"
                    + (f" ({uyusmaz} satırda bugünkü hesap kayıtlı etiketten farklı — "
                       f"etiket korundu, getirisi kullanılmayacak)" if uyusmaz else ""), "INFO")
    return {"eksik": len(eksik), "doldurulan": n, "uyusmaz": uyusmaz}


def _breakeven_precision() -> float:
    """VARSAYIMSAL başabaş: her kazanç tam TP'de, her kayıp tam SL'de biterse.
    15.11.2026'dan beri yalnız karşılaştırma için; asıl değer gerceklesen_basabas."""
    cost_units = TRANSACTION_COST_PCT / 0.02
    return (SL_ATR_MULT + cost_units) / (TP_ATR_MULT + SL_ATR_MULT)


def _etiket(r: dict) -> str:
    return (r.get("eval") or "").split("|")[0].strip()


def _cikis(r: dict) -> float | None:
    """Gerçekleşen işlem getirisi (eval'in 3. alanı); yoksa None."""
    parts = (r.get("eval") or "").split("|")
    if len(parts) < 3 or not parts[2].strip():
        return None
    try:
        return float(parts[2])
    except ValueError:
        return None


def gerceklesen_basabas(rows: list[dict], en_az: int = 30) -> dict:
    """
    Gerçekleşen kazanç ve kayıptan başabaş isabeti (15.11.2026).

    İsabet = UP / (UP + DOWN). Ortalama UP getirisi W, ortalama DOWN getirisi
    L (negatif) iken başabaş p·W + (1−p)·L = maliyet noktasıdır:
        p* = (maliyet − L) / (W − L)
    Eski formül W = +3 ATR, L = −2 ATR varsayıyordu (%42). Getirilerin büyüklüğü
    bariyer geometrisi ve süre çıkışlarıyla belirlenir, modelin AL deyip
    dememesiyle değil; bu yüzden AL alt kümesi (birkaç düzine) yerine bütün
    değerlendirilmiş tahminler kullanılır. Yetersizse basabas None.
    """
    up = [c for r in rows if _etiket(r) == "UP" and (c := _cikis(r)) is not None]
    dn = [c for r in rows if _etiket(r) == "DOWN" and (c := _cikis(r)) is not None]
    out = {"basabas": None, "ort_kazanc": None, "ort_kayip": None,
           "n_up": len(up), "n_down": len(dn), "maliyet": TRANSACTION_COST_PCT}
    if len(up) < en_az or len(dn) < en_az:
        return out
    w, l_ = float(np.mean(up)), float(np.mean(dn))
    if w <= l_:
        return out
    out.update(basabas=round((TRANSACTION_COST_PCT - l_) / (w - l_), 4),
               ort_kazanc=round(w, 4), ort_kayip=round(l_, 4))
    return out


_BOS_GUNLUK = pd.DataFrame(columns=["date", "spearman", "fazla10"])


def _gunluk(P: pd.DataFrame) -> pd.DataFrame:
    """gunluk_olcutler; hiçbir günde yeterli hisse yoksa boş çerçeve."""
    if P.empty:
        return _BOS_GUNLUK
    try:
        return gunluk_olcutler(P)
    except KeyError:                  # boş satır listesi → "date" kolonu yok
        return _BOS_GUNLUK


def siralama_olcutleri(rows: list[dict]) -> dict:
    """
    ASIL ÖLÇÜT (15.11.2026): model hisseleri doğru SIRALIYOR mu?

    Her gün p_up ile gerçekleşen 10 günlük getiri arasında Spearman; en yüksek
    skorlu %10'un o günün ortalamasına göre fazlası. Gölge sınavla (§4e) ve
    Faz 3 deneyiyle AYNI fonksiyonlar (gunluk_olcutler, nw — NW gecikme 9).
    AL isabetinden farkı: piyasanın yönünden bağımsız ve her gün 50 hisseyi
    kullanır; rejim kapısı açıkken de ölçülür.
    """
    kayit = []
    for r in rows:
        parts = (r.get("eval") or "").split("|")
        if len(parts) < 2:
            continue
        try:
            kayit.append({"date": kayit_anahtari(r)[1], "symbol": r.get("symbol"),
                          "skor": float(r["p_up"]), "ileri": float(parts[1])})
        except (KeyError, ValueError):
            continue
    g = _gunluk(pd.DataFrame(kayit))
    return {"gun": int(len(g)),
            "spearman": nw(g["spearman"]), "en_iyi_10_fazla": nw(g["fazla10"]),
            "ilk_gun": str(g["date"].min()) if len(g) else None,
            "son_gun": str(g["date"].max()) if len(g) else None}


def _era_stats(rows: list[dict]) -> dict:
    """
    Bir satır kümesi için AL precision + TABAN ÇİZGİSİ + lift + net getiri.
    Taban = TÜM değerlendirilen tahminlerin (AL+NÖTR) UP oranı — "model olmasa
    hepsini alsaydık" precision'ı. lift = model becerisinin canlı ölçüsü.

    profitable (15.11.2026): AL sinyallerinin maliyet sonrası ORTALAMA
    gerçekleşen getirisi > 0. Eskiden "isabet > %42" idi; %42 her kazancın
    tam TP'de bittiğini varsayıyordu ve %43,9 isabete "kârlı" diyordu — aynı
    dönemde kâğıt portföy zarardaydı. Nötr biten AL'ler de sayılır (işlem
    yine açılıp kapanır, maliyeti ödenir).
    """
    al_total = al_eval = al_correct = 0
    all_eval = all_up = 0
    for r in rows:
        actual = (r.get("eval") or "").split("|")[0].strip()
        if actual in ("UP", "DOWN"):
            all_eval += 1
            if actual == "UP":
                all_up += 1
        if r.get("rec_dir") == "BUY":
            al_total += 1
            if actual in ("UP", "DOWN"):
                al_eval += 1
                if actual == "UP":
                    al_correct += 1
    net = [c - TRANSACTION_COST_PCT for r in rows
           if r.get("rec_dir") == "BUY" and (c := _cikis(r)) is not None]
    out = {
        "al_signals": al_total, "al_evaluated": al_eval, "al_correct": al_correct,
        "al_precision": None, "evaluated_all": all_eval,
        "base_rate": None, "lift": None, "profitable": None,
        "al_net_n": len(net), "al_net_getiri": None,
    }
    if all_eval > 0:
        out["base_rate"] = round(all_up / all_eval, 4)
    if al_eval > 0:
        prec = al_correct / al_eval
        out["al_precision"] = round(prec, 4)
        if out["base_rate"] is not None:
            out["lift"] = round(prec - out["base_rate"], 4)
    if net:
        out["al_net_getiri"] = round(float(np.mean(net)), 5)
        out["profitable"] = bool(np.mean(net) > 0)
    return out


def rebuild_ml_stats() -> dict:
    """
    Log'dan canlı metrikler → live_accuracy.json.
    İki dönem: TÜM ZAMANLAR + MEVCUT ŞAMPİYON (eski modelin sinyalleri yeni
    modelin metriğini kirletmesin — 07/2026 xsec_rank geçişi sonrası kritik).
    """
    be_ideal = round(_breakeven_precision(), 4)
    champ_since = (champion_meta() or {}).get("trained_at") or None
    stats = {
        "horizon": HORIZON, "buy_threshold": BUY_THRESHOLD,
        "al_signals": 0, "al_evaluated": 0, "al_correct": 0,
        "al_precision": None, "evaluated_all": 0, "base_rate": None, "lift": None,
        "breakeven_precision": be_ideal, "breakeven_ideal": be_ideal,
        "breakeven_kaynak": "varsayım", "odeme": None, "profitable": None,
        "al_net_n": 0, "al_net_getiri": None, "siralama": None,
        "n_total": 0, "champion_since": champ_since, "champion": None,
        "last_eval": now_iso(),
    }
    if not PREDICTION_LOG.exists():
        ML_STATS_FILE.write_text(json.dumps(stats, ensure_ascii=False, indent=2))
        return stats

    with open(PREDICTION_LOG, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    stats["n_total"] = len(rows)

    # Tüm zamanlar (geriye dönük uyumlu üst-düzey alanlar)
    stats.update(_era_stats(rows))
    stats["siralama"] = siralama_olcutleri(rows)
    # Başabaş gerçekleşenden (15.11.2026); veri yetmezse varsayımsal değer kalır.
    gb = gerceklesen_basabas(rows)
    stats["odeme"] = gb
    if gb["basabas"] is not None:
        stats["breakeven_precision"] = gb["basabas"]
        stats["breakeven_kaynak"] = "gerçekleşen"

    # Mevcut şampiyon dönemi
    if champ_since:
        champ_rows = [r for r in rows if (r.get("timestamp") or "") >= champ_since]
        stats["champion"] = _era_stats(champ_rows)
        stats["champion"]["siralama"] = siralama_olcutleri(champ_rows)

    ML_DIR.mkdir(parents=True, exist_ok=True)
    ML_STATS_FILE.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    return stats


def sampiyon_karnesi() -> dict | None:
    """Şu anki modelin canlı AL karnesi: {"n", "dogru"}; henüz yoksa None."""
    try:
        c = json.loads(ML_STATS_FILE.read_text(encoding="utf-8")).get("champion") or {}
        n = int(c.get("al_evaluated") or 0)
        return {"n": n, "dogru": int(c.get("al_correct") or 0)} if n else None
    except Exception:
        return None


def canli_isabet_metni() -> str:
    """
    Analiz metnindeki canlı isabet cümlesi — yalnız ŞU ANKİ modelin karnesi.

    21.12.2026'ya kadar bütün modellerin toplamı yazılıyordu: "%43,9" emekli
    modellerden geliyordu, çalışan modelin 15 AL'inin hiçbiri tutmamıştı.
    """
    k = sampiyon_karnesi()
    return f"Bu modelin canlı AL isabeti (10 gün): {k['n']} sinyalden {k['dogru']} doğru" if k else ""


def now_iso() -> str:
    return datetime.datetime.utcnow().isoformat()


# ═════════════════════════════════════════════════════════════════════════════
#  KORUMALI ŞAMPİYON-RAKİP (Faz 4) — körü körüne retrain YOK
# ═════════════════════════════════════════════════════════════════════════════

def _gunluk_siralama(model, df: pd.DataFrame) -> pd.DataFrame:
    """Bir modelin test satırlarında günlük Spearman ve en iyi %10 fazlası
    (siralama_olcutleri ile aynı fonksiyon). `ileri` = 10g kapanış getirisi."""
    if model is None or len(df) == 0 or "ileri" not in df.columns:
        return _BOS_GUNLUK
    d = df[df["ileri"].notna()]
    if d.empty:
        return _BOS_GUNLUK
    return _gunluk(pd.DataFrame({"date": d["date"].values,
                                 "skor": model.predict_proba(d[FEATURE_NAMES])[:, 1],
                                 "ileri": d["ileri"].values}))


def terfi_karari(comparable: int, wins: int, fark: dict, n_gun: int,
                 sampiyon_var: bool = True) -> tuple[bool, str | None]:
    """
    Sıralama ölçütüyle terfi kararı (15.11.2026): (terfi, ret gerekçesi).

    fark = nw(günlük Spearman[rakip] − Spearman[şampiyon]), aynı günlerde.
    Rakip terfi eder ancak:
      • en az 2 karşılaştırılabilir pencere ve çoğunluğunda önde,
      • fark en az PROMOTE_MIN_GUN günde ölçülmüş,
      • ortalama fark > 0 ve Newey-West t ≥ PROMOTE_MIN_T.
    Simetrik: iki modelin mutlak düzeyine eşik yok; yalnız aynı günlerdeki fark.
    """
    if comparable < 2:
        return False, f"karşılaştırılabilir pencere {comparable} (en az 2 gerekiyor)"
    if wins * 2 <= comparable:
        return False, f"rakip {wins}/{comparable} pencerede önde — çoğunluk yok"
    if not sampiyon_var:
        return True, None
    if n_gun < PROMOTE_MIN_GUN:
        return False, f"sıralama farkı {n_gun} günde ölçüldü (en az {PROMOTE_MIN_GUN})"
    if fark.get("ort") is None or fark.get("t") is None:
        return False, "sıralama farkı ölçülemedi"
    if fark["ort"] <= 0 or fark["t"] < PROMOTE_MIN_T:
        return False, (f"sıralama farkı {fark['ort']:+.4f}, t {fark['t']:+.2f} "
                       f"(gereken > 0 ve t ≥ {PROMOTE_MIN_T:g}) — anlamlı değil")
    return True, None


def _al_precision_on(model, df: pd.DataFrame) -> tuple[float | None, int]:
    """Bir model + (feature+label) test seti üzerinde AL precision + AL sayısı.
    15.11.2026'dan beri terfi kaydında yalnız BİLGİ; karar terfi_karari'nda."""
    if len(df) == 0:
        return None, 0
    proba = model.predict_proba(df[FEATURE_NAMES])[:, 1]
    y = df["label"].astype(int).values
    al = proba >= BUY_THRESHOLD
    n = int(al.sum())
    if n == 0:
        return None, 0
    return float(y[al].mean()), n


def promote_if_better(test_window_days: int = 45) -> dict:
    """İlerleme sarmalayıcısı — asıl mantık _promote_if_better_inner'da.
    İç fonksiyonun 6 ayrı çıkışı var; karneyi tek noktada yazmak için sarıldı."""
    _ptok = progress.start("terfi")
    try:
        res = _promote_if_better_inner(test_window_days, _ptok)
    except Exception as e:
        progress.finish(_ptok, False, str(e))
        raise
    ok = "error" not in res
    msg = res.get("error") or res.get("reason") or (
        "rakip şampiyonu geçti — terfi etti" if res.get("decision") == "promoted"
        else "şampiyon korundu")
    progress.finish(_ptok, ok, str(msg))
    return res


def _promote_if_better_inner(test_window_days: int = 45,
                             _ptok: int | None = None) -> dict:
    """
    KORUMALI promosyon — DÜRÜST TERAZİ (07/2026 düzeltmesi).

    ═══ ESKİ HATA ═══
    Test pencereleri şampiyonun EĞİTİM ARALIĞININ İÇİNDEYDİ (şampiyon
    2026-06-24'e kadar eğitilmiş, pencereler Şubat–Haziran 2026). Şampiyon kendi
    ders kitabından sınava girip %73-93 gösteriyordu; oysa dürüst walk-forward
    skoru %51.1. Rakip out-of-sample olduğu için 20-40 puanlık bir handikapla
    yarışıyor ve YAPISAL OLARAK kazanamıyordu → 2/2 deneme reddedildi, model
    sonsuza kadar donuk kalacaktı. "Bilgisayarı açık tutmak modeli eğitmiyor"
    şikâyetinin kökü buydu.

    ═══ YENİ KURAL ═══
    Karşılaştırma YALNIZCA şampiyonun HİÇ GÖRMEDİĞİ tarihlerde yapılır
    (champion_meta.date_max sonrası). Böylece iki model de aynı pencerede
    out-of-sample olur — elma elmaya. O kadar taze veri yoksa hileli bir sonuç
    üretmek yerine dürüstçe "yetersiz" denir ve şampiyon korunur.

    Terfi şartları (15.11.2026: SIRALAMA ölçütü — terfi_karari):
      • Rakip pencerelerin ÇOĞUNLUĞUNDA günlük sıralama korelasyonunda önde
      • Bütün test günlerinde fark > 0 ve Newey-West t ≥ PROMOTE_MIN_T
    Eskiden: pencerelerin çoğunda +%2 AL isabeti ve ≥200 AL. AL isabeti
    piyasanın yönünü ölçüyordu ve iki model aynı tarifle eğitildiği için
    farkı gürültüydü; 03.11'de rakip iki pencerede +0,4/+0,7 puan öndeydi.

    ═══ KALDIRILAN ŞART (18.10.2026): "rakip isabeti ≥ %50" ═══
    Yalnız RAKİBE uygulanıyordu; şampiyonun kendi isabeti ne olursa olsun yerinde
    kalıyordu. AL isabeti büyük ölçüde piyasanın yönüne bağlı: 13.10'da düşen
    piyasada rakip %15,6, şampiyon %18,2 — hiçbir model %50'yi geçemezdi. Şart
    pratikte "terfi yalnız yükselen piyasada" demekti. Karar artık iki modelin
    AYNI pencerelerdeki farkıyla verilir; iki isabet ve başabaş bilgi olarak
    kaydedilir. Piyasa riskini rejim kapısı yönetir, terfi değil.
    """
    result = {"decision": "kept", "checked_at": now_iso()}

    # ── Şampiyonun veri kesim tarihi — dürüst terazinin dayanağı ──────────────
    cutoff_s = (champion_meta() or {}).get("date_max")
    if not cutoff_s:
        result.update(reason="şampiyon künyesinde date_max yok — dürüst karşılaştırma kurulamadı")
        _log_promotion(result)
        return result

    progress.update(_ptok, stage="veri hazırlanıyor")
    try:
        # Rank gün-içi hesaplandığı için cutoff bölmesinden ÖNCE uygulanması sızıntı yaratmaz.
        data = prepare_training(_load_training_data(rebuild=False))
        cache_max = pd.to_datetime(data["date"]).max().date()
        # Etiket HORIZON işlem günü ileri baktığı için en yeni etiketlenebilir
        # tarih ≈ bugün − ~16 takvim günü. Önbellek bunun gerisindeyse taze veri var.
        expected_max = datetime.date.today() - datetime.timedelta(days=int(round(HORIZON * 1.6)))
        stale_days = (expected_max - cache_max).days
        # İKİ sebeple tazele: (a) önbellek şampiyon kesimini hiç geçmiyor,
        # (b) önbellek bayat → fresh_days donar ve terfi ASLA mümkün olmaz
        #     (07/2026: koşul yalnız (a) idi, fresh_days 22'de takılı kalıyordu).
        # 03.11.2026: eşik 7 → 2 gün. 7 günlük tolerans, haftalık sınavın bir
        # önceki haftanın verisini YENİDEN kullanmasına yol açıyordu: 03.11 telafisi
        # 26.10'un birebir aynısını üretti (aynı pencereler, aynı %19,0).
        # 15.11.2026: sıralama ölçütü `ileri` (10g getiri) kolonunu ister;
        # eski önbellekte yoksa yeniden kurulur.
        if str(cache_max) <= cutoff_s or stale_days > 2 or "ileri" not in data.columns:
            send_syslog(f"[ml v3] Terfi için taze veri indiriliyor "
                        f"(önbellek {cache_max}, ~{stale_days} gün bayat)...", "INFO")
            progress.update(_ptok, stage="taze veri indiriliyor (birkaç dk sürebilir)")
            data = prepare_training(_load_training_data(rebuild=True))
    except Exception as e:
        result["error"] = f"veri yüklenemedi: {e}"
        _log_promotion(result)
        return result

    data = data.sort_values("date").reset_index(drop=True)
    dates = pd.to_datetime(data["date"])
    max_d = dates.max()
    cutoff = pd.Timestamp(cutoff_s)
    purge = pd.Timedelta(days=int(round(HORIZON * 1.6)) + 4)   # etiket sızıntı tamponu

    # ── Taze (şampiyonun görmediği) aralık yeterli mi? ───────────────────────
    fresh_days = int((max_d - cutoff).days)
    result.update(champion_cutoff=cutoff_s, data_max=str(max_d.date()),
                  fresh_days=fresh_days, min_fresh_days=PROMOTE_MIN_FRESH_DAYS,
                  balance="honest_oos")
    if fresh_days < PROMOTE_MIN_FRESH_DAYS:
        result.update(reason=(f"şampiyonun görmediği veri {fresh_days} gün "
                              f"(< {PROMOTE_MIN_FRESH_DAYS}) — dürüst karşılaştırma için yetersiz"))
        send_syslog(f"[ml v3] Terfi atlandı: taze veri {fresh_days} gün, "
                    f"en az {PROMOTE_MIN_FRESH_DAYS} gün gerekiyor (şampiyon korunuyor).", "INFO")
        _log_promotion(result)
        return result

    # Taze aralığı en fazla PROMOTE_WINDOWS parçaya böl (her pencere ≥ asgari uzunluk)
    n_win = max(1, min(PROMOTE_WINDOWS, fresh_days // PROMOTE_MIN_WINDOW_DAYS))
    win_len = fresh_days / n_win
    result["n_windows_planned"] = n_win

    champion = load_champion()
    windows = []
    chal_correct = chal_total = 0      # havuzlanmış rakip AL isabeti (bilgi)
    champ_correct = champ_total = 0    # aynı pencerelerde şampiyonunki (bilgi)
    wins = comparable = 0
    fark_serisi: list[float] = []      # günlük Spearman farkı, kronolojik
    chal_ic: list[float] = []
    champ_ic: list[float] = []

    for k in range(n_win):
        progress.update(_ptok, stage=f"pencere {k + 1}/{n_win}: rakip eğitilip sınanıyor",
                        done=k, total=n_win)
        # Pencereler ŞAMPİYON KESİMİNDEN SONRA, kronolojik sırada
        w_start = cutoff + pd.Timedelta(days=k * win_len)
        w_end   = cutoff + pd.Timedelta(days=(k + 1) * win_len)
        test  = data[(dates > w_start) & (dates <= w_end)]
        train = data[dates <= w_start - purge]
        if len(train) < 2000 or len(test) < 100:
            windows.append({"window": f"{w_start.date()}→{w_end.date()}",
                            "skipped": f"yetersiz veri (train={len(train)}, test={len(test)})"})
            continue

        challenger = train_model(train[FEATURE_NAMES], train["label"].astype(int), enforce_min=True)
        if challenger is None:
            windows.append({"window": f"{w_start.date()}→{w_end.date()}", "skipped": "rakip eğitilemedi"})
            continue

        rg = _gunluk_siralama(challenger, test)[["date", "spearman"]]
        if champion is not None:
            j = rg.merge(_gunluk_siralama(champion, test)[["date", "spearman"]],
                         on="date", suffixes=("_r", "_s")).dropna()
        else:
            j = rg.rename(columns={"spearman": "spearman_r"}).dropna()
            j["spearman_s"] = np.nan
        if j.empty:
            windows.append({"window": f"{w_start.date()}→{w_end.date()}",
                            "skipped": "sıralama ölçülemedi (≥20 hisseli test günü yok)"})
            continue

        fark = (j["spearman_r"] - j["spearman_s"]) if champion is not None else j["spearman_r"]
        win = bool(champion is None or fark.mean() > 0)
        comparable += 1
        wins += 1 if win else 0
        fark_serisi.extend(fark.tolist())
        chal_ic.extend(j["spearman_r"].tolist())
        champ_ic.extend(j["spearman_s"].dropna().tolist())

        # Bilgi: AL isabeti (eski ölçüt) — karara girmez.
        chal_prec, chal_n = _al_precision_on(challenger, test)
        champ_prec, champ_n = (_al_precision_on(champion, test) if champion is not None else (None, 0))
        if chal_prec is not None:
            chal_correct += int(round(chal_prec * chal_n))
            chal_total   += chal_n
        if champ_prec is not None:
            champ_correct += int(round(champ_prec * champ_n))
            champ_total   += champ_n
        windows.append({
            "window": f"{w_start.date()}→{w_end.date()}",
            "gun": int(len(j)),
            "challenger_ic": round(float(j["spearman_r"].mean()), 4),
            "champion_ic": (round(float(j["spearman_s"].mean()), 4)
                            if champion is not None else None),
            "ic_fark": round(float(fark.mean()), 4) if champion is not None else None,
            "challenger_precision": round(chal_prec, 4) if chal_prec is not None else None,
            "challenger_al_n": chal_n,
            "champion_precision": round(champ_prec, 4) if champ_prec is not None else None,
            "champion_al_n": champ_n,
            "challenger_wins": win,
        })

    pooled_prec = (chal_correct / chal_total) if chal_total > 0 else None
    champ_pooled = (champ_correct / champ_total) if champ_total > 0 else None
    fark_nw = nw(fark_serisi)
    result.update(
        windows=windows, n_windows=n_win, comparable_windows=comparable,
        challenger_wins=wins,
        olcut="siralama",
        test_gun=len(fark_serisi),
        ic_fark=fark_nw, challenger_ic=nw(chal_ic), champion_ic=nw(champ_ic),
        min_t=PROMOTE_MIN_T, min_gun=PROMOTE_MIN_GUN,
        # Bilgi (eski ölçüt): AL isabeti — karara girmez.
        pooled_precision=round(pooled_prec, 4) if pooled_prec is not None else None,
        pooled_al_n=chal_total,
        champion_pooled_precision=round(champ_pooled, 4) if champ_pooled is not None else None,
        test_window_days=test_window_days,
    )
    promote, neden = terfi_karari(comparable, wins, fark_nw, len(fark_serisi),
                                  sampiyon_var=champion is not None)
    if not promote:
        # 13.10'da 38 günlük taze veriyle yalnız 1 pencere kurulabildi — sonuç
        # ölçümden bağımsız olarak belliydi. Kayıt bunu açıkça söylesin.
        result["reason"] = neden + (f" · pencere ≥ {PROMOTE_MIN_WINDOW_DAYS} gün, "
                                    f"taze veri {fresh_days} gün" if comparable < 2 else "")

    if promote:
        # Rakibi TÜM veriyle yeniden eğit → yeni champion.
        new_champ = train_model(data[FEATURE_NAMES], data["label"].astype(int), enforce_min=True)
        if new_champ is not None:
            # Terfi = şampiyonun değişmesi. Eski şampiyon ARŞİVLENİR: rakip
            # canlıda kötü çıkarsa /admin/model-rollback ile geri dönülebilir.
            archived = registry.save_champion(new_champ, reason="terfi")
            _write_meta(new_champ, data, extra={"promoted_from_challenger": True,
                                                "olcut": "siralama",
                                                "ic_fark": fark_nw.get("ort"),
                                                "ic_fark_t": fark_nw.get("t"),
                                                "windows_won": f"{wins}/{comparable}"})
            result["decision"] = "promoted"
            if archived:
                result["previous_version"] = archived["version_id"]
            send_syslog(
                f"[ml v3] ✅ TERFİ (dürüst terazi): Rakip {wins}/{comparable} pencerede "
                f"hisseleri daha iyi sıraladı (şampiyonun görmediği {fresh_days} günlük veride, "
                f"{len(fark_serisi)} test günü, fark {(fark_nw.get('ort') or 0):+.4f}, "
                f"t {(fark_nw.get('t') or 0):+.2f}) → yeni champion eğitildi."
                + (f" Eski şampiyon arşivlendi: {archived['version_id']}" if archived else ""),
                "SUCCESS",
            )
        else:
            result.update(decision="kept", reason="yeni champion eğitilemedi")
    else:
        send_syslog(
            f"[ml v3] Promosyon RET (dürüst terazi, sıralama ölçütü): {result['reason']} "
            f"→ mevcut champion korunuyor.", "INFO",
        )

    _log_promotion(result)
    return result


def days_since_last_promotion_check() -> float | None:
    """
    Son terfi kontrolünün üstünden kaç gün geçti? Günlük yoksa None.
    Boot telafisi için: `schedule` kaçan işi TELAFİ ETMEZ — bilgisayar Pazar
    20:00'de kapalıysa haftalık terfi hiç çalışmaz ve kimse fark etmez
    (08/2026: kullanıcı "Pazar açmayı unuttum, eğitildi mi?" diye sordu).
    """
    try:
        if not PROMOTION_LOG.exists():
            return None
        last = None
        for line in PROMOTION_LOG.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                ts = json.loads(line).get("checked_at")
                if ts:
                    last = ts
            except Exception:
                continue
        if not last:
            return None
        return (datetime.datetime.utcnow() - datetime.datetime.fromisoformat(last)).total_seconds() / 86400.0
    except Exception:
        return None


def son_terfi_kontrolu() -> str | None:
    """Son terfi kontrolünün zamanı (checked_at, UTC ISO); günlük yoksa None."""
    try:
        if not PROMOTION_LOG.exists():
            return None
        son = None
        for line in PROMOTION_LOG.read_text(encoding="utf-8").splitlines():
            try:
                son = json.loads(line).get("checked_at") or son
            except Exception:
                continue
        return son
    except Exception:
        return None


def terfi_telafisi_gerekli(son_kontrol_utc: str | None,
                           simdi: datetime.datetime | None = None,
                           ofset: datetime.timedelta | None = None) -> bool:
    """
    Son kontrolden bu yana planlı bir Pazar 20:00 (yerel) geçtiyse True.

    03.11.2026: eskiden "son kontrol 7 günden eski mi" diye bakılıyordu. Pazar
    kaçıp son kontrol 7 günden yeniyse telafi bir sonraki açılışa ya da
    haftaya kalıyordu (01.11 kaçtı, son kontrol 26.10 → 7. günü beklemek
    gerekti). Sınav etiketi belli olmuş GEÇMİŞ veriyle çalışır; saatin önemi
    yok — kaçtığı anlaşılır anlaşılmaz yapılabilir.

    simdi: yerel saat; ofset: yerel − UTC (test için verilebilir).
    """
    if not son_kontrol_utc:
        return True
    simdi = simdi or datetime.datetime.now()
    if ofset is None:
        ofset = datetime.datetime.now() - datetime.datetime.utcnow()
    pazar = (simdi - datetime.timedelta(days=(simdi.weekday() - 6) % 7)).replace(
        hour=20, minute=0, second=0, microsecond=0)
    if pazar > simdi:
        pazar -= datetime.timedelta(days=7)
    try:
        son_yerel = datetime.datetime.fromisoformat(son_kontrol_utc[:19]) + ofset
    except ValueError:
        return True
    return son_yerel < pazar - datetime.timedelta(minutes=5)


def promotion_catchup() -> dict | None:
    """
    Kaçırılmış haftalık terfi kontrolünü telafi eder: son kontrolden bu yana
    planlı bir Pazar 20:00 geçtiyse promote_if_better çalıştırır.
    """
    son = son_terfi_kontrolu()
    if not terfi_telafisi_gerekli(son):
        print(f"[ml v3] Son planlı terfi sınavı yapılmış ({(son or '')[:16]}) — telafi gerekmiyor.")
        return None
    send_syslog(f"[ml v3] Planlı Pazar terfi sınavı kaçmış (son kontrol: "
                f"{(son or 'hiç')[:16]}) — şimdi telafi ediliyor.", "INFO")
    return promote_if_better()


def terfi_et_ve_yukle(model_holder: list, fn) -> dict | None:
    """
    Terfi işini çalıştırır; şampiyon değiştiyse çalışan döngünün modelini de
    günceller (03.11.2026). Eskiden haftalık terfi ve açılış telafisi yeni
    şampiyonu diske yazıyor ama bellekteki modeli değiştirmiyordu — yeni model
    ancak program yeniden başlayınca kullanılmaya başlıyordu.
    """
    res = fn()
    if res and res.get("decision") == "promoted":
        yeni = load_champion()
        if yeni is not None:
            model_holder[0] = yeni
            send_syslog("[ml v3] Yeni şampiyon çalışan döngüye yüklendi.", "SUCCESS")
    return res


def _log_promotion(result: dict):
    try:
        ML_DIR.mkdir(parents=True, exist_ok=True)
        with open(PROMOTION_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(result, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"[ml_live] promotion log yazılamadı: {e}")
