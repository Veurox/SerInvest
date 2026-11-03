"""
Geriye dönük kayıt ve terfi telafisi (03.11.2026) — ağsız, diske yalnız tmp_path.

Sınanan:
  • Tahmin kimliği (sembol, bar günü): sabah dünkü barın kaydı bugünün
    barıyla çakışıp silinmez.
  • Geriye dönük satırlar canlı satıra dokunmaz, zaman sırasına girer.
  • Hangi günler geriye dönük alınır: piyasa kapalıyken son kapanmış gün
    canlı döngüye bırakılır, seans açıkken alınır.
  • Rejim hesabı seri kesilince o günün kararını verir.
  • Terfi telafisi: son kontrolden bu yana planlı Pazar 20:00 geçtiyse.
  • Gölge kaydı ve özellik günlüğü geçmiş bir gün için doğru yazar.
"""
import csv
import datetime as dt

import numpy as np
import pandas as pd
import pytest

import ml_live


@pytest.fixture
def gunluk(tmp_path, monkeypatch):
    p = tmp_path / "ml_v3" / "predictions.csv"
    monkeypatch.setattr(ml_live, "PREDICTION_LOG", p)
    return p


def _yaz(p, satirlar):
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=ml_live._LOG_FIELDS)
        w.writeheader()
        for r in satirlar:
            w.writerow({k: r.get(k, "") for k in ml_live._LOG_FIELDS})


def _oku(p):
    with open(p, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _log(sym="THYAO", bar="2026-11-02"):
    return {"symbol": sym, "yf_sym": sym + ".IS", "p_up": 0.6, "p_cal": 0.5, "ev": 0.1,
            "rec": "NÖTR", "rec_dir": "NEUTRAL", "rec_dir_nofilter": "NEUTRAL",
            "close": 10.0, "target": 11.0, "stop": 9.0, "atr_pct": 0.02, "bar_gunu": bar}


# ── Kimlik ───────────────────────────────────────────────────────────────────

def test_kimlik_bar_gunu_esas_eskide_kayit_tarihi():
    assert ml_live.kayit_anahtari({"symbol": "A", "bar_gunu": "2026-11-02",
                                   "timestamp": "2026-11-03T06:00"}) == ("A", "2026-11-02")
    assert ml_live.kayit_anahtari({"symbol": "A", "bar_gunu": "",
                                   "timestamp": "2026-09-10T15:00"}) == ("A", "2026-09-10")


def test_sabah_kaydi_bugunun_bariyla_cakismaz(gunluk):
    """Eski anahtar (sembol, kayıt tarihi) iki farklı barı aynı sayıp birini siliyordu."""
    _yaz(gunluk, [ml_live._tahmin_satiri(_log(bar="2026-11-02"), "2026-11-03T06:00:00")])
    ml_live._log_prediction_locked(_log(bar="2026-11-03"))      # bugünün kaydı, aynı tarih
    barlar = sorted(r["bar_gunu"] for r in _oku(gunluk))
    assert barlar == ["2026-11-02", "2026-11-03"]


# ── Geriye dönük satır ekleme ────────────────────────────────────────────────

def test_geriye_donuk_canli_satira_dokunmaz_ve_siralanir(gunluk):
    canli = ml_live._tahmin_satiri(_log(bar="2026-10-30"), "2026-10-30T15:41:00")
    canli["eval"] = "UP|0.0300"
    _yaz(gunluk, [canli])
    yeni = [ml_live._tahmin_satiri(_log(bar="2026-10-30"), "2026-10-30T15:40:00", geriye_donuk=True),
            ml_live._tahmin_satiri(_log(bar="2026-10-28"), "2026-10-28T15:40:00", geriye_donuk=True)]
    assert ml_live._tahminleri_ekle(yeni) == 1                   # 30.10 zaten vardı
    rows = _oku(gunluk)
    assert [r["bar_gunu"] for r in rows] == ["2026-10-28", "2026-10-30"]
    assert rows[1]["eval"] == "UP|0.0300" and rows[1]["geriye_donuk"] == ""
    assert rows[0]["geriye_donuk"] == "1"


# ── Hangi günler ─────────────────────────────────────────────────────────────

def _var_olan(gunluk, barlar):
    _yaz(gunluk, [ml_live._tahmin_satiri(_log(bar=b), f"{b}T15:40:00") for b in barlar])


def test_kapaliyken_son_gun_canli_donguye_birakilir(gunluk, monkeypatch):
    monkeypatch.setattr(ml_live, "GERIYE_DONUK_BASLANGIC", "2026-10-26")
    _var_olan(gunluk, ["2026-10-26"])
    aksam = dt.datetime(2026, 11, 2, 20, 0)                       # pazartesi akşamı, kapalı
    g = ml_live.kacan_gunler_geriye(aksam)
    assert "2026-11-02" not in g                                  # canlı döngü alacak
    assert g == ["2026-10-27", "2026-10-28", "2026-10-30"]        # 29.10 tatil, 28.10 arife dahil


def test_seans_acikken_dun_geriye_donuk_alinir(gunluk, monkeypatch):
    monkeypatch.setattr(ml_live, "GERIYE_DONUK_BASLANGIC", "2026-10-30")
    _var_olan(gunluk, ["2026-10-30"])
    seans = dt.datetime(2026, 11, 3, 11, 0)                       # salı seansı
    assert ml_live.kacan_gunler_geriye(seans) == ["2026-11-02"]


def test_veri_yetmeyen_gun_ayni_surecte_yeniden_denenmez(gunluk, monkeypatch):
    monkeypatch.setattr(ml_live, "GERIYE_DONUK_BASLANGIC", "2026-10-30")
    monkeypatch.setattr(ml_live, "_GERIYE_DENENEN", {"2026-11-02"})
    _var_olan(gunluk, ["2026-10-30"])
    assert ml_live.kacan_gunler_geriye(dt.datetime(2026, 11, 3, 11, 0)) == []


# ── Rejim ────────────────────────────────────────────────────────────────────

def test_rejim_seri_kesilince_o_gunun_karari():
    idx = pd.bdate_range("2025-01-01", periods=400)
    seri = pd.Series(np.r_[np.linspace(100, 200, 300), np.linspace(200, 120, 100)], index=idx)
    assert ml_live.rejim_hesapla(seri.iloc[:300])["regime"] == "RISK_ON"
    assert ml_live.rejim_hesapla(seri)["regime"] == "RISK_OFF"
    assert ml_live.rejim_hesapla(seri.iloc[:50])["regime"] == "UNKNOWN"


# ── Terfi telafisi ───────────────────────────────────────────────────────────

OFSET = dt.timedelta(hours=3)


def test_pazar_kacinca_telafi_gerekir():
    # Son kontrol 26.10 pazartesi 21:13 UTC; 01.11 Pazar kaçtı; 03.11 salı sabahı
    assert ml_live.terfi_telafisi_gerekli("2026-10-26T21:13:22", dt.datetime(2026, 11, 3, 11, 0), OFSET)


def test_pazar_yapildiysa_telafi_yok():
    # 01.11 Pazar 20:00 TR = 17:00 UTC'de yapıldı
    assert not ml_live.terfi_telafisi_gerekli("2026-11-01T17:00:30", dt.datetime(2026, 11, 3, 11, 0), OFSET)


def test_pazar_aksami_saat_gelmeden_telafi_yok():
    # 01.11 Pazar 19:00 TR; son kontrol 26.10 → bu haftanın Pazar 20:00'ı henüz gelmedi
    assert not ml_live.terfi_telafisi_gerekli("2026-10-26T21:13:22", dt.datetime(2026, 11, 1, 19, 0), OFSET)


def test_hic_kontrol_yoksa_telafi():
    assert ml_live.terfi_telafisi_gerekli(None, dt.datetime(2026, 11, 3, 11, 0), OFSET)


# ── Gölge kaydı ve özellik günlüğü ───────────────────────────────────────────

def test_golge_geriye_donuk_isaret_ve_baslik_tasima(tmp_path, monkeypatch):
    import ml.golge_sinav as gs
    from ml.config import FEATURE_NAMES
    log = tmp_path / "golge_d.csv"
    log.write_text("bar_gunu,symbol,skor,kayit\n2026-10-19,THYAO,0.5,2026-10-19T15:40:00\n",
                   encoding="utf-8")
    monkeypatch.setattr(gs, "LOG_FILE", log)
    monkeypatch.setattr(gs, "ML_DIR", tmp_path)

    class M:
        def predict_proba(self, X):
            return np.c_[np.full(len(X), .5), np.full(len(X), .5)]
    monkeypatch.setattr(gs, "_model", lambda: M())
    rng = np.random.default_rng(0)
    ham = {f"S{i}": {c: float(rng.normal()) for c in FEATURE_NAMES} for i in range(25)}
    assert gs.kaydet_gun(ham, {s: "2026-10-27" for s in ham}, geriye_donuk=True) == 25
    assert gs.kaydet_gun(ham, {s: "2026-10-16" for s in ham}, geriye_donuk=True) == 0   # ILK_GUN öncesi
    rows = list(csv.DictReader(open(log, encoding="utf-8")))
    assert rows[0]["geriye_donuk"] == "0"                         # eski satır taşındı
    assert {r["geriye_donuk"] for r in rows[1:]} == {"1"}


def test_ozellik_gunlugu_gecmis_gune_yazar(tmp_path, monkeypatch):
    import ml.monitoring as mon
    from ml.config import FEATURE_NAMES
    f = tmp_path / "feature_log.csv"
    monkeypatch.setattr(mon, "FEATURE_LOG_FILE", f)
    bugun = dt.datetime.utcnow().date()
    gecmis = (bugun - dt.timedelta(days=5)).isoformat()
    mon.log_features({"A": {c: 1.0 for c in FEATURE_NAMES}})
    mon.log_features({"A": {c: 2.0 for c in FEATURE_NAMES}}, gun=gecmis, an=f"{gecmis}T15:40:00")
    rows = list(csv.DictReader(open(f, encoding="utf-8")))
    assert [r["date"] for r in rows] == [gecmis, bugun.isoformat()]   # sıralı, ikisi de duruyor
    assert rows[0]["ts"] == f"{gecmis}T15:40:00"
