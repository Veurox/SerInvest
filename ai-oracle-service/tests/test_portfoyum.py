"""
Portföyüm (portfoyum.py) — 14.12.2026.

Ağa ve gerçek veriye dokunmaz (conftest kuralı): dosyalar tmp_path, fiyatlar
sahte. Örnek günler: 11 Aralık 2026 Cuma, 14 Aralık Pazartesi; 26 Mayıs 2026
Kurban Bayramı arifesi (yarım gün).
"""
import datetime as dt
import json

import pytest

import portfoyum as P

PZT_AKSAM = dt.datetime(2026, 12, 14, 18, 40)


@pytest.fixture
def kurulum(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "VARLIK_DOSYASI", tmp_path / "portfoyum.json")
    monkeypatch.setattr(P, "GUNLUK_DOSYASI", tmp_path / "portfoyum_gunluk.jsonl")
    # Doğrulama ağa çıkmasın: kod geçerli sayılır.
    monkeypatch.setattr(P, "_dogrula_kaynak", lambda tur, kod, fonlar: f"{kod} AD" if tur == "FON" else None)
    monkeypatch.setattr(P, "tefas_bildir", lambda kodlar: {})
    return tmp_path


def _f(fiyat, onceki=None, tarih="2026-12-14", onceki_tarih="2026-12-11", ad=None):
    return {"fiyat": fiyat, "tarih": tarih, "onceki": onceki,
            "onceki_tarih": onceki_tarih if onceki else None, "ad": ad}


# ── kaydet / sil ─────────────────────────────────────────────────────────────

def test_ekle_toplam_maliyetten_birim_hesaplar(kurulum):
    v = P.kaydet({"tur": "fon", "kod": " aft ", "miktar": 2000, "toplam_maliyet": 50_000})
    assert (v["tur"], v["kod"], v["birim_maliyet"], v["ad"]) == ("FON", "AFT", 25.0, "AFT AD")
    a = P.kaydet({"tur": "ALTIN", "kod": "her şey", "miktar": 12.5, "birim_maliyet": 3000})
    assert a["kod"] == "GRAM"                      # madenin kodu sabit
    g = P.kaydet({"tur": "gumus", "miktar": 500, "toplam_maliyet": 30_000})
    assert (g["tur"], g["kod"], g["birim_maliyet"]) == ("GUMUS", "GRAM", 60.0)
    h = P.kaydet({"tur": "HISSE", "kod": "asels.is", "miktar": 100, "birim_maliyet": 85.4})
    assert h["kod"] == "ASELS"
    assert [(x["tur"], x["kod"]) for x in P.varliklar()] == [
        ("FON", "AFT"), ("ALTIN", "GRAM"), ("GUMUS", "GRAM"), ("HISSE", "ASELS")]


@pytest.mark.parametrize("girdi, mesaj", [
    ({"tur": "TAHVIL", "kod": "X", "miktar": 1, "birim_maliyet": 1}, "Tür"),
    ({"tur": "HISSE", "kod": "A", "miktar": 1, "birim_maliyet": 1}, "Kod"),
    ({"tur": "HISSE", "kod": "AS-ELS", "miktar": 1, "birim_maliyet": 1}, "Kod"),
    ({"tur": "HISSE", "kod": "ASELS", "miktar": 0, "birim_maliyet": 1}, "Miktar"),
    ({"tur": "HISSE", "kod": "ASELS", "miktar": "yüz", "birim_maliyet": 1}, "Miktar sayı"),
    ({"tur": "HISSE", "kod": "ASELS", "miktar": 10}, "Maliyet"),
    ({"tur": "HISSE", "kod": "ASELS", "miktar": 10, "birim_maliyet": -3}, "Maliyet"),
    ({"tur": "HISSE", "kod": "ASELS", "miktar": float("nan"), "birim_maliyet": 1}, "Miktar sayı"),
])
def test_gecersiz_girdi_duz_metinle_reddedilir(kurulum, girdi, mesaj):
    with pytest.raises(P.PortfoyHatasi, match=mesaj):
        P.kaydet(girdi)
    assert P.varliklar() == []


def test_ayni_varlik_ikinci_kez_eklenmez(kurulum):
    P.kaydet({"tur": "HISSE", "kod": "ASELS", "miktar": 100, "birim_maliyet": 85})
    with pytest.raises(P.PortfoyHatasi, match="zaten listede"):
        P.kaydet({"tur": "HISSE", "kod": "ASELS", "miktar": 5, "birim_maliyet": 90})
    P.kaydet({"tur": "ALTIN", "miktar": 10, "birim_maliyet": 3000})
    with pytest.raises(P.PortfoyHatasi, match="Gram altın zaten listede"):
        P.kaydet({"tur": "ALTIN", "miktar": 1, "birim_maliyet": 3000})
    P.kaydet({"tur": "GUMUS", "miktar": 100, "birim_maliyet": 60})    # aynı kod, ayrı tür
    with pytest.raises(P.PortfoyHatasi, match="Gram gümüş zaten listede"):
        P.kaydet({"tur": "GUMUS", "miktar": 1, "birim_maliyet": 60})


def test_guncelleme_tek_satiri_degistirir_eklendi_korunur(kurulum):
    v = P.kaydet({"tur": "HISSE", "kod": "ASELS", "miktar": 100, "birim_maliyet": 85},
                 simdi=dt.datetime(2026, 12, 1, 10))
    P.kaydet({"tur": "HISSE", "kod": "THYAO", "miktar": 10, "birim_maliyet": 300})
    g = P.kaydet({"id": v["id"], "tur": "HISSE", "kod": "ASELS", "miktar": 150, "birim_maliyet": 88},
                 simdi=dt.datetime(2026, 12, 14, 10))
    assert g["id"] == v["id"] and g["eklendi"] == "2026-12-01T10:00:00"
    assert [(x["kod"], x["miktar"]) for x in P.varliklar()] == [("ASELS", 150), ("THYAO", 10)]
    with pytest.raises(P.PortfoyHatasi, match="bulunamadı"):
        P.kaydet({"id": "yok", "tur": "HISSE", "kod": "ASELS", "miktar": 1, "birim_maliyet": 1})


def test_sil(kurulum):
    v = P.kaydet({"tur": "HISSE", "kod": "ASELS", "miktar": 100, "birim_maliyet": 85})
    P.sil(v["id"])
    assert P.varliklar() == []
    with pytest.raises(P.PortfoyHatasi):
        P.sil(v["id"])


def test_bozuk_dosya_bos_sayilip_ustune_yazilmaz(kurulum):
    (kurulum / "portfoyum.json").write_text("{yarım", encoding="utf-8")
    with pytest.raises(ValueError):
        P.kaydet({"tur": "HISSE", "kod": "ASELS", "miktar": 1, "birim_maliyet": 1})
    assert (kurulum / "portfoyum.json").read_text(encoding="utf-8") == "{yarım"


# ── fiyat yardımcıları ───────────────────────────────────────────────────────

def test_iki_nokta_gune_kadar():
    seri = [("2026-12-10", 10.0), ("2026-12-11", 11.0), ("2026-12-14", 12.0)]
    assert P.iki_nokta(seri) == {"fiyat": 12.0, "tarih": "2026-12-14",
                                 "onceki": 11.0, "onceki_tarih": "2026-12-11"}
    assert P.iki_nokta(seri, "2026-12-13")["tarih"] == "2026-12-11"
    assert P.iki_nokta(seri[:1])["onceki"] is None
    assert P.iki_nokta(seri, "2026-12-01") is None


def test_maden_ons_kur_ve_gram(monkeypatch):
    seriler = {"GC=F": [("2026-12-11", 3100.0), ("2026-12-14", 3110.35)],
               "SI=F": [("2026-12-11", 43.29), ("2026-12-14", 43.23)],
               "USDTRY=X": [("2026-12-11", 50.0), ("2026-12-14", 51.0)]}
    monkeypatch.setattr(P, "_gunluk_kapanislar", lambda s: seriler[s])
    a = P.maden_fiyati("ALTIN")
    assert a["fiyat"] == pytest.approx(3110.35 * 51.0 / 31.1035)
    assert a["onceki"] == pytest.approx(3100.0 * 50.0 / 31.1035)
    g = P.maden_fiyati("GUMUS", "2026-12-11")
    assert g["fiyat"] == pytest.approx(43.29 * 50.0 / 31.1035) and g["onceki"] is None
    assert g["ad"] == "Gram gümüş"


# ── değerleme ────────────────────────────────────────────────────────────────

def _liste():
    return [
        {"id": "h", "tur": "HISSE", "kod": "ASELS", "miktar": 100, "birim_maliyet": 80.0},
        {"id": "a", "tur": "ALTIN", "kod": "GRAM", "miktar": 10, "birim_maliyet": 3000.0, "ad": "Gram altın (24 ayar)"},
        {"id": "f", "tur": "FON", "kod": "AFT", "miktar": 1000, "birim_maliyet": 2.0},
    ]


def test_degerleme_toplamlar_ve_gunluk_degisim():
    fiyatlar = {"HISSE:ASELS": _f(90.0, 88.0), "ALTIN:GRAM": _f(5000.0, 5100.0),
                "FON:AFT": _f(2.5, 2.4, tarih="2026-12-11", onceki_tarih="2026-12-10", ad="AFT FONU")}
    d = P.degerle(_liste(), fiyatlar)
    s = {x["kod"]: x for x in d["varliklar"]}
    assert s["ASELS"]["deger"] == 9000 and s["ASELS"]["kz"] == 1000 and s["ASELS"]["gunluk"] == 200
    assert s["GRAM"]["gunluk"] == -1000 and s["GRAM"]["kz_oran"] == pytest.approx(5000 / 3000 - 1, abs=1e-6)
    assert s["AFT"]["ad"] == "AFT FONU" and s["AFT"]["fiyat_tarihi"] == "2026-12-11"
    t = d["toplam"]
    assert t["deger"] == 9000 + 50_000 + 2500
    assert t["maliyet"] == 8000 + 30_000 + 2000
    assert t["kz"] == 61_500 - 40_000
    assert t["gunluk"] == 200 - 1000 + 100
    # Yüzde, dünkü fiyatlarla BUGÜNKÜ miktarın değerine göre.
    assert t["gunluk_oran"] == pytest.approx(-700 / (8800 + 51_000 + 2400), abs=1e-6)
    assert [x["tur"] for x in d["dagilim"]] == ["HISSE", "ALTIN", "FON"]
    assert sum(x["oran"] for x in d["dagilim"]) == pytest.approx(1, abs=1e-5)
    assert d["fon_tarihleri"] == ["2026-12-11"]
    json.dumps(d)


def test_fiyati_alinamayan_toplama_girmez_ve_soylenir():
    d = P.degerle(_liste(), {"HISSE:ASELS": _f(90.0, 88.0), "ALTIN:GRAM": None, "FON:AFT": _f(2.5)})
    t = d["toplam"]
    assert t["deger"] == 9000 + 2500 and t["maliyet"] == 8000 + 2000      # altın yok
    assert t["eksik"] == ["Gram altın"]
    assert t["gunluk"] == 200            # fonun önceki fiyatı yok: günlüğe katılmaz
    assert d["varliklar"][2]["gunluk"] is None


def test_altin_ve_gumus_ayri_satir_ayri_fiyat():
    liste = _liste() + [{"id": "g", "tur": "GUMUS", "kod": "GRAM", "miktar": 500, "birim_maliyet": 60.0}]
    d = P.degerle(liste, {"HISSE:ASELS": _f(90.0, 88.0), "ALTIN:GRAM": _f(5000.0, 5100.0),
                          "GUMUS:GRAM": _f(71.2, 70.0), "FON:AFT": None})
    s = {x["tur"]: x for x in d["varliklar"]}
    assert s["GUMUS"]["deger"] == 35_600 and s["GUMUS"]["gunluk"] == 600
    assert s["ALTIN"]["deger"] == 50_000
    assert [x["tur"] for x in d["dagilim"]] == ["HISSE", "ALTIN", "GUMUS", "FON"]
    assert d["toplam"]["eksik"] == ["AFT"]
    d2 = P.degerle(liste, {"GUMUS:GRAM": None})
    assert "Gram gümüş" in d2["toplam"]["eksik"]


def test_bos_portfoy():
    d = P.degerle([], {})
    assert d["toplam"]["deger"] == 0 and d["toplam"]["kz"] is None and d["toplam"]["gunluk"] is None
    assert d["dagilim"] == []


# ── günlük kayıt ─────────────────────────────────────────────────────────────

@pytest.fixture
def fiyatli(kurulum, monkeypatch):
    istenen = []

    def topla(liste, gun=None):
        istenen.append(gun)
        return {"HISSE:ASELS": _f(90.0, 88.0, tarih=gun or "2026-12-14")}
    monkeypatch.setattr(P, "fiyatlari_topla", topla)
    P.kaydet({"tur": "HISSE", "kod": "ASELS", "miktar": 100, "birim_maliyet": 80})
    return istenen


def test_gunluk_kayit_gunde_bir(fiyatli):
    k = P.gunluk_kayit(PZT_AKSAM)
    assert k["gun"] == "2026-12-14" and k["sonradan"] is False
    assert k["toplam"]["deger"] == 9000 and k["varliklar"][0]["fiyat_tarihi"] == "2026-12-14"
    assert P.gunluk_kayit(PZT_AKSAM + dt.timedelta(hours=1)) is None
    assert [x["gun"] for x in P.kayitlar()] == ["2026-12-14"]
    assert fiyatli == ["2026-12-14"]


def test_kapanistan_once_dunun_eksigi_sonradan_tamamlanir(fiyatli):
    # Pazartesi 13:40: Cuma'nın kaydı yok → Cuma, sonradan.
    k = P.gunluk_kayit(dt.datetime(2026, 12, 14, 13, 40))
    assert k["gun"] == "2026-12-11" and k["sonradan"] is True
    assert fiyatli == ["2026-12-11"]


def test_arife_1340ta_kaydedilir(fiyatli):
    k = P.gunluk_kayit(dt.datetime(2026, 5, 26, 13, 40))
    assert k["gun"] == "2026-05-26" and k["sonradan"] is False


def test_varlik_yoksa_kayit_yok(kurulum, monkeypatch):
    monkeypatch.setattr(P, "fiyatlari_topla", lambda *a, **k: pytest.fail("fiyat istenmemeli"))
    assert P.gunluk_kayit(PZT_AKSAM) is None


def test_bozuk_kayit_satiri_atlanir(fiyatli):
    P.gunluk_kayit(PZT_AKSAM)
    with open(P.GUNLUK_DOSYASI, "a", encoding="utf-8") as f:
        f.write('{"gun": "2026-12-15", "yarı\n')
    assert [x["gun"] for x in P.kayitlar()] == ["2026-12-14"]


# ── metin ────────────────────────────────────────────────────────────────────

def test_ozet_metni():
    k = {"gun": "2026-12-14", "fon_tarihleri": ["2026-12-14"],
         "toplam": {"deger": 412_300.4, "gunluk": 3250.2, "gunluk_oran": 0.00795,
                    "kz": 12_400, "kz_oran": 0.031, "eksik": []}}
    assert P.ozet_metni(k) == ("Portföyün 14 Aralık günü %0,80 arttı (+3.250 ₺) ve 412.300 ₺ oldu. "
                               "Toplam kâr/zarar +12.400 ₺ (+%3,1). Fonlar 14 Aralık fiyatıyla.")
    k["toplam"].update(gunluk=-500, gunluk_oran=-0.0012, eksik=["XYZ"])
    k["fon_tarihleri"] = []
    m = P.ozet_metni(k)
    assert "%0,12 azaldı (-500 ₺)" in m and "Fiyatı alınamayan: XYZ." in m and "Fonlar" not in m
