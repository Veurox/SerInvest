"""
Temel oranların birim ve para birimi (21.12.2026) — ağa çıkmaz. Sayılar gerçek.
Çalıştırma: konteyner içinde `python -m pytest test_oranlar.py`
"""
import pandas as pd

import main as M


def test_borc_ozkaynak_her_zaman_yuzde():
    assert M.borc_ozkaynak(9.769) == 0.09769          # TUPRS: 9,8 kat DEĞİL
    assert M.borc_ozkaynak(120.0) == 1.2
    assert M.borc_ozkaynak(None) is None
    assert M._score_de(M.borc_ozkaynak(9.769)) > M._score_de(M.borc_ozkaynak(120.0))


def test_pd_dd_doviz_bilancosu_kurla_cevrilir():
    # THYAO: bilanço dolar. Yahoo lirayı dolara bölüp 20,2 diyor.
    assert abs(M.pd_dd(20.18, 400e9, 24e9, 42.7, False) - 0.39) < 0.01
    # TAVHL: Yahoo zaten çevirmiş — dokunulmaz.
    assert M.pd_dd(1.09, 100e9, 1.85e9, 50.0, False) == 1.09
    # Kur alınamadıysa döviz bilançosunun oranı bilinmez; liranınki bilinir.
    assert M.pd_dd(20.18, 400e9, 24e9, None, False) is None
    assert M.pd_dd(1.5, 400e9, None, 1.0, True) == 1.5


def test_fk_kaynaklar_celisirse_yazilmaz():
    assert M.fiyat_kazanc(531.67, 300e9, 56.6e9, 1.0) is None      # YKBNK → 5,3
    assert M.fiyat_kazanc(495.0, 100e9, -1.8e9, 1.0) is None       # PGSUS zararda
    assert M.fiyat_kazanc(8.2, 100e9, 11e9, 1.0) == 8.2            # tutuyor
    assert M.fiyat_kazanc(8.2, 100e9, None, 1.0) == 8.2            # kıyas yok


def test_zarar_veri_yok_ile_karismaz():
    assert M.zararda(-2.0, -1e9) and M.zararda(-2.0, None)
    # THYAO: Yahoo eps -9,37 diyor, dört çeyrek kârda → zararda sayılmaz.
    assert not M.zararda(-9.37, 3e9)
    assert not M.zararda(None, None)


class _Sahte:
    def __init__(self, info, kar, oz):
        g = pd.to_datetime(["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"])
        self.info = info
        self.quarterly_income_stmt = pd.DataFrame([kar], index=["Net Income"], columns=g)
        self.quarterly_balance_sheet = pd.DataFrame([oz], index=["Stockholders Equity"], columns=g)


def _calistir(monkeypatch, kar, **info):
    taban = {"trailingPE": 10.0, "priceToBook": 1.0, "returnOnEquity": 0.15, "debtToEquity": 50.0,
             "marketCap": 1000.0, "ebitda": 100.0, "totalRevenue": 500.0, "totalDebt": 100.0,
             "totalCash": 50.0, "trailingEps": 1.0, "financialCurrency": "TRY"}
    monkeypatch.setattr(M.yf, "Ticker", lambda s: _Sahte({**taban, **info}, kar, [1000.0] * 4))
    monkeypatch.setattr(M, "fetch_kap_last_disclosure", lambda s: ("", ""))
    return M.fetch_fundamentals("X", "X.IS")


def test_zarar_eden_sirket_karli_olandan_dusuk_puan_alir(monkeypatch):
    karli = _calistir(monkeypatch, [25.0] * 4)
    zararli = _calistir(monkeypatch, [-25.0] * 4, trailingPE=None, trailingEps=-1.0)
    assert zararli["pe_ratio"] is None                       # ekranda "—"
    assert zararli["fundamental_score"] < karli["fundamental_score"]


def test_temettu_yuzde_olarak_puanlanir(monkeypatch):
    """%0,1 temettü ile %8 temettü aynı en yüksek puanı alıyordu."""
    az = _calistir(monkeypatch, [25.0] * 4, dividendYield=0.1)
    cok = _calistir(monkeypatch, [25.0] * 4, dividendYield=8.0)
    assert az["fundamental_score"] < cok["fundamental_score"]
    assert cok["dividend_yield"] == 8.0                      # ekrana yüzde gider
