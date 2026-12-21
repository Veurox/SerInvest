"""
Piyasa yorumunun genişlik sayımı (21.12.2026): artıda/ekside ÖNCEKİ KAPANIŞA göre.
Eskiden açılışa göreydi; tabandan açılan hisse "değişmedi" sayılıyordu.
"""
import commentary


def _v(sym, close, open_, prev, tur="BIST"):
    return {"symbol": sym, "assetType": tur, "close": close, "open": open_, "prevClose": prev, "rsi": 50}


def test_genislik_onceki_kapanisa_gore():
    b = commentary._breadth([
        _v("ASTOR", 145.9, 145.9, 162.1),     # tabandan açıldı: açılışa göre 0, gerçekte -%9,99
        _v("HALKB", 47.1, 47.3, 45.0),        # boşlukla yukarı: açılışa göre eksi, gerçekte artı
        _v("DUZ", 10.0, 9.0, 10.0),
        _v("TABANSIZ", 10.0, 9.0, None),      # önceki kapanış bilinmiyor: sayılmaz
        _v("USDTRY", 51.4, 51.0, 51.0, "FOREX"),
    ])
    assert (b["n"], b["up"], b["down"]) == (3, 1, 1)
