"""
Günlük değişimin tabanı (21.12.2026) — ağa çıkmaz.
Çalıştırma: konteyner içinde `python -m pytest test_degisim.py`
"""
import datetime as dt

import pandas as pd

import main as M


def _df(ciftler):
    return pd.DataFrame({"Close": [f for _, f in ciftler], "Open": [f for _, f in ciftler]},
                        index=pd.to_datetime([g for g, _ in ciftler]))


ASTOR = _df([("2026-12-17", 157.4), ("2026-12-18", 162.1), ("2026-12-21", 145.9)])


def test_onceki_kapanis_son_bardan_onceki_gun():
    assert M.onceki_kapanis(ASTOR) == 162.1


def test_gun_verilince_o_gunden_onceki():
    assert M.onceki_kapanis(ASTOR, dt.date(2026, 12, 18)) == 157.4
    # Günlük seri bugünün barını henüz içermiyorsa son kapanış taban olur.
    assert M.onceki_kapanis(ASTOR.iloc[:2], dt.date(2026, 12, 21)) == 162.1


def test_bos_bar_atlanir():
    # Borsa kapalıyken Yahoo son satırı boş gönderebiliyor.
    df = _df([("2026-12-17", 157.4), ("2026-12-18", 162.1), ("2026-12-21", float("nan"))])
    assert M.onceki_kapanis(df) == 157.4


def test_taban_yoksa_none():
    assert M.onceki_kapanis(None) is None
    assert M.onceki_kapanis(_df([("2026-12-21", 145.9)])) is None


def test_mesaj_onceki_kapanisi_tasir():
    m = M.build_message("ASTOR", "BIST", ASTOR, {})
    assert m["prev_close"] == 162.1
    assert round(m["close"] / m["prev_close"] - 1, 4) == -0.0999      # taban


def test_gunluk_grafik_degisimi_onceki_kapanisa_gore(monkeypatch):
    seans = pd.DataFrame({k: [145.9, 145.9] for k in ("Open", "High", "Low", "Close", "Volume")},
                         index=pd.to_datetime(["2026-12-21 09:55+03:00", "2026-12-21 13:05+03:00"]))
    monkeypatch.setattr(M.yf, "download", lambda *a, **k: seans.copy())
    monkeypatch.setattr(M, "fetch_ohlcv", lambda *a, **k: ASTOR)
    M._CHART_CACHE.clear(); M._GUNLUK_CACHE.clear()
    c = M.chart_app.test_client()
    j = c.get("/chart/ASTOR?tf=1D").get_json()
    assert j["base"] == 162.1 and j["base_date"] == "2026-12-18" and round(j["change_pct"], 2) == -9.99
    # Taban alınamazsa sayı uydurulmaz.
    M._CHART_CACHE.clear(); M._GUNLUK_CACHE.clear()
    monkeypatch.setattr(M, "fetch_ohlcv", lambda *a, **k: None)
    assert c.get("/chart/ASTOR?tf=1D").get_json()["change_pct"] is None


# ── 1 hafta / 1 ay / 1 yıl / 5 yıl: taban dönem başındaki kapanış ────────────

UZUN = _df([("2026-11-19", 40.0), ("2026-11-20", 41.0), ("2026-11-23", 38.0),
            ("2026-12-14", 42.0), ("2026-12-18", 44.0), ("2026-12-21", 45.0)])


def test_donem_tabani_donem_basindaki_son_kapanis():
    gun = dt.date(2026, 12, 21)
    # 21 Kasım cumartesi → 20 Kasım cumanın kapanışı; 23 Kasım'ın barı DEĞİL.
    assert M.donem_tabani(UZUN, gun, "1M") == (41.0, dt.date(2026, 11, 20))
    assert M.donem_tabani(UZUN, gun, "1W") == (42.0, dt.date(2026, 12, 14))
    assert M.donem_tabani(UZUN, gun, "1Y") is None      # o kadar geçmiş yok
    assert M.donem_tabani(None, gun, "1M") is None


def _grafik(monkeypatch, barlar, gunluk, tf):
    monkeypatch.setattr(M.yf, "download", lambda *a, **k: barlar.copy())
    monkeypatch.setattr(M, "fetch_ohlcv", lambda *a, **k: gunluk)
    M._CHART_CACHE.clear(); M._GUNLUK_CACHE.clear()
    return M.chart_app.test_client().get(f"/chart/ASTOR?tf={tf}").get_json()


def test_kisa_gecmis_isaretlenir(monkeypatch):
    """Beş yıllık geçmişi olmayan hissede taban ilk kapanış, ekran tarihi yazar."""
    j = _grafik(monkeypatch, UZUN, UZUN, "5Y")
    assert j["short_history"] and j["base"] == 40.0 and j["base_date"] == "2026-11-19"


def test_bes_yillik_grafigin_son_noktasi_guncel(monkeypatch):
    haftalik = _df([("2026-12-07", 41.0), ("2026-12-14", 44.0)])   # 21.12 haftası yok
    j = _grafik(monkeypatch, haftalik, UZUN, "5Y")
    assert j["last"] == 45.0 and len(j["points"]) == 3
    # Hafta ortası: barın damgası pazartesi, kapanış cumanın — dönem cumadan sayılır.
    j = _grafik(monkeypatch, _df([("2026-12-14", 43.0)]), UZUN.iloc[:5], "5Y")
    assert j["last"] == 44.0 and j["points"][-1]["t"] == int(pd.Timestamp("2026-12-18").timestamp() * 1000)
    icinde = _df([("2026-12-14", 44.0), ("2026-12-21", 44.5)])     # hafta var, eski
    j = _grafik(monkeypatch, icinde, UZUN, "5Y")
    assert j["last"] == 45.0 and len(j["points"]) == 2


def test_abd_gunluk_barinin_gunu_kaymaz(monkeypatch):
    g = _df([("2026-09-17", 90.0), ("2026-09-18", 100.0), ("2026-12-18", 110.0)])
    monkeypatch.setattr(M.yf, "download", lambda *a, **k: g.copy())
    monkeypatch.setattr(M, "fetch_ohlcv", lambda *a, **k: g)
    M._CHART_CACHE.clear(); M._GUNLUK_CACHE.clear()
    j = M.chart_app.test_client().get("/chart/SP500?tf=3M").get_json()
    assert j["base_date"] == "2026-09-18" and round(j["change_pct"], 2) == 10.0
