"""
Haftalık özet (haftalik_ozet.py) — Faz 4, 07.12.2026.

Diske yalnız tmp_path üzerinden dokunur (conftest kuralı). Örnek hafta
26 Ekim–1 Kasım 2026: Çarşamba arife (yarım gün), Perşembe Cumhuriyet Bayramı.
"""
import csv
import datetime as dt
import json

import pytest

import haftalik_ozet as ho

PZT = dt.date(2026, 10, 26)
CUMA_OGLEN = dt.datetime(2026, 10, 30, 12, 0)      # cuma barı henüz kapanmadı

ALANLAR = ["timestamp", "symbol", "rec_dir", "bar_gunu", "eval", "geriye_donuk"]


def _tahmin(ts, sembol, bar="", rec="NEUTRAL", ev="", geriye="0"):
    return {"timestamp": ts, "symbol": sembol, "rec_dir": rec, "bar_gunu": bar,
            "eval": ev, "geriye_donuk": geriye}


def _yaz_csv(yol, satirlar, alanlar):
    with open(yol, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=alanlar)
        w.writeheader()
        w.writerows(satirlar)


# ── hafta ────────────────────────────────────────────────────────────────────

def test_hafta_pazartesiden_pazara():
    assert ho.hafta(dt.date(2026, 10, 28)) == (PZT, dt.date(2026, 11, 1))
    assert ho.hafta(PZT) == (PZT, dt.date(2026, 11, 1))
    assert ho.hafta(dt.date(2026, 11, 1)) == (PZT, dt.date(2026, 11, 1))


# ── işlem günleri ────────────────────────────────────────────────────────────

def test_islem_gunleri_durumlari():
    tahminler = [
        _tahmin("2026-10-26T15:40:00", "AKBNK", "2026-10-26"),
        _tahmin("2026-10-26T15:40:01", "THYAO", "2026-10-26"),
        _tahmin("2026-10-28T08:00:00", "AKBNK", "2026-10-27", geriye="1"),
    ]
    golge = [{"bar_gunu": "2026-10-26", "geriye_donuk": "0"}]
    gunler = {g["gun"]: g for g in ho.islem_gunleri(PZT, CUMA_OGLEN, tahminler, golge)}

    assert gunler["2026-10-26"]["durum"] == "canli"
    assert gunler["2026-10-26"]["n_tahmin"] == 2
    assert gunler["2026-10-26"]["golge"] == "canli"
    assert gunler["2026-10-27"]["durum"] == "sonradan"
    assert gunler["2026-10-27"]["golge"] == "eksik"
    assert gunler["2026-10-28"]["durum"] == "eksik"
    assert gunler["2026-10-28"]["yarim"] is True
    assert gunler["2026-10-29"]["durum"] == "tatil"
    assert "Cumhuriyet" in gunler["2026-10-29"]["aciklama"]
    # Cuma barı kapanmadı: eksik değil, bekliyor; gölge de sorulmaz.
    assert gunler["2026-10-30"]["durum"] == "bekliyor"
    assert gunler["2026-10-30"]["golge"] is None


def test_bugun_kapanistan_sonra_analiz_turu_beklenir():
    # 18:45: bar kapandı ama akşam turu (kayıt) henüz koşmadı → yanlış alarm yok.
    aksam = dt.datetime(2026, 10, 30, 18, 45)
    gunler = {g["gun"]: g for g in ho.islem_gunleri(PZT, aksam, [], [])}
    assert gunler["2026-10-30"]["durum"] == "bekliyor"
    assert gunler["2026-10-28"]["durum"] == "eksik"


def test_bar_gunu_bos_eski_satir_kayit_tarihinden_sayilir():
    tahminler = [_tahmin("2026-10-26T15:40:00", "AKBNK", bar="")]
    gunler = {g["gun"]: g for g in ho.islem_gunleri(PZT, CUMA_OGLEN, tahminler, [])}
    assert gunler["2026-10-26"]["durum"] == "canli"


# ── tahminler ────────────────────────────────────────────────────────────────

def test_vadesi_dolanlar_ve_gecikenler():
    tahminler = [
        # Yargı 26 Ekim (6 Ekim + 20): değerlendirilmiş AL — hedef.
        _tahmin("2026-10-06T15:40:00", "AKBNK", "2026-10-06", "BUY", "UP|0.0600|0.0500"),
        # Yargı 27 Ekim: değerlendirilmiş AL — stop.
        _tahmin("2026-10-07T15:40:00", "THYAO", "2026-10-07", "BUY", "DOWN|-0.0400|-0.0300"),
        # Yargı 27 Ekim: değerlendirilmiş NÖTR.
        _tahmin("2026-10-07T15:40:01", "SISE", "2026-10-07", "NEUTRAL", "NEUTRAL|0.0100|0.0100"),
        # Yargı 28 Ekim: değerlendirilMEMİŞ, bugün 30 → gecikmiş.
        _tahmin("2026-10-08T15:40:00", "EREGL", "2026-10-08"),
        # Yargı 30 Ekim = bugün: henüz gecikmiş sayılmaz.
        _tahmin("2026-10-10T15:40:00", "KCHOL", "2026-10-09"),
        # Yargı 31 Ekim: haftada ama gelecekte → vadede sayılmaz.
        _tahmin("2026-10-11T15:40:00", "ASELS", "2026-10-09"),
        # Bu haftanın tahminleri.
        _tahmin("2026-10-26T15:40:00", "AKBNK", "2026-10-26", "BUY"),
        _tahmin("2026-10-27T15:40:00", "AKBNK", "2026-10-27", "BUY"),
        _tahmin("2026-10-27T15:40:01", "SISE", "2026-10-27"),
    ]
    t = ho.tahmin_ozeti(PZT, dt.date(2026, 11, 1), dt.date(2026, 10, 30), tahminler)

    assert t["hafta"] == {"tahmin": 3, "al": 2, "al_semboller": ["AKBNK"], "sembol": 2}
    v = t["vade"]
    assert v["toplam"] == 5
    assert v["degerlendirilen"] == 3
    assert v["geciken"] == 1
    assert v["al"] == {"n": 2, "hedef": 1, "stop": 1, "ortada": 0, "ort_getiri": 0.01}
    assert v["tumu"]["n"] == 3 and v["tumu"]["ortada"] == 1


def test_eski_iki_alanli_eval_getirisiz_sayilir():
    tahminler = [_tahmin("2026-10-06T15:40:00", "AKBNK", "2026-10-06", "BUY", "UP|0.0600")]
    v = ho.tahmin_ozeti(PZT, dt.date(2026, 11, 1), dt.date(2026, 10, 30), tahminler)["vade"]
    assert v["al"]["hedef"] == 1
    assert v["al"]["ort_getiri"] is None


# ── yedek ────────────────────────────────────────────────────────────────────

def _yedek_gunu(kok, gun, tamam=True, bayt=100):
    d = kok / gun
    d.mkdir(parents=True)
    (d / "oracle-data.tar.gz").write_bytes(b"x" * bayt)
    if tamam:
        (d / "TAMAM").write_text(f"{gun[:4]}-{gun[4:6]}-{gun[6:]} 00:35:03\n", encoding="utf-8")


def test_yedek_durumu(tmp_path):
    _yedek_gunu(tmp_path, "20261020")
    _yedek_gunu(tmp_path, "20261026")
    _yedek_gunu(tmp_path, "20261027", tamam=False)     # yarım kalmış
    (tmp_path / ".20261028.gecici").mkdir()             # geçici klasör sayılmaz
    y = ho.yedek_durumu(PZT, dt.date(2026, 10, 28), tmp_path)

    assert y["erisim"] is True
    assert [g["var"] for g in y["gunler"]] == [True, False, False]   # pzt, salı, çarşamba
    assert y["son"]["gun"] == "2026-10-26"
    assert y["son"]["yas_gun"] == 2
    assert y["son"]["saat"] == "2026-10-26 00:35:03"
    assert y["adet"] == 2
    assert y["en_eski"] == "2026-10-20"
    assert y["saklanmiyor"] is False
    # 20 Ekim'den önceki bir hafta: yedekleri saklama süresini doldurmuş.
    assert ho.yedek_durumu(dt.date(2026, 10, 5), dt.date(2026, 10, 28), tmp_path)["saklanmiyor"] is True


def test_yedek_klasoru_yoksa_erisim_yok(tmp_path):
    assert ho.yedek_durumu(PZT, dt.date(2026, 10, 28), tmp_path / "yok") == {"erisim": False}


# ── geri yükleme sınaması ────────────────────────────────────────────────────

def _sinama(zaman, sonuc="GECTI", sorunlar=()):
    return {"zaman": zaman, "yedek": zaman[:10].replace("-", ""), "sonuc": sonuc, "sure_sn": 17,
            "tahmin_gunlugu": {"yedek": 10, "canli": 10, "eksik": 0},
            "postgres": {"tablo": 6, "satir": 100, "canli_satir": 110},
            "sorunlar": list(sorunlar), "uyarilar": []}


def _sinama_yaz(yol, *kayitlar, bozuk=False):
    satirlar = [json.dumps(k, ensure_ascii=False) for k in kayitlar]
    if bozuk:
        satirlar.insert(0, '{"yarim')            # kesilmiş satır atlanır
    yol.write_text("".join(s + "\n" for s in satirlar), encoding="utf-8")


def test_geri_yukleme_durumu(tmp_path):
    yol = tmp_path / "geri_yukleme_sinama.jsonl"
    assert ho.geri_yukleme_durumu(dt.date(2026, 10, 30), yol) == {"erisim": True, "son": None, "adet": 0}

    _sinama_yaz(yol, _sinama("2026-09-20 10:00:00", "KALDI", ["x"]),
                _sinama("2026-10-20 18:00:00"), bozuk=True)
    g = ho.geri_yukleme_durumu(dt.date(2026, 10, 30), yol)
    assert g["adet"] == 2
    assert g["son"]["gun"] == "2026-10-20"
    assert g["son"]["yas_gun"] == 10
    assert g["son"]["sonuc"] == "GECTI"
    assert g["son"]["postgres"] == {"tablo": 6, "satir": 100, "canli_satir": 110}


def test_geri_yukleme_klasoru_yoksa_erisim_yok(tmp_path):
    yol = tmp_path / "yok" / "geri_yukleme_sinama.jsonl"
    assert ho.geri_yukleme_durumu(dt.date(2026, 10, 30), yol) == {"erisim": False}


# ── disk ─────────────────────────────────────────────────────────────────────

def test_disk_kaydi_gunde_bir(tmp_path, monkeypatch):
    veri = tmp_path / "veri"
    (veri / "ml").mkdir(parents=True)
    (veri / "ml" / "predictions.csv").write_bytes(b"x" * 1000)
    (veri / "a.json").write_bytes(b"x" * 10)
    monkeypatch.setattr(ho, "VERI_KOK", veri)
    monkeypatch.setattr(ho, "YEDEK_KOK", tmp_path / "yedek-yok")
    yol = tmp_path / "olcum.jsonl"

    assert ho.disk_kaydet(dt.datetime(2026, 10, 26, 12), yol) is True
    assert ho.disk_kaydet(dt.datetime(2026, 10, 26, 19), yol) is False   # aynı gün
    assert ho.disk_kaydet(dt.datetime(2026, 10, 27, 12), yol) is True
    o = ho.olcumler(yol)
    assert [x["gun"] for x in o] == ["2026-10-26", "2026-10-27"]
    assert o[0]["veri_bayt"] == 1010
    assert o[0]["yedek_bayt"] is None
    assert list(o[0]["dosyalar"]) == ["ml/predictions.csv", "a.json"]   # büyükten küçüğe


def test_disk_buyumesi_onceki_haftanin_son_olcumune_gore():
    kayit = [
        {"gun": "2026-10-20", "veri_bayt": 100, "yedek_bayt": 50, "dosyalar": {"p.csv": 80}},
        {"gun": "2026-10-23", "veri_bayt": 200, "yedek_bayt": 60, "dosyalar": {"p.csv": 150}},
        {"gun": "2026-10-27", "veri_bayt": 260, "yedek_bayt": 90, "dosyalar": {"p.csv": 190, "y.csv": 20}},
        {"gun": "2026-10-29", "veri_bayt": 300, "yedek_bayt": 95, "dosyalar": {"p.csv": 200, "y.csv": 30}},
    ]
    d = ho.disk_ozeti(PZT, dt.date(2026, 11, 1), kayit)
    assert d["taban_gun"] == "2026-10-23"
    assert d["buyume"] == {"veri_bayt": 100, "yedek_bayt": 35}
    assert d["en_cok_buyuyen"] == [{"dosya": "p.csv", "artis": 50}, {"dosya": "y.csv", "artis": 30}]


def test_disk_tek_olcumde_buyume_yok():
    d = ho.disk_ozeti(PZT, dt.date(2026, 11, 1),
                      [{"gun": "2026-10-27", "veri_bayt": 260, "yedek_bayt": None, "dosyalar": {}}])
    assert d["buyume"] is None
    assert ho.disk_ozeti(PZT, dt.date(2026, 11, 1), [])["olcum"] is None


# ── deneme portföyü ──────────────────────────────────────────────────────────

def test_portfoy_haftasi_onceki_son_fotograftan():
    gecmis = [
        {"t": "2026-10-23T19:30:00", "equity": 100_000, "benchmark": 10_000},
        {"t": "2026-10-27T19:30:00", "equity": 101_000, "benchmark": 10_100},
        {"t": "2026-11-01T23:59:00", "equity": 102_000, "benchmark": 9_900},
        {"t": "2026-11-02T10:00:00", "equity": 90_000, "benchmark": 9_000},    # sonraki hafta
    ]
    p = ho.portfoy_haftasi(PZT, dt.date(2026, 11, 1), gecmis)
    assert p == {"getiri": 0.02, "endeks": -0.01, "bas": "2026-10-23", "son": "2026-11-01"}
    assert ho.portfoy_haftasi(dt.date(2026, 10, 12), dt.date(2026, 10, 18), gecmis) is None


def test_portfoy_haftasi_bayat_tabanla_kiyaslamaz():
    # Makine 18 gün kapalı kaldı: 19 Kasım'ın endeksiyle kıyaslamak "bu hafta
    # endeks %5 düştü" derdi. Taban haftanın ilk fotoğrafı olmalı.
    gecmis = [
        {"t": "2026-11-19T15:05:40", "equity": 95_000, "benchmark": 11_400},
        {"t": "2026-12-07T08:35:04", "equity": 95_000, "benchmark": 10_000},
        {"t": "2026-12-07T09:24:08", "equity": 95_000, "benchmark": 10_100},
    ]
    p = ho.portfoy_haftasi(dt.date(2026, 12, 7), dt.date(2026, 12, 13), gecmis)
    assert p == {"getiri": 0.0, "endeks": 0.01, "bas": "2026-12-07", "son": "2026-12-07"}


# ── uçtan uca ────────────────────────────────────────────────────────────────

@pytest.fixture
def kurulum(tmp_path, monkeypatch):
    ml = tmp_path / "ml"
    ml.mkdir()
    monkeypatch.setattr(ho, "PREDICTION_LOG", ml / "predictions.csv")
    monkeypatch.setattr(ho, "GOLGE_LOG", ml / "golge_d.csv")
    monkeypatch.setattr(ho, "GOLGE_RAPOR", ml / "golge_d_rapor.json")
    monkeypatch.setattr(ho, "SELFTEST", ml / "selftest.json")
    monkeypatch.setattr(ho, "OLCUM_DOSYASI", ml / "disk_olcum.jsonl")
    monkeypatch.setattr(ho, "YEDEK_KOK", tmp_path / "yedek")
    monkeypatch.setattr(ho, "GERI_YUKLEME_KAYDI", tmp_path / "geri_yukleme_sinama.jsonl")
    monkeypatch.setattr(ho, "VERI_KOK", tmp_path)
    import paper_trading
    monkeypatch.setattr(paper_trading, "load_state", lambda book="main": {"equity_history": []})
    return tmp_path


def _temiz_hafta(kok):
    ml = kok / "ml"
    gunler = ["2026-10-26", "2026-10-27", "2026-10-28"]
    _yaz_csv(ml / "predictions.csv",
             [_tahmin(f"{g}T15:40:00", "AKBNK", g) for g in gunler], ALANLAR)
    _yaz_csv(ml / "golge_d.csv",
             [{"bar_gunu": g, "symbol": "AKBNK", "skor": "0.5", "kayit": g, "geriye_donuk": "0"}
              for g in gunler], ["bar_gunu", "symbol", "skor", "kayit", "geriye_donuk"])
    _yedek_gunu(kok / "yedek", "20261030")
    _sinama_yaz(kok / "geri_yukleme_sinama.jsonl", _sinama("2026-10-20 18:00:00"))
    (ml / "golge_d_rapor.json").write_text(json.dumps(
        {"sinav_gunu": 7, "esik_gun": 60, "karar": {"durum": "TOPLANIYOR"}}), encoding="utf-8")
    (ml / "selftest.json").write_text(json.dumps(
        {"computed_at": "2026-10-30T09:00:00", "overall": "WARN", "counts": {"PASS": 12, "WARN": 1},
         "checks": [{"status": "PASS", "title": "a"}, {"status": "WARN", "title": "Drift"}]}),
        encoding="utf-8")


def test_ozet_temiz_hafta_iyi(kurulum):
    _temiz_hafta(kurulum)
    oz = ho.ozet(PZT + dt.timedelta(days=2), CUMA_OGLEN)

    assert oz["durum"] == "iyi", oz["uyarilar"]
    assert oz["hafta"]["pazartesi"] == "2026-10-26"
    assert oz["hafta"]["onceki"] == "2026-10-19"
    assert oz["hafta"]["sonraki"] is None          # gelecek hafta henüz gelmedi
    assert oz["hafta"]["devam_ediyor"] is True
    assert oz["model"]["golge"] == {"sinav_gunu": 7, "esik_gun": 60, "durum": "TOPLANIYOR"}
    # Öz denetimde yalnız sorunlu satırlar taşınır; WARN tek başına uyarı değildir.
    assert oz["model"]["oz_denetim"]["sorunlar"] == [{"durum": "WARN", "baslik": "Drift"}]
    json.dumps(oz)                                  # uç nokta için serileşebilir olmalı


def test_ozet_aksayan_hafta_uyarir(kurulum):
    _temiz_hafta(kurulum)
    ml = kurulum / "ml"
    # Çarşamba kaydı yok; gölgede salı yok; bir tahmin vadesi geçmiş ama değerlendirilmemiş.
    _yaz_csv(ml / "predictions.csv", [
        _tahmin("2026-10-26T15:40:00", "AKBNK", "2026-10-26"),
        _tahmin("2026-10-27T15:40:00", "AKBNK", "2026-10-27"),
        _tahmin("2026-10-06T15:40:00", "THYAO", "2026-10-06"),
    ], ALANLAR)
    _yaz_csv(ml / "golge_d.csv", [{"bar_gunu": "2026-10-26", "symbol": "AKBNK", "skor": "0.5",
                                   "kayit": "x", "geriye_donuk": "0"}],
             ["bar_gunu", "symbol", "skor", "kayit", "geriye_donuk"])
    # Son yedek 4 gün önce.
    import shutil
    shutil.rmtree(kurulum / "yedek")
    _yedek_gunu(kurulum / "yedek", "20261026")
    oz = ho.ozet(PZT, CUMA_OGLEN)

    assert oz["durum"] == "dikkat"
    metin = " ".join(oz["uyarilar"])
    assert "Çarşamba için tahmin kaydı yok" in metin
    assert "Gölge sınav kaydı eksik: Salı" in metin
    assert "1 tahminin vadesi doldu" in metin
    assert "Son yedek 4 gün önce" in metin


def test_ozet_yedek_klasoru_baglanmamis(kurulum):
    _temiz_hafta(kurulum)
    import shutil
    shutil.rmtree(kurulum / "yedek")
    oz = ho.ozet(PZT, CUMA_OGLEN)
    assert oz["yedek"] == {"erisim": False}
    assert any("Yedek klasörüne ulaşılamıyor" in u for u in oz["uyarilar"])


def test_ozet_gecmis_hafta_sonraki_bagi_var(kurulum):
    _temiz_hafta(kurulum)
    oz = ho.ozet(dt.date(2026, 10, 20), CUMA_OGLEN)
    assert oz["hafta"]["sonraki"] == "2026-10-26"
    assert oz["hafta"]["devam_ediyor"] is False


def test_gecmis_hafta_hic_yedek_yoksa_uyarir(kurulum):
    _temiz_hafta(kurulum)                       # tek yedek 30 Ekim
    _yedek_gunu(kurulum / "yedek", "20261015")  # saklanan en eski: 15 Ekim
    oz = ho.ozet(dt.date(2026, 10, 20), CUMA_OGLEN)
    assert any("Bu hafta hiç yedek alınmadı" in u for u in oz["uyarilar"])
    # Saklama süresinden eski hafta: uyarı yok, "artık saklanmıyor".
    oz = ho.ozet(dt.date(2026, 10, 6), CUMA_OGLEN)
    assert oz["yedek"]["saklanmiyor"] is True
    assert not any("yedek" in u.lower() for u in oz["uyarilar"])


def test_geri_yukleme_sinamasi_uyarilari(kurulum):
    _temiz_hafta(kurulum)                       # son sınama 20 Ekim, geçti → uyarı yok
    kayit = kurulum / "geri_yukleme_sinama.jsonl"
    oz = ho.ozet(PZT, CUMA_OGLEN)
    assert oz["durum"] == "iyi", oz["uyarilar"]
    assert oz["geri_yukleme"]["son"]["yas_gun"] == 10

    # Ayda bir sınanır; 40 gün önce geçmiş olması yetmez.
    _sinama_yaz(kayit, _sinama("2026-09-20 18:00:00"))
    metin = " ".join(ho.ozet(PZT, CUMA_OGLEN)["uyarilar"])
    assert "en son 40 gün önce sınandı" in metin

    # Son sınama geçmediyse ilk sorun söylenir.
    _sinama_yaz(kayit, _sinama("2026-10-29 01:00:00", "KALDI", ["postgres dökümü yüklenemedi: x"]))
    metin = " ".join(ho.ozet(PZT, CUMA_OGLEN)["uyarilar"])
    assert "Son geri yükleme sınaması (29.10.2026) geçmedi: postgres dökümü yüklenemedi" in metin

    kayit.unlink()
    metin = " ".join(ho.ozet(PZT, CUMA_OGLEN)["uyarilar"])
    assert "henüz hiç sınanmadı" in metin

    # Şu anki durumdur: geçmiş haftada uyarı olarak tekrarlanmaz.
    oz = ho.ozet(dt.date(2026, 10, 20), CUMA_OGLEN)
    assert not any("geri yükleme" in u for u in oz["uyarilar"]), oz["uyarilar"]
