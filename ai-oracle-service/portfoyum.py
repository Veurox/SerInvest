"""
Portföyüm — kullanıcının GERÇEK varlıkları (14.12.2026)
=======================================================
Soru: "Param bugün ne yaptı?" Modelin sanal portföyünden (paper_trading)
AYRIDIR ve model burada hiçbir şey önermez. Modelin hisse sıralayamadığı
ölçüldü (docs/MODEL_KANIT.md); eski Portföyüm sayfasındaki "TUT/SAT/EKLE"
tavsiyesi bu yüzden bilerek gelmedi.

Varlık türleri ve miktar birimi
  HISSE — BIST hissesi, adet
  ALTIN — 24 ayar gram altın, gram (tek satır, kodu GRAM)
  GUMUS — gram gümüş, gram (tek satır, kodu GRAM; 14.12.2026 eklendi)
  FON   — TEFAS fonu, pay adedi
Her varlık: miktar + ortalama BİRİM maliyet (TL). Kullanıcı toplam maliyeti
girerse birim maliyet ondan hesaplanır. Alım satım yapınca tek satır güncellenir
(kullanıcı kararı 14.12.2026: işlem defteri değil, miktar + ortalama maliyet).

Fiyat
  hisse — yfinance KOD.IS günlük bar, HAM kapanış (temettü düzeltmesiz: aracı
          kurumun gösterdiği fiyat). Seans içinde son bar o günün anlık fiyatı.
  altın — ons ($, GC=F) × USD/TRY ÷ 31,1035. Üst şeritteki gram altınla aynı
          hesap; bankanın alış fiyatı alış-satış farkı kadar altında kalır.
  gümüş — aynı hesap, ons gümüş (SI=F). Gümüşte bankanın alış-satış farkı
          altındakinden geniştir; piyasa değeriyle banka fiyatı daha çok ayrışır.
  fon   — TEFAS birim pay değeri, tefas-service üzerinden. Portföydeki fonlar
          koduyla tazelenir (izlenen dört kategorinin dışındakiler de).

Günlük değişim
  (bugünkü fiyat − önceki fiyat) × BUGÜNKÜ miktar. Gün içinde alınan hisse
  kâr gibi görünmez; yalnız piyasanın hareketi ölçülür.

Günlük kayıt
  Her işlem günü 18:40'ta (arife 13:40) bir kayıt — akşam özeti buradan
  beslenecek. Kullanıcı kararı (14.12.2026): fonlar en son yayımlanan günün
  fiyatıyla, TARİHİ YAZILI. Makine o saatte kapalıysa ertesi açılışta son
  kapanmış işlem günü sonradan kaydedilir (bugünkü miktarlarla; `sonradan`).

Dosyalar (oracle-data → günlük yedekte ve aylık geri yükleme sınamasında)
  portfoyum.json         — varlıklar
  portfoyum_gunluk.jsonl — işlem günü başına bir kayıt
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import threading
import time
import uuid
from pathlib import Path

import requests

import bicim
import takvim
from ml.atomic import write_json
from ml.config import ML_DIR

VERI_KOK = ML_DIR.parent
VARLIK_DOSYASI = VERI_KOK / "portfoyum.json"
GUNLUK_DOSYASI = VERI_KOK / "portfoyum_gunluk.jsonl"
TEFAS_URL = os.environ.get("TEFAS_URL", "http://tefas-service:5003")

ONS_GRAM = 31.1035                      # bir troy ons, gram
TURLER = {"HISSE": "Hisse", "ALTIN": "Gram altın", "GUMUS": "Gram gümüş", "FON": "Fon"}
MADEN_KOD = "GRAM"
# Değerli madenler: ons fiyatının yfinance sembolü ve görünen ad.
MADENLER = {
    "ALTIN": {"yf": "GC=F", "ad": "Gram altın (24 ayar)"},
    "GUMUS": {"yf": "SI=F", "ad": "Gram gümüş"},
}
FIYAT_ONBELLEK_SN = 300                 # aynı sembolü 5 dk içinde yeniden indirme
GECMIS = "1mo"                          # günlük bar geçmişi (sonradan kayıt için pay)

_KILIT = threading.RLock()
_ONBELLEK: dict[str, tuple[float, list]] = {}


class PortfoyHatasi(ValueError):
    """Kullanıcıya olduğu gibi gösterilecek doğrulama hatası."""


# ── Varlıklar ────────────────────────────────────────────────────────────────

def varliklar(yol: Path | None = None) -> list[dict]:
    """Kayıtlı varlıklar. Dosya BOZUKSA hata verir — boş sayıp üstüne yazmak
    kullanıcının girdiği her şeyi silerdi."""
    yol = yol or VARLIK_DOSYASI
    try:
        d = json.loads(yol.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    return list(d.get("varliklar", []))


def _yaz(liste: list[dict], yol: Path | None = None) -> None:
    write_json(yol or VARLIK_DOSYASI, {"surum": 1, "varliklar": liste})


def _sayi(v, ad: str) -> float | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise PortfoyHatasi(f"{ad} sayı olmalı.") from None
    if not math.isfinite(x):
        raise PortfoyHatasi(f"{ad} sayı olmalı.")
    return x


def _anahtar(v: dict) -> str:
    return f"{v['tur']}:{v['kod']}"


def _dogrula_kaynak(tur: str, kod: str, fon_kodlari: list[str]) -> str | None:
    """Kod gerçekten fiyat veriyor mu? Döner: görünen ad (biliniyorsa)."""
    if tur == "HISSE":
        if hisse_fiyati(kod) is None:
            raise PortfoyHatasi(f"{kod} için borsa fiyatı alınamadı. Kod yanlış olabilir "
                                f"(ör. ASELS, THYAO) ya da internet bağlantısı yok.")
        return None
    if tur == "FON":
        durum = tefas_bildir(fon_kodlari + [kod])
        if durum is None:
            raise PortfoyHatasi("TEFAS servisine ulaşılamadı; fon şu an doğrulanamıyor.")
        if not (durum.get(kod) or {}).get("bulundu"):
            raise PortfoyHatasi(f"TEFAS'ta {kod} kodlu fon bulunamadı.")
        f = fon_fiyati(kod)
        return (f or {}).get("ad")
    return MADENLER[tur]["ad"]


def kaydet(girdi: dict, simdi: dt.datetime | None = None, dogrula: bool = True) -> dict:
    """
    Yeni varlık ekler ya da `id` verilmişse günceller. Döner: kaydedilen varlık.

    girdi: tur, kod (madende gerekmez), miktar, birim_maliyet YA DA toplam_maliyet,
    not (isteğe bağlı), id (güncellemede).
    """
    simdi = simdi or dt.datetime.now()
    tur = str(girdi.get("tur") or "").strip().upper()
    if tur not in TURLER:
        raise PortfoyHatasi("Tür hisse, altın, gümüş ya da fon olmalı.")
    if tur in MADENLER:
        kod = MADEN_KOD
    else:
        kod = str(girdi.get("kod") or "").strip().upper()
        if kod.endswith(".IS"):
            kod = kod[:-3]
        if not (kod.isascii() and kod.isalnum() and 2 <= len(kod) <= 6):
            raise PortfoyHatasi("Kod 2–6 harf ya da rakam olmalı (ör. ASELS, AFT).")
    miktar = _sayi(girdi.get("miktar"), "Miktar")
    if miktar is None or miktar <= 0:
        raise PortfoyHatasi("Miktar sıfırdan büyük olmalı.")
    birim = _sayi(girdi.get("birim_maliyet"), "Birim maliyet")
    toplam = _sayi(girdi.get("toplam_maliyet"), "Toplam maliyet")
    if birim is None and toplam is not None:
        birim = toplam / miktar
    if birim is None or birim <= 0:
        raise PortfoyHatasi("Maliyet sıfırdan büyük olmalı (birim ya da toplam).")
    notu = str(girdi.get("not") or "").strip()[:200]
    vid = str(girdi.get("id") or "").strip() or None

    with _KILIT:
        liste = varliklar()
    mevcut = next((v for v in liste if v["id"] == vid), None) if vid else None
    if vid and mevcut is None:
        raise PortfoyHatasi("Düzenlenecek varlık bulunamadı.")
    if any(v["tur"] == tur and v["kod"] == kod and v["id"] != vid for v in liste):
        ad = TURLER[tur] if tur in MADENLER else kod
        raise PortfoyHatasi(f"{ad} zaten listede — o satırı düzenle.")

    ad = mevcut.get("ad") if mevcut and mevcut["tur"] == tur and mevcut["kod"] == kod else None
    if dogrula and (mevcut is None or mevcut["tur"] != tur or mevcut["kod"] != kod):
        fonlar = [v["kod"] for v in liste if v["tur"] == "FON" and v["id"] != vid]
        ad = _dogrula_kaynak(tur, kod, fonlar)

    an = simdi.isoformat(timespec="seconds")
    kayit = {
        "id": vid or uuid.uuid4().hex[:10],
        "tur": tur, "kod": kod, "ad": ad,
        "miktar": miktar, "birim_maliyet": round(birim, 6), "not": notu,
        "eklendi": mevcut["eklendi"] if mevcut else an,
        "guncellendi": an,
    }
    with _KILIT:
        liste = varliklar()                      # araya başka yazım girdiyse onu koru
        liste = [kayit if v["id"] == kayit["id"] else v for v in liste]
        if mevcut is None:
            liste.append(kayit)
        _yaz(liste)
    return kayit


def sil(vid: str) -> None:
    with _KILIT:
        liste = varliklar()
        kalan = [v for v in liste if v["id"] != vid]
        if len(kalan) == len(liste):
            raise PortfoyHatasi("Silinecek varlık bulunamadı.")
        _yaz(kalan)
    # Fon listesi TEFAS servisinde de güncellensin (başarısızlık önemsiz).
    tefas_bildir([v["kod"] for v in kalan if v["tur"] == "FON"])


# ── Fiyatlar ─────────────────────────────────────────────────────────────────

def _gunluk_kapanislar(yf_sym: str) -> list[tuple[str, float]]:
    """[(YYYY-AA-GG, ham kapanış)] eskiden yeniye. Önbellekli (5 dk)."""
    simdi = time.time()
    hit = _ONBELLEK.get(yf_sym)
    if hit and simdi - hit[0] < FIYAT_ONBELLEK_SN:
        return hit[1]
    import pandas as pd
    import yfinance as yf
    df = yf.download(yf_sym, period=GECMIS, interval="1d", auto_adjust=False,
                     progress=False, threads=False)
    seri: list[tuple[str, float]] = []
    if df is not None and len(df):
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.droplevel(1)
        s = df["Close"].squeeze().dropna()
        seri = [(pd.Timestamp(i).strftime("%Y-%m-%d"), float(v)) for i, v in s.items() if float(v) > 0]
    if seri:
        _ONBELLEK[yf_sym] = (simdi, seri)
    return seri


def iki_nokta(seri: list[tuple[str, float]], gun: str | None = None) -> dict | None:
    """Serinin `gun`e kadarki (dahil) son fiyatı ve ondan önceki fiyat."""
    s = [p for p in seri if gun is None or p[0] <= gun]
    if not s:
        return None
    t, f = s[-1]
    out = {"fiyat": f, "tarih": t, "onceki": None, "onceki_tarih": None}
    if len(s) > 1:
        out["onceki"], out["onceki_tarih"] = s[-2][1], s[-2][0]
    return out


def hisse_fiyati(kod: str, gun: str | None = None) -> dict | None:
    return iki_nokta(_gunluk_kapanislar(f"{kod}.IS"), gun)


def maden_fiyati(tur: str, gun: str | None = None) -> dict | None:
    """Gram fiyatı (TL): ons ($) × USD/TRY ÷ 31,1035."""
    ons = iki_nokta(_gunluk_kapanislar(MADENLER[tur]["yf"]), gun)
    kur = iki_nokta(_gunluk_kapanislar("USDTRY=X"), gun)
    if not ons or not kur:
        return None
    out = {"fiyat": ons["fiyat"] * kur["fiyat"] / ONS_GRAM,
           "tarih": max(ons["tarih"], kur["tarih"]),
           "onceki": None, "onceki_tarih": None, "ad": MADENLER[tur]["ad"]}
    if ons["onceki"] and kur["onceki"]:
        out["onceki"] = ons["onceki"] * kur["onceki"] / ONS_GRAM
        out["onceki_tarih"] = max(ons["onceki_tarih"], kur["onceki_tarih"])
    return out


def tefas_bildir(kodlar: list[str]) -> dict | None:
    """Portföydeki fon kodlarını TEFAS servisine bildirir; gerekenler koduyla
    tazelenir. Döner: kod → {bulundu, son_gun, ...}; servise ulaşılamazsa None."""
    try:
        r = requests.post(f"{TEFAS_URL}/portfoy-fonlari", json={"kodlar": kodlar},
                          timeout=10 + 8 * len(kodlar))
        r.raise_for_status()
        return r.json().get("fonlar") or {}
    except Exception as e:
        print(f"[portföyüm] TEFAS bildirimi başarısız: {e}")
        return None


def fon_fiyati(kod: str, gun: str | None = None) -> dict | None:
    try:
        r = requests.get(f"{TEFAS_URL}/fon/{kod}", params={"gun": 40}, timeout=8)
    except Exception as e:
        print(f"[portföyüm] fon {kod} okunamadı: {e}")
        return None
    if r.status_code != 200:
        return None
    j = r.json()
    seri = [(str(n["t"])[:10], float(n["f"])) for n in j.get("nokta", []) if n.get("f")]
    out = iki_nokta(seri, gun)
    if out:
        out["ad"] = j.get("unvan") or None
    return out


def fiyatlari_topla(liste: list[dict], gun: str | None = None) -> dict[str, dict | None]:
    """Her varlığın fiyatı; alınamayan None. `gun` verilirse o güne kadarki."""
    fonlar = sorted({v["kod"] for v in liste if v["tur"] == "FON"})
    if fonlar:
        tefas_bildir(fonlar)                    # en son yayımlanan fiyat depoya gelsin
    out: dict[str, dict | None] = {}
    for v in liste:
        try:
            if v["tur"] == "HISSE":
                out[_anahtar(v)] = hisse_fiyati(v["kod"], gun)
            elif v["tur"] in MADENLER:
                out[_anahtar(v)] = maden_fiyati(v["tur"], gun)
            else:
                out[_anahtar(v)] = fon_fiyati(v["kod"], gun)
        except Exception as e:
            print(f"[portföyüm] {v['kod']} fiyatı alınamadı: {e}")
            out[_anahtar(v)] = None
    return out


# ── Değerleme (saf) ──────────────────────────────────────────────────────────

def _r(x, n=2):
    return None if x is None else round(x, n)


def degerle(liste: list[dict], fiyatlar: dict[str, dict | None]) -> dict:
    """Varlıklar + fiyatlar → satırlar, toplamlar, dağılım. Ağ yok."""
    satirlar = []
    for v in liste:
        f = fiyatlar.get(_anahtar(v))
        maliyet = v["miktar"] * v["birim_maliyet"]
        s = {"id": v["id"], "tur": v["tur"], "kod": v["kod"],
             "ad": v.get("ad") or (f or {}).get("ad"),
             "miktar": v["miktar"], "birim_maliyet": v["birim_maliyet"], "not": v.get("not", ""),
             "maliyet": maliyet, "fiyat": None, "fiyat_tarihi": None,
             "onceki_fiyat": None, "onceki_tarihi": None,
             "deger": None, "kz": None, "kz_oran": None, "gunluk": None, "gunluk_oran": None}
        if f and f.get("fiyat"):
            deger = v["miktar"] * f["fiyat"]
            s.update(fiyat=f["fiyat"], fiyat_tarihi=f["tarih"], deger=deger,
                     kz=deger - maliyet, kz_oran=deger / maliyet - 1 if maliyet else None)
            if f.get("onceki"):
                s.update(onceki_fiyat=f["onceki"], onceki_tarihi=f["onceki_tarih"],
                         gunluk=v["miktar"] * (f["fiyat"] - f["onceki"]),
                         gunluk_oran=f["fiyat"] / f["onceki"] - 1)
        satirlar.append(s)

    fiyatli = [s for s in satirlar if s["deger"] is not None]
    degisen = [s for s in fiyatli if s["gunluk"] is not None]
    deger = sum(s["deger"] for s in fiyatli)
    maliyet = sum(s["maliyet"] for s in fiyatli)        # K/Z yalnız fiyatı bilinenlerden
    gunluk = sum(s["gunluk"] for s in degisen)
    taban = sum(s["miktar"] * s["onceki_fiyat"] for s in degisen)
    dagilim = []
    for tur, ad in TURLER.items():
        d = sum(s["deger"] for s in fiyatli if s["tur"] == tur)
        if any(s["tur"] == tur for s in satirlar):
            dagilim.append({"tur": tur, "ad": ad, "deger": _r(d),
                            "oran": _r(d / deger, 6) if deger else None})
    fon_tarihleri = sorted({s["fiyat_tarihi"] for s in fiyatli if s["tur"] == "FON"})

    for s in satirlar:
        for a in ("maliyet", "deger", "kz", "gunluk"):
            s[a] = _r(s[a])
        for a in ("kz_oran", "gunluk_oran"):
            s[a] = _r(s[a], 6)
    return {
        "varliklar": satirlar,
        "toplam": {
            "deger": _r(deger), "maliyet": _r(maliyet),
            "kz": _r(deger - maliyet) if fiyatli else None,
            "kz_oran": _r(deger / maliyet - 1, 6) if maliyet else None,
            "gunluk": _r(gunluk) if degisen else None,
            "gunluk_oran": _r(gunluk / taban, 6) if taban else None,
            "eksik": [TURLER[s["tur"]] if s["tur"] in MADENLER else s["kod"]
                      for s in satirlar if s["deger"] is None],
        },
        "dagilim": dagilim,
        "fon_tarihleri": fon_tarihleri,
    }


# ── Günlük kayıt ─────────────────────────────────────────────────────────────

def kayitlar(yol: Path | None = None) -> list[dict]:
    yol = yol or GUNLUK_DOSYASI
    out = []
    try:
        with open(yol, encoding="utf-8") as f:
            for satir in f:
                try:
                    k = json.loads(satir)
                except ValueError:
                    continue
                if isinstance(k, dict) and k.get("gun"):
                    out.append(k)
    except FileNotFoundError:
        pass
    return out


def gunluk_kayit(simdi: dt.datetime | None = None, yol: Path | None = None) -> dict | None:
    """
    Son kapanmış işlem gününün kaydı yoksa alır (18:40 / arife 13:40 / açılış).
    Varlık yoksa ya da o günün kaydı varsa hiçbir şey yapmaz. Döner: kayıt ya da None.
    """
    simdi = simdi or dt.datetime.now()
    yol = yol or GUNLUK_DOSYASI
    liste = varliklar()
    if not liste:
        return None
    gun = takvim.son_kapanmis_islem_gunu(simdi)
    with _KILIT:
        if any(k["gun"] == gun for k in kayitlar(yol)):
            return None
    d = degerle(liste, fiyatlari_topla(liste, gun=gun))
    k = {
        "gun": gun,
        "kayit": simdi.isoformat(timespec="seconds"),
        # Makine 18:40'ta kapalıydı: ertesi açılışta, BUGÜNKÜ miktarlarla.
        "sonradan": gun != simdi.date().isoformat(),
        "toplam": d["toplam"], "dagilim": d["dagilim"], "fon_tarihleri": d["fon_tarihleri"],
        "varliklar": [{a: s[a] for a in ("tur", "kod", "miktar", "birim_maliyet", "fiyat",
                                         "fiyat_tarihi", "onceki_fiyat", "deger", "gunluk")}
                      for s in d["varliklar"]],
    }
    with _KILIT:
        if any(x["gun"] == gun for x in kayitlar(yol)):
            return None
        with open(yol, "a", encoding="utf-8") as f:
            f.write(json.dumps(k, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
    print(f"[portföyüm] {gun} kaydı: değer {k['toplam']['deger']}, günlük {k['toplam']['gunluk']}")
    return k


# ── Metin ────────────────────────────────────────────────────────────────────

AYLAR = ["", "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
         "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


def _tarih(iso: str) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{d.day} {AYLAR[d.month]}"


def _tl(x: float | None, isaret: bool = False) -> str:
    return "—" if x is None else f"{bicim.sayi(x, 0, isaret)} ₺"


def ozet_metni(k: dict) -> str:
    """Günlük kaydın düz Türkçe özeti — akşam bildirimi buradan yazılacak."""
    t = k["toplam"]
    parca = []
    if t.get("gunluk") is not None and t.get("gunluk_oran") is not None:
        if abs(t["gunluk_oran"]) < 0.00005:
            parca.append(f"Portföyün {_tarih(k['gun'])} günü değişmedi: {_tl(t['deger'])}.")
        else:
            yon = "arttı" if t["gunluk"] > 0 else "azaldı"
            parca.append(f"Portföyün {_tarih(k['gun'])} günü {bicim.oran_yuzde(abs(t['gunluk_oran']), 2)} "
                         f"{yon} ({_tl(t['gunluk'], True)}) ve {_tl(t['deger'])} oldu.")
    else:
        parca.append(f"Portföyün {_tarih(k['gun'])} değeri {_tl(t['deger'])}.")
    if t.get("kz") is not None:
        parca.append(f"Toplam kâr/zarar {_tl(t['kz'], True)} ({bicim.oran_yuzde(t.get('kz_oran'), 1, True)}).")
    ft = k.get("fon_tarihleri") or []
    if ft:
        parca.append("Fonlar " + " / ".join(_tarih(x) for x in ft) + " fiyatıyla.")
    if t.get("eksik"):
        parca.append("Fiyatı alınamayan: " + ", ".join(t["eksik"]) + ".")
    return " ".join(parca)


# ── Ekran ────────────────────────────────────────────────────────────────────

def durum(simdi: dt.datetime | None = None) -> dict:
    """Şu anki değerleme + son günlük kayıt. Arayüz ve uç nokta buradan."""
    simdi = simdi or dt.datetime.now()
    liste = varliklar()
    d = degerle(liste, fiyatlari_topla(liste)) if liste else degerle([], {})
    son = (kayitlar() or [None])[-1]
    d.update({
        "hesaplandi": simdi.isoformat(timespec="seconds"),
        "seans_suruyor": takvim.islem_suruyor_mu(simdi),
        "son_kayit": ({"gun": son["gun"], "kayit": son["kayit"], "sonradan": son.get("sonradan"),
                       "toplam": son["toplam"], "metin": ozet_metni(son)} if son else None),
    })
    return d
