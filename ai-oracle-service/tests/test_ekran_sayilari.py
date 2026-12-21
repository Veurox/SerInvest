"""
Ekrana giden sayıların dürüstlüğü (21.12.2026): canlı isabet yalnız şu anki
modelin, işlem defteri nakdiyle tutar, tahminin bitişi doğru adlandırılır.
"""
import json

import pytest

import ml_live
import paper_trading as pt
import selftest


def test_canli_isabet_yalniz_su_anki_model(tmp_path, monkeypatch):
    f = tmp_path / "live_accuracy.json"
    monkeypatch.setattr(ml_live, "ML_STATS_FILE", f)
    assert ml_live.canli_isabet_metni() == ""
    f.write_text(json.dumps({"al_precision": 0.4392, "champion": {
        "al_evaluated": 15, "al_correct": 0}}), encoding="utf-8")
    m = ml_live.canli_isabet_metni()
    assert "15 sinyalden 0 doğru" in m and "43" not in m
    f.write_text(json.dumps({"al_precision": 0.4392}), encoding="utf-8")
    assert ml_live.canli_isabet_metni() == ""


@pytest.fixture
def defter(tmp_path, monkeypatch):
    def yaz(satirlar, nakit, n):
        def yollar(book):
            return tmp_path / f"{book}.json", tmp_path / f"{book}.csv"
        monkeypatch.setattr(pt, "_paths", yollar)
        for book in ("main", "shadow"):
            (tmp_path / f"{book}.json").write_text(json.dumps({
                "initial_capital": 100000.0, "cash": nakit, "n_trades": n, "positions": {
                    "A": {"shares": 10, "entry_price": 100.0, "entry_cost": 1.0}}}))
            (tmp_path / f"{book}.csv").write_text(
                "symbol,net_pnl\n" + "".join(f"X,{v}\n" for v in satirlar))
        return selftest.i16_paper_ledger_balances(None)
    return yaz


def test_defter_nakitle_tutarsa_gecer(defter):
    assert defter([500.0, -200.0], 100000 + 300 - 1001, 2)["status"] == "PASS"


def test_mukerrer_satir_yakalanir(defter):
    r = defter([500.0, -200.0, -200.0], 100000 + 300 - 1001, 2)
    assert r["status"] == "FAIL" and "dosyada 3 işlem, sayaçta 2" in r["detail"]


def test_aciklanamayan_nakit_yakalanir(defter):
    assert defter([500.0, -200.0], 100000 - 1001, 2)["status"] == "FAIL"


def test_ayni_pozisyon_ikinci_kez_kapanirsa_tek_satir_kalir(tmp_path, monkeypatch):
    """Yeniden başlatma: süre çıkışı birkaç saniye sonra tekrarlanır."""
    monkeypatch.setattr(pt, "_paths", lambda book: (tmp_path / "s.json", tmp_path / "t.csv"))
    t = {"entry_date": "2026-07-24T12:11:23", "symbol": "EKGYO", "net_pnl": -294.0,
         "exit_date": "2026-08-07T12:42:54", "exit_reason": "TIME"}
    pt._append_trade({**t, "symbol": "AKBNK"})
    pt._append_trade(t)
    pt._append_trade({**t, "net_pnl": -296.95, "exit_date": "2026-08-07T12:43:37"})
    pt._append_trade({**t, "entry_date": "2026-08-07T12:44:17", "net_pnl": 509.79})
    r = pt._read_trades()
    assert [(x["symbol"], float(x["net_pnl"])) for x in sorted(r, key=lambda x: float(x["net_pnl"]))] \
        == [("EKGYO", -296.95), ("AKBNK", -294.0), ("EKGYO", 509.79)]


def test_rejim_metni_turkce_sayi():
    """"XU100 11,010" Türkçede on bir diye okunur; binlik ayracı nokta."""
    import pandas as pd
    kapanis = pd.Series([12000.0] * 300 + [11010.0])
    m = ml_live.rejim_hesapla(kapanis)["detail"]
    assert "XU100 11.010 <" in m and "," not in m
