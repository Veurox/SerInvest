"""Haber tonu görünümün YÖNÜNÜ etkilemez, sayılar tek uçtan gelir (21.12.2026)."""
import commentary
import infra

REJIM = {"regime": "RISK_OFF"}
GENISLIK = {"n": 80, "up": 40, "down": 38, "up_pct": 50, "avg_rsi": 50, "oversold": 0, "overbought": 0}
AI = {"n": 50, "buys": 0, "buy_pct": 0, "avg_conf": None, "top": []}


def _haber(puan, etiket, geo):
    return {"ton": {"toplam": 20, "olumlu": 9, "olumsuz": 4, "yansiz": 7, "puan": puan, "etiket": etiket},
            "geo": geo, "pos_events": 3, "neg_events": 1}


def test_haber_gorunum_puanina_katilmaz():
    puan = {commentary._compose(REJIM, GENISLIK, {}, h, AI)["stance"]["score"]
            for h in (_haber(95, "Olumlu", 0), _haber(5, "Olumsuz", 200))}
    assert len(puan) == 1


def test_metin_sayilari_uctan_gelir():
    m = commentary._haber_metni(_haber(63, "Biraz olumlu", 12))
    assert "20 haber" in m and "9 olumlu, 4 olumsuz, 7 yansız" in m and "63/100" in m and "12 başlık" in m


def test_az_haberde_puan_uydurulmaz():
    m = commentary._haber_metni({"ton": {"toplam": 4, "olumlu": 1, "olumsuz": 0, "yansiz": 3, "puan": None}})
    assert "/100" not in m
    assert commentary._haber_metni({}) == "Son 48 saatte borsayla ilgili haber yok."


def test_sirket_olayi_yalniz_sirketten(monkeypatch):
    def api(yol):
        if "tone" in yol:
            return {"toplam": 0}
        return [{"entity": "GEOPOLITICAL", "assetType": "MACRO", "negativeEvents": 51, "geoCount": 51},
                {"entity": "GARAN", "assetType": "BIST", "positiveEvents": 2, "negativeEvents": 1, "geoCount": 0}]
    monkeypatch.setattr(infra, "api_get", api)
    n = commentary._news_context()
    assert (n["pos_events"], n["neg_events"], n["geo"]) == (2, 1, 51)
