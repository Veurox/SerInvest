"""
Skor tablosu ve pozisyon boyutu (15.11.2026) — ağsız, diske yalnız tmp_path.

Sınanan:
  • Gerçekleşen işlem getirisi: kâğıt portföyün çıkış kuralıyla (bariyer
    fiyatı ya da ufuk sonu); etiket aynı fonksiyondan, ayrışamaz.
  • "Kârlı" artık AL başına ortalama net getiriden: %50 isabet + küçük
    kazanç/büyük kayıp eski kuralda "kârlı", yenisinde değil.
  • Başabaş gerçekleşen kazanç/kayıptan.
  • Asıl ölçüt sıralama: günlük Spearman, NW t.
  • Terfi kararı sıralama farkıyla.
  • Pozisyon boyutu sabit; I12 bu durumda FAIL değil WARN.
  • Eski değerlendirmelerin 3. alanı tamamlanır, etiket ve getiri değişmez.
"""
import csv
import json

import numpy as np
import pandas as pd
import pytest

import ml_live
from ml.config import (HORIZON, SABIT_POZISYON_PCT, SL_ATR_MULT, TP_ATR_MULT,
                       TRANSACTION_COST_PCT)
from ml.labels import triple_barrier_exit, triple_barrier_label

AP = 0.02
E = 100.0


def _duz(n=HORIZON, v=E):
    return np.full(n, v, dtype=float)


# ── Gerçekleşen işlem getirisi ───────────────────────────────────────────────

def test_tp_once_degerse_tp_getirisi():
    h = _duz(); h[3] = E * (1 + TP_ATR_MULT * AP) + 0.01
    assert triple_barrier_exit(E, h, _duz(), E, AP) == (1, pytest.approx(TP_ATR_MULT * AP))


def test_sl_once_degerse_sl_getirisi():
    lo = _duz(); lo[2] = E * (1 - SL_ATR_MULT * AP) - 0.01
    assert triple_barrier_exit(E, _duz(), lo, E, AP) == (0, pytest.approx(-SL_ATR_MULT * AP))


def test_ayni_gun_ikisi_sl():
    h, lo = _duz(), _duz()
    h[1] = E * 1.2
    lo[1] = E * 0.8
    assert triple_barrier_exit(E, h, lo, E, AP) == (0, pytest.approx(-SL_ATR_MULT * AP))


def test_sure_dolunca_kapanis_getirisi():
    # Bariyere değmedi, %3 yukarıda bitti: etiket UP ama getiri +%3, +%6 değil
    assert triple_barrier_exit(E, _duz(), _duz(), 103.0, AP) == (1, pytest.approx(0.03))
    assert triple_barrier_exit(E, _duz(), _duz(), 100.5, AP) == (-1, pytest.approx(0.005))


def test_gecersiz_giris():
    assert triple_barrier_exit(0.0, _duz(), _duz(), E, AP) == (-1, None)


def test_etiket_cikis_fonksiyonuyla_ayni():
    rng = np.random.default_rng(1)
    for _ in range(300):
        yol = E * np.cumprod(1 + rng.normal(0, 0.02, HORIZON))
        h, lo = yol * 1.01, yol * 0.99
        assert triple_barrier_label(E, h, lo, yol[-1], AP) == triple_barrier_exit(E, h, lo, yol[-1], AP)[0]


def test_sonuc_giris_bari_ve_pencere():
    gun = pd.bdate_range("2026-10-01", periods=HORIZON + 3)
    close = np.full(len(gun), E)
    close[HORIZON] = 103.0                           # giriş gün 0 → çıkış gün 10
    dfw = pd.DataFrame({"High": close, "Low": close, "Close": close}, index=gun)
    row = {"bar_gunu": "2026-10-01", "timestamp": "2026-10-01T15:40:00"}
    actual, ret, cikis, entry = ml_live._sonuc(row, pd.Timestamp("2026-10-01T15:40").to_pydatetime(), dfw, AP)
    assert (actual, entry) == ("UP", E)
    assert ret == pytest.approx(0.03) and cikis == pytest.approx(0.03)


# ── Kârlılık, başabaş ────────────────────────────────────────────────────────

def _al(etiket, ret, cikis, rec="BUY"):
    return {"rec_dir": rec, "eval": f"{etiket}|{ret:.4f}|{cikis:.4f}"}


def test_yuzde_elli_isabet_kucuk_kazanc_buyuk_kayip_karli_degil():
    """Eski kural: isabet %50 > %42 → kârlı. Kazançlar süre sonunda +%1, kayıplar SL'de −%4."""
    rows = [_al("UP", 0.01, 0.01)] * 10 + [_al("DOWN", -0.04, -0.04)] * 10
    s = ml_live._era_stats(rows)
    assert s["al_precision"] == 0.5
    assert s["al_net_getiri"] == pytest.approx(-0.015 - TRANSACTION_COST_PCT)
    assert s["profitable"] is False


def test_notr_biten_al_de_sayilir():
    rows = [_al("UP", 0.06, 0.06), _al("NEUTRAL", 0.0, 0.0)]
    s = ml_live._era_stats(rows)
    assert s["al_evaluated"] == 1 and s["al_net_n"] == 2
    assert s["al_net_getiri"] == pytest.approx(0.03 - TRANSACTION_COST_PCT)


def test_eski_iki_alanli_kayit_net_getiriye_girmez():
    s = ml_live._era_stats([{"rec_dir": "BUY", "eval": "UP|0.0300"}])
    assert s["al_precision"] == 1.0 and s["al_net_n"] == 0 and s["profitable"] is None


def test_gerceklesen_basabas():
    rows = ([{"eval": "UP|0.03|0.03"}] * 40 + [{"eval": "DOWN|-0.03|-0.03"}] * 40)
    b = ml_live.gerceklesen_basabas(rows)
    assert b["basabas"] == pytest.approx((TRANSACTION_COST_PCT + 0.03) / 0.06, abs=1e-4)
    assert b["basabas"] > ml_live._breakeven_precision()      # 1:1 ödeme → %42'den yüksek
    assert ml_live.gerceklesen_basabas(rows[:20] + rows[40:60])["basabas"] is None   # az örnek


# ── Sıralama ─────────────────────────────────────────────────────────────────

def _gunler(n_gun, n_sym, isaret=1.0, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for d in pd.bdate_range("2026-09-01", periods=n_gun):
        ileri = rng.normal(0, 0.05, n_sym)
        for i in range(n_sym):
            rows.append({"symbol": f"S{i}", "bar_gunu": d.strftime("%Y-%m-%d"),
                         "timestamp": d.strftime("%Y-%m-%dT15:40:00"),
                         "p_up": 0.5 + isaret * ileri[i], "eval": f"UP|{ileri[i]:.5f}|0.0"})
    return rows


def test_siralama_dogru_sirada_anlamli():
    s = ml_live.siralama_olcutleri(_gunler(30, 25))
    assert s["gun"] == 30
    assert s["spearman"]["ort"] == pytest.approx(1.0) and s["en_iyi_10_fazla"]["ort"] > 0


def test_siralama_az_hisseli_gun_sayilmaz():
    assert ml_live.siralama_olcutleri(_gunler(30, 10))["gun"] == 0
    assert ml_live.siralama_olcutleri([])["gun"] == 0


def test_gunluk_siralama_modelle():
    class M:
        def predict_proba(self, X):
            p = X["rsi"].to_numpy()
            return np.c_[1 - p, p]
    from ml.config import FEATURE_NAMES
    rng = np.random.default_rng(2)
    satir = []
    for d in pd.bdate_range("2026-09-01", periods=5):
        for i in range(25):
            f = {c: 0.5 for c in FEATURE_NAMES}
            f["rsi"] = float(rng.uniform())
            satir.append({**f, "date": d, "ileri": f["rsi"] - 0.5})
    g = ml_live._gunluk_siralama(M(), pd.DataFrame(satir))
    assert len(g) == 5 and (g["spearman"] > 0.99).all()
    assert ml_live._gunluk_siralama(M(), pd.DataFrame(satir).drop(columns="ileri")).empty


# ── Terfi kararı ─────────────────────────────────────────────────────────────

def _f(ort, t, n=40):
    return {"n": n, "ort": ort, "t": t}


@pytest.mark.parametrize("args,beklenen", [
    ((1, 1, _f(0.05, 5.0), 40), False),          # tek pencere
    ((3, 1, _f(0.05, 5.0), 40), False),          # çoğunluk yok
    ((2, 1, _f(0.05, 5.0), 40), False),          # 1/2 çoğunluk değil
    ((3, 2, _f(0.05, 5.0), 10), False),          # gün az
    ((3, 2, _f(0.01, 1.2), 40), False),          # anlamsız
    ((3, 3, _f(-0.01, -3.0), 40), False),        # geride
    ((3, 2, _f(None, None), 40), False),         # ölçülemedi
    ((3, 2, _f(0.02, 2.5), 40), True),
])
def test_terfi_karari(args, beklenen):
    terfi, neden = ml_live.terfi_karari(*args)
    assert terfi is beklenen and (neden is None) is beklenen


def test_sampiyon_yoksa_cogunluk_yeter():
    assert ml_live.terfi_karari(2, 2, _f(None, None), 0, sampiyon_var=False) == (True, None)


# ── Pozisyon boyutu ──────────────────────────────────────────────────────────

def test_boyut_sabit():
    assert ml_live._position_size(0.60, 0.5251) == SABIT_POZISYON_PCT
    assert ml_live._position_size(0.90, 0.99) == SABIT_POZISYON_PCT     # Kelly burada %10'du
    assert ml_live._position_size(0.50, 0.70) == 0.0


def test_kelly_secilirse_eski_davranis(monkeypatch):
    from ml.calibration import kelly_size
    monkeypatch.setattr(ml_live, "POZISYON_BOYUTU", "kelly")
    assert ml_live._position_size(0.60, 0.6425) == kelly_size(0.6425, ml_live.MAX_POSITION_PCT)


def test_i12_sabit_boyutta_warn(monkeypatch, tmp_path):
    import selftest
    rapor = tmp_path / "calibration_report.json"
    rapor.write_text(json.dumps({"status": "MISCALIBRATED", "n_days": 22,
                                 "day_level": {"observed_up": 0.184, "predicted_cal_p": 0.5249, "t": -7.24}}),
                     encoding="utf-8")
    pl = tmp_path / "predictions.csv"
    pl.write_text("timestamp,symbol,p_cal\n2026-11-13T15:40:00,A,0.52\n", encoding="utf-8")
    monkeypatch.setattr(selftest, "CALIB_REPORT_FILE", rapor)
    monkeypatch.setattr(selftest, "PREDICTION_LOG", pl)
    assert selftest.i12_calibrator_matches_reality(None)["status"] == "WARN"
    monkeypatch.setattr(selftest, "POZISYON_BOYUTU", "kelly")
    assert selftest.i12_calibrator_matches_reality(None)["status"] == "FAIL"


# ── Eski değerlendirmeleri tamamlama ─────────────────────────────────────────

def test_ucuncu_alan_tamamlanir_etiket_degismez(tmp_path, monkeypatch):
    pl = tmp_path / "predictions.csv"
    monkeypatch.setattr(ml_live, "PREDICTION_LOG", pl)
    monkeypatch.setattr(ml_live, "send_syslog", lambda *a, **k: None)
    monkeypatch.setattr(ml_live.time, "sleep", lambda *_: None)
    gun = pd.bdate_range("2026-10-01", periods=HORIZON + 3)
    close = np.full(len(gun), E)
    close[HORIZON] = 99.0
    lows = close.copy(); lows[4] = E * (1 - SL_ATR_MULT * AP) - 0.01    # gün 4'te stop
    dfw = pd.DataFrame({"High": close, "Low": lows, "Close": close}, index=gun)
    monkeypatch.setattr(ml_live.yf, "download", lambda *a, **k: dfw)

    satir = {k: "" for k in ml_live._LOG_FIELDS}
    satir.update(timestamp="2026-10-01T15:40:00", symbol="AAA", yf_sym="AAA.IS", p_up="0.6",
                 atr_pct=str(AP), bar_gunu="2026-10-01", eval="DOWN|-0.0100")
    celisen = dict(satir, symbol="CCC", yf_sym="CCC.IS", eval="UP|0.0123")   # bugünkü hesap DOWN diyor
    tam = dict(satir, symbol="BBB", yf_sym="BBB.IS", eval="DOWN|-0.0100|-0.0400")
    with open(pl, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=ml_live._LOG_FIELDS)
        w.writeheader()
        w.writerows([satir, celisen, tam])

    sonuc = ml_live.cikis_getirisi_doldur()
    assert sonuc == {"eksik": 2, "doldurulan": 2, "uyusmaz": 1}
    rows = list(csv.DictReader(open(pl, encoding="utf-8")))
    assert rows[0]["eval"] == f"DOWN|-0.0100|{-SL_ATR_MULT * AP:.4f}"   # etiket ve getiri aynen
    assert rows[1]["eval"] == "UP|0.0123|"                               # çelişen: getiri kullanılmaz
    assert rows[2]["eval"] == "DOWN|-0.0100|-0.0400"                     # zaten tamdı
    assert ml_live._cikis(rows[1]) is None
    assert ml_live.cikis_getirisi_doldur() == {"eksik": 0, "doldurulan": 0}
