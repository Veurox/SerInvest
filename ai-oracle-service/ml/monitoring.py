"""
SerInvest ML v4 — Drift Monitörü + Kalibrasyon Takibi (Faz 4)
==============================================================
İki günlük sağlık kontrolü:

1. VERİ KAYMASI (PSI): Eğitim tabanının HAM özellik dağılımı vs son 30 günün
   canlı dağılımı. xsec-rank özellikler tanım gereği uniform olduğundan PSI
   HAM değerlerde ölçülür. Drift otomatik retrain TETİKLEMEZ (körü körüne
   retrain yok ilkesi) — syslog uyarısı + admin raporu üretir; karar insanın
   (veya Pazar korumalı promosyonun).

2. KALİBRASYON TAKİBİ: Canlı tahminlerde (predictions.csv, değerlendirilmiş)
   "model %X dedi → gerçekte %kaç çıktı" güvenilirlik tablosu + Brier/ECE.
   Kalibratör eskidiyse (canlı eğri WF eğrisinden saptıysa) burada görünür.

Her ikisi de veri yokken zarifçe "yetersiz veri" der — asla hata fırlatmaz.
"""
import csv
import datetime
import json

import numpy as np
import pandas as pd

import ml.atomic as atomic
from ml.config import (
    CALIB_REPORT_FILE,
    CALIBRATOR_META_FILE,
    DRIFT_REPORT_FILE,
    DRIFT_WINDOW_DAYS,
    FEATURE_LOG_FILE,
    FEATURE_LOG_MAX_DAYS,
    FEATURE_NAMES,
    ML_DIR,
    PREDICTION_LOG,
    PSI_ALERT,
    PSI_WATCH,
    TRAIN_CACHE,
)

MIN_LIVE_ROWS  = 200    # PSI için asgari canlı satır

# Kalibrasyon (ECE) için asgari değerlendirilmiş tahmin.
# 07/2026 bulgusu: eşik 30'du ve n=38'de "KALİBRASYON SAPMIŞ (ECE 0.151)" alarmı
# verdi. Oysa 5 bin'e bölününce bin başına ~7 örnek düşüyordu; n=8'de oranın
# standart hatası ~0.17 — gözlenen ±0.16-0.22 sapmalar tamamen yazı-tura gürültüsü.
# Anlamlı ECE için bin başına ~30 örnek gerekir → 5 bin × 30 = 150.
MIN_EVAL_ROWS  = 150

# 08/2026 bulgusu — SATIR EŞİĞİ YETMEZ, GÜN EŞİĞİ DE GEREKİR. n=401 satır
# MIN_EVAL_ROWS'u rahatça geçiyordu ama yalnızca 10 güne yayılıyordu: aynı günün
# 50 sembolü aynı piyasa hareketini paylaşır, bağımsız gözlem değildir. Kalibrasyon
# kararı artık gün ORTALAMALARI üzerinde t-testi ile veriliyor; df = n_days − 1
# olduğu için kullanışlı bir test en az ~10 gün ister.
MIN_EVAL_DAYS  = 10

# 07/2026 bulgusu — SATIR SAYISI YANILTICI: aynı günün 50 sembolü bağımsız gözlem
# değildir. Piyasa-geneli özellikler (usdtry_ret5 gibi) tüm sembollerde AYNI değeri
# taşır → 400 satır ama yalnızca 8 bağımsız gözlem. 8 günlük canlı pencereyi 747
# günlük (3 yıl, tüm rejimler) eğitim tabanıyla kıyaslamak yapısal olarak devasa PSI
# üretir (usdtry_ret5 PSI 4.93 = yanlış alarm). Anlamlı birim GÜN'dür.
MIN_LIVE_DAYS  = 20     # ≈1 işlem ayı — altındaysa DRIFT kararı verilmez (COLLECTING)


# ═════════════════════════════════════════════════════════════════════════════
#  HAM ÖZELLİK LOGU (her analiz döngüsünde çağrılır)
# ═════════════════════════════════════════════════════════════════════════════

def log_features(raw_feats: dict, gun: str | None = None, an: str | None = None) -> None:
    """
    Günün ham özellik fotoğrafını loglar. Gün+sembol başına TEK satır
    (aynı gün tekrar döngüde üzerine yazılır); FEATURE_LOG_MAX_DAYS kayan pencere.
    raw_feats: {sym: feat_dict} — fetch_snapshot'ın HAM çıktısı (rank ÖNCESİ).

    gun / an (03.11.2026): geriye dönük kayıt geçmiş bir günün fotoğrafını o
    günün tarihi ve tahmin satırıyla AYNI zaman damgasıyla yazar. Verilmezse şimdi.
    """
    # UTC gün bazı — predictions.csv ile AYNI olmak ZORUNDA (08/2026 bulgusu:
    # burası yerel (TZ+03), predictions UTC kullanıyordu; 00:00-03:00 TR arasında
    # iki log FARKLI güne yazıyor, karşılaştırma ve gün sayımı bozuluyordu).
    now = datetime.datetime.utcnow()
    today = gun or now.date().isoformat()
    stamp = an or now.isoformat(timespec="seconds")
    # `ts` = fotoğrafın alındığı AN. 08/2026 bulgusu: günde birden çok döngü
    # çalıştığı için (30 dk'da bir) yalnız `date` ile hangi döngüye ait olduğu
    # bilinemiyordu; I2 bir döngünün özelliklerini başka bir döngünün tahminiyle
    # eşleştirip sahte "train/serve sapması" İHLALİ üretiyordu.
    fields = ["date", "ts", "symbol"] + FEATURE_NAMES

    rows = []
    if FEATURE_LOG_FILE.exists():
        cutoff = (datetime.datetime.utcnow().date()
                  - datetime.timedelta(days=FEATURE_LOG_MAX_DAYS)).isoformat()
        # Yalnız BU ÇAĞRIDA loglanan sembollerin bugünkü satırı değişir.
        # Eskiden bugünün TÜM satırları silinip yeniden yazılıyordu; bar
        # kapısından sonra bazı semboller loglanmayabildiği için (25.09.2026)
        # o davranış, geçen turun doğru satırlarını da silerdi.
        yeni = set(raw_feats)
        with open(FEATURE_LOG_FILE, "r", encoding="utf-8") as f:
            rows = [r for r in csv.DictReader(f)
                    if r.get("date", "") >= cutoff
                    and not (r.get("date") == today and r.get("symbol") in yeni)]

    for sym, feat in raw_feats.items():
        row = {"date": today, "ts": stamp, "symbol": sym}
        for k in FEATURE_NAMES:
            try:
                v = feat.get(k)
                row[k] = round(float(v), 6) if v is not None and np.isfinite(float(v)) else ""
            except Exception:
                row[k] = ""
        rows.append(row)

    rows.sort(key=lambda r: (r.get("date", ""), r.get("ts", "")))   # geriye dönük gün araya girer
    FEATURE_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_csv(FEATURE_LOG_FILE, fields, rows)   # yarım yazım = bozuk log


# ═════════════════════════════════════════════════════════════════════════════
#  PSI DRIFT RAPORU
# ═════════════════════════════════════════════════════════════════════════════

def _psi(baseline: np.ndarray, live: np.ndarray, n_bins: int = 10) -> float | None:
    """Population Stability Index — baseline kantil bin'leriyle."""
    baseline = baseline[np.isfinite(baseline)]
    live = live[np.isfinite(live)]
    if len(baseline) < 100 or len(live) < 30:
        return None
    edges = np.quantile(baseline, np.linspace(0, 1, n_bins + 1))
    edges[0], edges[-1] = -np.inf, np.inf
    b_pct = np.histogram(baseline, bins=edges)[0] / len(baseline)
    l_pct = np.histogram(live, bins=edges)[0] / len(live)
    # Sıfır oranlar log'u patlatmasın
    b_pct = np.clip(b_pct, 1e-4, None)
    l_pct = np.clip(l_pct, 1e-4, None)
    return float(np.sum((l_pct - b_pct) * np.log(l_pct / b_pct)))


def compute_drift() -> dict:
    """
    Eğitim tabanı (TRAIN_CACHE, ham) vs son DRIFT_WINDOW_DAYS canlı özellik.
    Rapor DRIFT_REPORT_FILE'a yazılır ve döndürülür.
    """
    report = {
        "computed_at": datetime.datetime.utcnow().isoformat(),
        "status": "NO_DATA", "features": [], "top_drifted": [],
        "n_live": 0, "window_days": DRIFT_WINDOW_DAYS,
        "thresholds": {"watch": PSI_WATCH, "alert": PSI_ALERT},
        # UI eşikleri SABİT YAZMASIN diye gönderiliyor (07/2026: arayüzde "600/200"
        # yazıyordu ama asıl engel gün şartıydı → tamamlanmış gibi görünüyordu).
        "min_rows": MIN_LIVE_ROWS, "min_days": MIN_LIVE_DAYS,
    }
    try:
        if not TRAIN_CACHE.exists() or not FEATURE_LOG_FILE.exists():
            report["message"] = "eğitim önbelleği veya özellik logu yok"
            atomic.write_json(DRIFT_REPORT_FILE, report)
            return report

        base = pd.read_csv(TRAIN_CACHE, usecols=lambda c: c in FEATURE_NAMES or c == "date")
        cutoff = (datetime.datetime.utcnow().date()   # UTC — feature_log ile aynı baz
                  - datetime.timedelta(days=DRIFT_WINDOW_DAYS)).isoformat()
        live = pd.read_csv(FEATURE_LOG_FILE)
        live = live[live["date"] >= cutoff]
        report["n_live"] = int(len(live))
        n_days = int(live["date"].nunique()) if len(live) else 0
        report["n_live_days"] = n_days

        # İKİ kapı: yeterli satır VE yeterli BAĞIMSIZ GÜN (bkz. MIN_LIVE_DAYS notu)
        if len(live) < MIN_LIVE_ROWS or n_days < MIN_LIVE_DAYS:
            report["status"] = "COLLECTING"
            report["message"] = (f"canlı örnek birikiyor ({len(live)}/{MIN_LIVE_ROWS} satır, "
                                 f"{n_days}/{MIN_LIVE_DAYS} gün)")
            atomic.write_json(DRIFT_REPORT_FILE, report)
            return report

        # Piyasa-geneli özellikler (gün içinde tüm sembollerde aynı) — bunlarda
        # bağımsız gözlem = GÜN sayısı; günlük tek değere indirgeyip öyle kıyasla.
        market_wide = set()
        try:
            for name in FEATURE_NAMES:
                if name in live.columns and live.groupby("date")[name].nunique().max() == 1:
                    market_wide.add(name)
        except Exception:
            pass
        report["market_wide_features"] = sorted(market_wide)

        feats = []
        for name in FEATURE_NAMES:
            if name not in base.columns or name not in live.columns:
                continue
            if name in market_wide and "date" in base.columns:
                # günlük seriye indirge (her iki tarafta da) → elma-elma karşılaştırma
                b = pd.to_numeric(base.groupby("date")[name].first(), errors="coerce").to_numpy(dtype=float)
                l = pd.to_numeric(live.groupby("date")[name].first(), errors="coerce").to_numpy(dtype=float)
            else:
                b = base[name].to_numpy(dtype=float)
                l = pd.to_numeric(live[name], errors="coerce").to_numpy(dtype=float)
            psi = _psi(b, l)
            if psi is None:
                continue
            status = "DRIFT" if psi > PSI_ALERT else "WATCH" if psi > PSI_WATCH else "OK"
            feats.append({"feature": name, "psi": round(psi, 4), "status": status})

        feats.sort(key=lambda x: -x["psi"])
        report["features"] = feats
        report["top_drifted"] = [f for f in feats if f["status"] != "OK"][:5]
        n_drift = sum(1 for f in feats if f["status"] == "DRIFT")
        n_watch = sum(1 for f in feats if f["status"] == "WATCH")
        report["status"] = "DRIFT" if n_drift > 0 else "WATCH" if n_watch > 0 else "OK"
        report["message"] = f"{n_drift} DRIFT, {n_watch} İZLE / {len(feats)} özellik"
    except Exception as e:
        report["status"] = "ERROR"
        report["message"] = str(e)
    atomic.write_json(DRIFT_REPORT_FILE, report)
    return report


# ═════════════════════════════════════════════════════════════════════════════
#  KALİBRASYON TAKİBİ (canlı güvenilirlik)
# ═════════════════════════════════════════════════════════════════════════════

def calibration_report(n_bins: int = 5) -> dict:
    """
    predictions.csv'nin DEĞERLENDİRİLMİŞ satırlarından canlı güvenilirlik eğrisi:
    ham p bin'i → (öngörülen kalibre p, gözlenen UP oranı) + Brier + ECE.
    NEUTRAL sonuçlar (bariyer belirsiz) dışlanır — eğitim tanımıyla tutarlı.
    """
    report = {
        "computed_at": datetime.datetime.utcnow().isoformat(),
        "status": "NO_DATA", "n_evaluated": 0, "n_days": 0, "bins": [],
        "brier": None, "ece": None, "day_level": None,
        "min_required": MIN_EVAL_ROWS,   # UI sabit yazmasın (bkz. compute_drift notu)
        "min_days": MIN_EVAL_DAYS,
    }
    try:
        if not PREDICTION_LOG.exists():
            atomic.write_json(CALIB_REPORT_FILE, report)
            return report
        # KAPSAM: yalnız MEVCUT kalibratörün ürettiği tahminler (17.08.2026).
        # I11'in RISK_FILTER_SINCE deseninin aynısı: kalibratör tazelendikten
        # sonra eski kalibratörün tahminlerini yenisinin suçu gibi saymak hem
        # yanlış hem düzeltilemez olur — eski satırların p_cal'i eski eğriden.
        # fitted_at yoksa kısıt uygulanmaz (kalibratörsüz kimlik fallback).
        fitted_at = ""
        try:
            if CALIBRATOR_META_FILE.exists():
                fitted_at = json.loads(
                    CALIBRATOR_META_FILE.read_text(encoding="utf-8")
                ).get("fitted_at") or ""
        except Exception:
            fitted_at = ""
        report["calibrator_fitted_at"] = fitted_at or None

        p_raw, p_cal, y, days = [], [], [], []
        n_pre_fit = 0
        with open(PREDICTION_LOG, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                ev = (r.get("eval") or "").split("|")[0].strip()
                if ev not in ("UP", "DOWN"):
                    continue
                ts = r.get("timestamp") or ""
                if fitted_at and ts < fitted_at:
                    n_pre_fit += 1
                    continue
                try:
                    p_raw.append(float(r["p_up"]))
                    pc = r.get("p_cal")
                    p_cal.append(float(pc) if pc not in (None, "") else float(r["p_up"]))
                    y.append(1 if ev == "UP" else 0)
                    days.append(ts[:10])
                except Exception:
                    continue
        report["n_pre_fit_excluded"] = n_pre_fit

        n = len(y)
        report["n_evaluated"] = n
        if n < MIN_EVAL_ROWS:
            report["status"] = "COLLECTING"
            ek = (f" — kalibratör {fitted_at[:10]} tarihinde tazelendi, eski "
                  f"kalibratörün {n_pre_fit} tahmini kapsam dışı") if n_pre_fit else ""
            report["message"] = f"değerlendirilmiş tahmin birikiyor ({n}/{MIN_EVAL_ROWS}){ek}"
            atomic.write_json(CALIB_REPORT_FILE, report)
            return report

        P_raw, P_cal, Y = np.array(p_raw), np.array(p_cal), np.array(y)
        report["brier"] = round(float(np.mean((P_cal - Y) ** 2)), 4)

        edges = np.quantile(P_raw, np.linspace(0, 1, n_bins + 1))
        ece, bins = 0.0, []
        for i in range(n_bins):
            lo, hi = float(edges[i]), float(edges[i + 1])
            m = (P_raw >= lo) & (P_raw <= hi if i == n_bins - 1 else P_raw < hi)
            if m.sum() == 0:
                continue
            pred, obs = float(P_cal[m].mean()), float(Y[m].mean())
            ece += (m.sum() / n) * abs(pred - obs)
            bins.append({
                "raw_p_range": [round(lo, 3), round(hi, 3)], "n": int(m.sum()),
                "predicted_cal_p": round(pred, 4), "observed_up": round(obs, 4),
                "gap": round(obs - pred, 4),
            })
        report["bins"] = bins
        report["ece"] = round(float(ece), 4)

        # ── GÜN DÜZEYİ TEST (08/2026 denetim düzeltmesi) ─────────────────────
        # ECE 401 tahmini BAĞIMSIZ sayıyordu; oysa bunlar 10 güne yayılıyor ve
        # aynı gün içindeki 50 sembol aynı piyasa hareketini paylaşıyor. Havuzlanmış
        # ECE bu yüzden anlamlılığı şişirir — MODEL_KANIT.md §1'de aynı hata
        # "en yüksek güven çeyreği en kötü" gibi yanlış bir sonuç doğurmuştu.
        # Karar artık gün ORTALAMALARI üzerinden veriliyor: her gün bir gözlem.
        by_day: dict[str, list[int]] = {}
        by_day_p: dict[str, list[float]] = {}
        for d, yi, pi in zip(days, y, p_cal):
            by_day.setdefault(d, []).append(yi)
            by_day_p.setdefault(d, []).append(pi)
        rates = [float(np.mean(v)) for _, v in sorted(by_day.items())]
        n_days = len(rates)
        report["n_days"] = n_days
        # İki taraf AYNI şekilde toplanır: gözlenen taraf gün ortalamalarının
        # ortalaması; kalibratör tarafı da öyle. Havuzlanmış satır ortalamasıyla
        # kıyaslamak elma-armut olur (günlük satır sayısı 37-45 arası oynuyor;
        # fark küçük ama karşılaştırmanın tanımı simetrik olmalı).
        cal_mean = float(np.mean([float(np.mean(v))
                                  for _, v in sorted(by_day_p.items())]))

        if n_days < MIN_EVAL_DAYS:
            report["status"] = "COLLECTING"
            report["message"] = (f"bağımsız gün birikiyor ({n_days}/{MIN_EVAL_DAYS}) — "
                                 f"{n} tahmin var ama aynı günün sembolleri bağımsız değil")
            atomic.write_json(CALIB_REPORT_FILE, report)
            return report

        obs = float(np.mean(rates))
        sd = float(np.std(rates, ddof=1)) if n_days > 1 else 0.0
        se_day = sd / (n_days ** 0.5)
        # TABAN: standart hata, altındaki gözlemlerin yazı-tura gürültüsünden
        # KÜÇÜK olamaz. Günlerin oranı birebir aynı çıktığında (küçük örneklemde
        # olağan) sd kayan nokta artığı kadar kalıyor, se ~1e-17 oluyor ve t
        # 1e14'e patlayıp her farkı "sapma" ilan ediyordu. Binom tabanı bunu keser;
        # kümelenme varsa se_day zaten tabandan büyük olur ve taban devreye girmez.
        se_binom = ((obs * (1.0 - obs) / n) ** 0.5) if 0.0 < obs < 1.0 else 0.0
        se = max(se_day, se_binom)
        t = (obs - cal_mean) / se if se > 0 else 0.0
        report["day_level"] = {
            "observed_up": round(obs, 4), "predicted_cal_p": round(cal_mean, 4),
            "sd": round(sd, 4), "se": round(se, 4), "t": round(t, 2),
            "gap": round(obs - cal_mean, 4),
        }
        # |t| > 2 → sapma gün gürültüsüyle açıklanamıyor; WF yeniden çalıştırılmalı.
        report["status"] = "MISCALIBRATED" if abs(t) > 2.0 else "OK"
        report["message"] = (
            f"gün düzeyi: gözlenen %{obs*100:.1f} · kalibratör %{cal_mean*100:.1f} "
            f"(t={t:+.2f}, {n_days} gün) — "
            f"{'kalibratörü tazele (walk-forward)' if abs(t) > 2.0 else 'kalibrasyon sağlıklı'}"
            f" · havuzlanmış ECE {ece:.3f} (n={n}, anlamlılık için KULLANILMAZ)")
    except Exception as e:
        report["status"] = "ERROR"
        report["message"] = str(e)
    atomic.write_json(CALIB_REPORT_FILE, report)
    return report


# ═════════════════════════════════════════════════════════════════════════════
#  GÜNLÜK KOŞUCU (main.py schedule 19:20)
# ═════════════════════════════════════════════════════════════════════════════

def run_daily_checks(send_syslog=None) -> dict:
    """
    Drift + kalibrasyon raporlarını üretir; sonucu syslog'a düşürür.

    HER durumda log basar (07/2026 bulgusu: COLLECTING durumunda sessiz kalıyordu →
    "monitör çalıştı mı, çöktü mü?" ayırt edilemiyordu). Sessizlik ≠ sağlıklı.
    """
    drift = compute_drift()
    calib = calibration_report()
    if send_syslog is not None:
        try:
            ds, cs = drift.get("status"), calib.get("status")
            if ds == "DRIFT":
                tops = ", ".join(f"{f['feature']}={f['psi']}" for f in drift["top_drifted"][:3])
                send_syslog(f"[monitör] ⚠ VERİ KAYMASI: {drift['message']} — {tops}. "
                            f"Retrain kararı korumalı promosyonda.", "WARN")
            if cs == "MISCALIBRATED":
                send_syslog(f"[monitör] ⚠ KALİBRASYON SAPMIŞ: {calib['message']}", "WARN")
            if ds in ("ERROR",) or cs in ("ERROR",):
                send_syslog(f"[monitör] ✗ HATA — drift: {drift.get('message')} | "
                            f"kalibrasyon: {calib.get('message')}", "ERROR")
            elif ds == "OK" and cs == "OK":
                send_syslog("[monitör] Günlük sağlık: drift OK, kalibrasyon OK.", "INFO")
            elif ds not in ("DRIFT",) and cs not in ("MISCALIBRATED",):
                # COLLECTING / NO_DATA — henüz karar verilemiyor ama ÇALIŞTIĞI görünsün
                send_syslog(f"[monitör] Sağlık kontrolü çalıştı — drift: {ds} "
                            f"({drift.get('message')}) | kalibrasyon: {cs} "
                            f"({calib.get('message')})", "INFO")
        except Exception:
            pass
    return {"drift": drift, "calibration": calib}
