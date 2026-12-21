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
    M._CHART_CACHE.clear(); M._ONCEKI_CACHE.clear()
    c = M.chart_app.test_client()
    j = c.get("/chart/ASTOR?tf=1D").get_json()
    assert j["prev_close"] == 162.1 and round(j["change_pct"], 2) == -9.99
    # Taban alınamazsa sayı uydurulmaz.
    M._CHART_CACHE.clear(); M._ONCEKI_CACHE.clear()
    monkeypatch.setattr(M, "fetch_ohlcv", lambda *a, **k: None)
    assert c.get("/chart/ASTOR?tf=1D").get_json()["change_pct"] is None
