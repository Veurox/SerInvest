"""
Haftalık özet — PLAN_2026-10 Faz 4 "Sürekli işletim" (07.12.2026)
====================================================================
Soru: "Bu hafta sistem işini yaptı mı?" Program akşamları sık sık kapalı
kalıyor; kaçan günler sonradan tamamlanıyor, yedek makine açıkken alınıyor,
değerlendirme 19:00'da koşuyor. Bunların her biri ayrı ekranda ve ayrı
günlükte duruyordu — bir haftada neyin aksadığını görmek için hepsine tek
tek bakmak gerekiyordu.

Bölümler (planın üç maddesi + modelin haftası):
  • İşlem günleri — her gün: canlı mı kaydedildi, sonradan mı tamamlandı,
    hiç mi yok; gölge sınav kaydı da.
  • Vadesi dolan tahminler — bu hafta yargılanması gerekenler; vadesi geçip
    değerlendirilmemiş olan varsa uyarı (değerlendirme akşam 19:00'da, makine
    o saatte kapalıysa birikir).
  • Yedek — her günün yedeği var mı, en son yedek ne zaman; yedekten geri
    yükleme en son ne zaman sınandı ve geçti mi (yedek servisi 30 günde bir
    sınar — scripts/geri_yukleme_sina.sh).
  • Disk — veri ve yedek klasörlerinin boyu; haftalık büyüme GÜNLÜK ÖLÇÜM
    kaydından (disk_olcum.jsonl). Ölçüm geçmişi olmadan büyüme hesaplanamaz,
    bu yüzden ölçüm zamanlayıcıyla her gün alınır.
  • Model — haftanın tahmin/AL sayısı, deneme portföyünün haftası, gölge
    sınav ilerlemesi, öz denetim.

Hiçbir şeyi DEĞİŞTİRMEZ; yalnız okur. Tek yazdığı dosya disk ölçüm kaydı.
Ağ kullanmaz (testler tmp_path ile koşar — tests/conftest.py kuralı).
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
from pathlib import Path

import takvim
from ml.config import EVAL_MIN_AGE_DAYS, ML_DIR, PREDICTION_LOG, SELFTEST_FILE as SELFTEST
from ml.golge_sinav import ILK_GUN as GOLGE_ILK_GUN, LOG_FILE as GOLGE_LOG, RAPOR_FILE as GOLGE_RAPOR
# Geriye dönük kaydın başladığı gün: bundan önceki "eksik" günler o zamanki
# düzenin sonucu, bugün düzeltilecek bir şey değil.
from ml_live import GERIYE_DONUK_BASLANGIC as KAYIT_BASLANGIC

# Yedek klasörü oracle'a salt okunur bağlı (docker-compose: ./backups:/backups:ro).
YEDEK_KOK = Path(os.environ.get("YEDEK_KOK", "/backups/otomatik"))
# Veri klasörü = oracle-data (konteynerde /app/models). ML_DIR onun alt klasörü.
VERI_KOK = ML_DIR.parent
OLCUM_DOSYASI = ML_DIR / "disk_olcum.jsonl"
# Geri yükleme sınaması kaydı — yedek servisi yazar (backups/geri_yukleme_sinama.jsonl).
GERI_YUKLEME_KAYDI = Path(os.environ.get("GERI_YUKLEME_KAYDI",
                                         str(YEDEK_KOK.parent / "geri_yukleme_sinama.jsonl")))

# Uyarı eşikleri
YEDEK_YAS_UYARI_GUN = 2                # son yedek bundan eskiyse uyar
# Yedek servisi 30 günde bir sınar; makine birkaç gün kapalı kalabilir.
GERI_YUKLEME_UYARI_GUN = 35
DISK_BUYUME_UYARI_BAYT = 50 * 1024**2  # haftada 50 MB'den fazla büyüme
EN_BUYUK_DOSYA = 15                    # ölçümde tutulan dosya sayısı

GUN_ADLARI = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
# Portföy karşılaştırmasında hafta öncesi taban en fazla bu kadar eski olabilir
# (önceki perşembe/cuma). Daha eskiyse "bu hafta" değil, makinenin kapalı
# kaldığı günleri de içeren bir dönem karşılaştırılmış olur.
PORTFOY_TABAN_AZAMI_GUN = 4


# ── Yardımcılar ──────────────────────────────────────────────────────────────

def hafta(gun: dt.date) -> tuple[dt.date, dt.date]:
    """Günün haftası: (pazartesi, pazar)."""
    pzt = gun - dt.timedelta(days=gun.weekday())
    return pzt, pzt + dt.timedelta(days=6)


def _oku_csv(yol: Path) -> list[dict]:
    if not yol.exists():
        return []
    with open(yol, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _oku_json(yol: Path) -> dict | None:
    try:
        return json.loads(yol.read_text(encoding="utf-8")) if yol.exists() else None
    except Exception:
        return None


def _bar_gunu(r: dict) -> str:
    """Tahminin bar günü; eski satırlarda kayıt tarihi (ml_live.kayit_anahtari ile aynı)."""
    return r.get("bar_gunu") or (r.get("timestamp") or "")[:10]


def _klasor_boyu(kok: Path) -> tuple[int, dict[str, int]]:
    """Toplam bayt + en büyük dosyalar {göreli yol: bayt}."""
    toplam, dosyalar = 0, []
    if not kok.exists():
        return 0, {}
    for kl, _, adlar in os.walk(kok):
        for ad in adlar:
            p = Path(kl) / ad
            try:
                b = p.stat().st_size
            except OSError:
                continue
            toplam += b
            dosyalar.append((b, p.relative_to(kok).as_posix()))
    dosyalar.sort(reverse=True)
    return toplam, {yol: b for b, yol in dosyalar[:EN_BUYUK_DOSYA]}


# ── 1. İşlem günleri ─────────────────────────────────────────────────────────

def islem_gunleri(pzt: dt.date, simdi: dt.datetime, tahminler: list[dict],
                  golge: list[dict]) -> list[dict]:
    """Pazartesi–cuma, her gün için kayıt durumu."""
    sayim: dict[str, dict] = {}
    for r in tahminler:
        g = _bar_gunu(r)
        s = sayim.setdefault(g, {"n": 0, "geriye": 0})
        s["n"] += 1
        s["geriye"] += r.get("geriye_donuk") == "1"
    golge_gun: dict[str, bool] = {}
    for r in golge:
        golge_gun[r["bar_gunu"]] = golge_gun.get(r["bar_gunu"], False) or r.get("geriye_donuk") == "1"

    son_kapanan = takvim.son_kapanmis_islem_gunu(simdi)
    out = []
    for i in range(5):
        g = (pzt + dt.timedelta(days=i)).isoformat()
        d: dict = {"gun": g, "ad": GUN_ADLARI[i], "n_tahmin": sayim.get(g, {}).get("n", 0),
                   "yarim": g in takvim.YARIM_GUNLER, "golge": None}
        if not takvim.islem_gunu_mu(g):
            d.update(durum="tatil", aciklama=takvim.TATILLER.get(g, "Tatil"))
            out.append(d)
            continue
        s = sayim.get(g)
        # Bugünün kaydı akşam analiz turunda yazılır; kapanışla tur arasında
        # "eksik" demek yanlış alarm olur.
        if g > son_kapanan or (s is None and g == simdi.date().isoformat()):
            d["durum"] = "bekliyor"
        elif s is None:
            d["durum"] = "eksik" if g >= KAYIT_BASLANGIC else "kayit_oncesi"
        elif s["geriye"] == s["n"]:
            d["durum"] = "sonradan"
        else:
            d["durum"] = "canli"
        if g >= GOLGE_ILK_GUN and g <= son_kapanan:
            d["golge"] = ("sonradan" if golge_gun[g] else "canli") if g in golge_gun else "eksik"
        out.append(d)
    return out


# ── 2. Tahminler: haftanın kayıtları ve vadesi dolanlar ──────────────────────

def _eval_parcala(e: str) -> tuple[str | None, float | None, float | None]:
    p = (e or "").split("|")
    def f(i):
        try:
            return float(p[i]) if len(p) > i and p[i] != "" else None
        except ValueError:
            return None
    return (p[0] or None) if p else None, f(1), f(2)


def tahmin_ozeti(pzt: dt.date, paz: dt.date, bugun_utc: dt.date,
                 tahminler: list[dict]) -> dict:
    """
    • Hafta: bar günü bu haftada olan tahminler.
    • Vadesi dolan: yargı tarihi (kayıt + EVAL_MIN_AGE_DAYS takvim günü —
      ml_live.maturity ile aynı kural) bu haftaya düşenler.
    """
    a, b = pzt.isoformat(), paz.isoformat()
    hafta_r = [r for r in tahminler if a <= _bar_gunu(r) <= b]
    al_r = [r for r in hafta_r if r.get("rec_dir") == "BUY"]

    vade: list[dict] = []
    for r in tahminler:
        try:
            ts = dt.datetime.fromisoformat(r["timestamp"])
        except Exception:
            continue
        yargi = ts.date() + dt.timedelta(days=EVAL_MIN_AGE_DAYS)
        if pzt <= yargi <= paz and yargi <= bugun_utc:
            vade.append({**r, "_yargi": yargi})

    degerlendi = [r for r in vade if r.get("eval")]
    # Yargı günü geçmiş ama hâlâ değerlendirilmemiş: değerlendirme 19:00 işi
    # kaçmış demektir. Yargı günü BUGÜN olanlar henüz gecikmiş sayılmaz.
    geciken = [r for r in vade if not r.get("eval") and r["_yargi"] < bugun_utc]

    def sonuc_say(rs: list[dict]) -> dict:
        say = {"UP": 0, "DOWN": 0, "NEUTRAL": 0}
        getiriler = []
        for r in rs:
            etiket, _, gercek = _eval_parcala(r["eval"])
            if etiket in say:
                say[etiket] += 1
            if gercek is not None:
                getiriler.append(gercek)
        return {"n": len(rs), "hedef": say["UP"], "stop": say["DOWN"], "ortada": say["NEUTRAL"],
                "ort_getiri": round(sum(getiriler) / len(getiriler), 4) if getiriler else None}

    return {
        "hafta": {"tahmin": len(hafta_r), "al": len(al_r),
                  "al_semboller": sorted({r["symbol"] for r in al_r}),
                  "sembol": len({r["symbol"] for r in hafta_r})},
        "vade": {"toplam": len(vade), "degerlendirilen": len(degerlendi),
                 "geciken": len(geciken),
                 "al": sonuc_say([r for r in degerlendi if r.get("rec_dir") == "BUY"]),
                 "tumu": sonuc_say(degerlendi)},
    }


# ── 3. Yedek ─────────────────────────────────────────────────────────────────

def yedek_durumu(pzt: dt.date, bugun: dt.date, kok: Path | None = None) -> dict:
    kok = kok or YEDEK_KOK
    if not kok.exists():
        return {"erisim": False}
    gunler: dict[str, dict] = {}
    for d in kok.iterdir():
        if not (d.is_dir() and d.name.isdigit() and len(d.name) == 8):
            continue
        tamam = d / "TAMAM"
        bayt = sum(f.stat().st_size for f in d.iterdir() if f.is_file())
        gunler[d.name] = {"tamam": tamam.exists(), "bayt": bayt,
                          "saat": tamam.read_text(encoding="utf-8").strip() if tamam.exists() else None}

    hafta_g = []
    for i in range(7):
        g = pzt + dt.timedelta(days=i)
        if g > bugun:
            break
        k = g.strftime("%Y%m%d")
        y = gunler.get(k)
        hafta_g.append({"gun": g.isoformat(), "ad": GUN_ADLARI[i],
                        "var": bool(y and y["tamam"]), "bayt": y["bayt"] if y else None})

    tamamlar = sorted(k for k, v in gunler.items() if v["tamam"])
    # Yedek servisi en yeni 14 doğrulanmış günü tutar; daha eskisi silinir.
    # Bu haftanın tamamı en eski saklanan yedekten önceyse "yedek yok" değil
    # "artık saklanmıyor" denmeli.
    en_eski = dt.datetime.strptime(tamamlar[0], "%Y%m%d").date() if tamamlar else None
    son = tamamlar[-1] if tamamlar else None
    son_gun = dt.datetime.strptime(son, "%Y%m%d").date() if son else None
    return {
        "erisim": True,
        "gunler": hafta_g,
        "son": {"gun": son_gun.isoformat(), "saat": gunler[son]["saat"],
                "bayt": gunler[son]["bayt"], "yas_gun": (bugun - son_gun).days} if son else None,
        "adet": len(tamamlar),
        "en_eski": en_eski.isoformat() if en_eski else None,
        "saklanmiyor": bool(en_eski and pzt + dt.timedelta(days=6) < en_eski),
        "toplam_bayt": sum(v["bayt"] for v in gunler.values()),
    }


def geri_yukleme_durumu(bugun: dt.date, yol: Path | None = None) -> dict:
    """Son geri yükleme sınaması. "Denenmeden yedek yedek sayılmaz" (Faz 4)."""
    yol = yol or GERI_YUKLEME_KAYDI
    if not yol.parent.exists():
        return {"erisim": False}
    kayitlar = []
    if yol.exists():
        for satir in yol.read_text(encoding="utf-8").splitlines():
            try:
                k = json.loads(satir)
            except ValueError:
                continue
            if isinstance(k, dict) and isinstance(k.get("zaman"), str):
                kayitlar.append(k)
    if not kayitlar:
        return {"erisim": True, "son": None, "adet": 0}
    s = kayitlar[-1]
    gun = dt.date.fromisoformat(s["zaman"][:10])
    return {
        "erisim": True,
        "adet": len(kayitlar),
        "son": {"zaman": s["zaman"], "gun": gun.isoformat(), "yas_gun": (bugun - gun).days,
                "sonuc": s.get("sonuc"), "yedek": s.get("yedek"), "sure_sn": s.get("sure_sn"),
                "tahmin_gunlugu": s.get("tahmin_gunlugu"), "postgres": s.get("postgres"),
                "sorunlar": s.get("sorunlar") or [], "uyarilar": s.get("uyarilar") or []},
    }


# ── 4. Disk ölçümü ───────────────────────────────────────────────────────────

def disk_olc(simdi: dt.datetime | None = None) -> dict:
    simdi = simdi or dt.datetime.now()
    veri, dosyalar = _klasor_boyu(VERI_KOK)
    yedek, _ = _klasor_boyu(YEDEK_KOK) if YEDEK_KOK.exists() else (None, {})
    return {"gun": simdi.date().isoformat(), "t": simdi.isoformat(timespec="seconds"),
            "veri_bayt": veri, "yedek_bayt": yedek, "dosyalar": dosyalar}


def disk_kaydet(simdi: dt.datetime | None = None, yol: Path | None = None) -> bool:
    """Günde BİR ölçüm ekler (aynı gün ikinci çağrı bir şey yapmaz)."""
    yol = yol or OLCUM_DOSYASI
    simdi = simdi or dt.datetime.now()
    gun = simdi.date().isoformat()
    if any(o.get("gun") == gun for o in olcumler(yol)):
        return False
    yol.parent.mkdir(parents=True, exist_ok=True)
    with open(yol, "a", encoding="utf-8") as f:
        f.write(json.dumps(disk_olc(simdi), ensure_ascii=False) + "\n")
    return True


def olcumler(yol: Path | None = None) -> list[dict]:
    yol = yol or OLCUM_DOSYASI
    if not yol.exists():
        return []
    out = []
    for satir in yol.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(satir))
        except json.JSONDecodeError:
            continue
    return sorted(out, key=lambda o: o.get("gun", ""))


def disk_ozeti(pzt: dt.date, paz: dt.date, kayit: list[dict]) -> dict:
    """Haftanın son ölçümü ile bir önceki haftanın son ölçümü arasındaki fark."""
    bu = [o for o in kayit if pzt.isoformat() <= o["gun"] <= paz.isoformat()]
    once = [o for o in kayit if o["gun"] < pzt.isoformat()]
    if not bu:
        return {"olcum": None}
    son = bu[-1]
    taban = once[-1] if once else (bu[0] if len(bu) > 1 else None)
    out: dict = {"olcum": {k: son.get(k) for k in ("gun", "veri_bayt", "yedek_bayt")},
                 "en_buyuk": [{"dosya": k, "bayt": v} for k, v in son.get("dosyalar", {}).items()][:8]}
    if taban is None:
        out["buyume"] = None
        return out
    out["taban_gun"] = taban["gun"]
    out["buyume"] = {
        "veri_bayt": son["veri_bayt"] - taban["veri_bayt"],
        "yedek_bayt": (son["yedek_bayt"] - taban["yedek_bayt"])
                      if son.get("yedek_bayt") is not None and taban.get("yedek_bayt") is not None else None,
    }
    eski = taban.get("dosyalar", {})
    artan = [(v - eski.get(k, 0), k) for k, v in son.get("dosyalar", {}).items() if v - eski.get(k, 0) > 0]
    artan.sort(reverse=True)
    out["en_cok_buyuyen"] = [{"dosya": k, "artis": a} for a, k in artan[:5]]
    return out


# ── 5. Model: deneme portföyü, gölge sınav, öz denetim ───────────────────────

def portfoy_haftasi(pzt: dt.date, paz: dt.date, gecmis: list[dict]) -> dict | None:
    """Haftanın ilk ve son fotoğrafı arasında portföy ve endeks getirisi.
    Başlangıç: hafta öncesindeki son fotoğraf — yalnız yakınsa (önceki hafta
    sonu); makine günlerce kapalı kaldıysa haftanın ilk fotoğrafı. Aksi halde
    18 gün önceki bir kayıtla kıyaslayıp "bu hafta endeks %5 düştü" denirdi."""
    a, b = pzt.isoformat(), (paz + dt.timedelta(days=1)).isoformat()
    sinir = (pzt - dt.timedelta(days=PORTFOY_TABAN_AZAMI_GUN)).isoformat()
    once = [h for h in gecmis if sinir <= h.get("t", "") < a]
    icinde = [h for h in gecmis if a <= h.get("t", "") < b]
    if not icinde:
        return None
    bas = once[-1] if once else icinde[0]
    son = icinde[-1]
    if bas is son or not bas.get("equity"):
        return None
    out = {"getiri": round(son["equity"] / bas["equity"] - 1, 4), "endeks": None,
           "bas": bas["t"][:10], "son": son["t"][:10]}
    if bas.get("benchmark") and son.get("benchmark"):
        out["endeks"] = round(son["benchmark"] / bas["benchmark"] - 1, 4)
    return out


def model_ozeti(pzt: dt.date, paz: dt.date) -> dict:
    out: dict = {}
    try:
        import paper_trading
        out["portfoy"] = portfoy_haftasi(pzt, paz, paper_trading.load_state("main").get("equity_history", []))
    except Exception as e:
        out["portfoy"] = None
        out["portfoy_hata"] = str(e)
    g = _oku_json(GOLGE_RAPOR)
    out["golge"] = {"sinav_gunu": g.get("sinav_gunu"), "esik_gun": g.get("esik_gun"),
                    "durum": (g.get("karar") or {}).get("durum")} if g else None
    st = _oku_json(SELFTEST)
    if st:
        out["oz_denetim"] = {
            "zaman": st.get("computed_at"), "genel": st.get("overall"), "sayim": st.get("counts"),
            "sorunlar": [{"durum": c.get("status"), "baslik": c.get("title")}
                         for c in st.get("checks", []) if c.get("status") in ("FAIL", "WARN")],
        }
    else:
        out["oz_denetim"] = None
    return out


# ── Hepsi ────────────────────────────────────────────────────────────────────

def _tarih(iso: str) -> str:
    return dt.date.fromisoformat(iso).strftime("%d.%m.%Y")


def _mb(b: int | None) -> str:
    return "—" if b is None else f"{b / 1024**2:.1f}".replace(".", ",") + " MB"


def uyarilar(oz: dict) -> list[str]:
    """Düz cümleyle, yapılacak bir şey varsa onu da söyleyen uyarılar."""
    u = []
    eksik = [g for g in oz["islem_gunleri"] if g["durum"] == "eksik"]
    if eksik:
        adlar = ", ".join(g["ad"] for g in eksik)
        u.append(f"{adlar} için tahmin kaydı yok. Program açıkken kaçan günler kendiliğinden "
                 f"tamamlanır; bir sonraki analiz turundan sonra hâlâ eksikse bakmak gerekir.")
    golge_eksik = [g for g in oz["islem_gunleri"] if g.get("golge") == "eksik" and g["durum"] != "eksik"]
    if golge_eksik:
        u.append(f"Gölge sınav kaydı eksik: {', '.join(g['ad'] for g in golge_eksik)}.")
    gec = oz["tahminler"]["vade"]["geciken"]
    if gec:
        u.append(f"{gec} tahminin vadesi doldu ama değerlendirilmedi. Değerlendirme her akşam "
                 f"19:00'da koşar; o saatte program kapalıysa birikir. Model → Durum → Bakım "
                 f"işlemleri → \"Şimdi değerlendir\".")
    y = oz["yedek"]
    if not y.get("erisim"):
        u.append("Yedek klasörüne ulaşılamıyor; yedek durumu okunamadı.")
    elif y.get("son") is None:
        u.append("Hiç doğrulanmış yedek yok.")
    elif y["son"]["yas_gun"] > YEDEK_YAS_UYARI_GUN:
        u.append(f"Son yedek {y['son']['yas_gun']} gün önce alındı. Yedek program açıkken "
                 f"günde bir kez alınır.")
    elif (not oz["hafta"]["devam_ediyor"] and not y.get("saklanmiyor")
          and not any(g["var"] for g in y.get("gunler", []))):
        u.append("Bu hafta hiç yedek alınmadı — program o hafta hiç açılmamış olmalı.")
    # Geri yükleme sınaması şu anki durum — yalnız süren haftada uyarılır.
    gy = oz.get("geri_yukleme") or {}
    if oz["hafta"]["devam_ediyor"] and gy.get("erisim"):
        s = gy.get("son")
        if s is None:
            u.append("Yedekten geri yükleme henüz hiç sınanmadı. Yedek servisi bunu program "
                     "açıkken kendiliğinden yapar.")
        elif s.get("sonuc") != "GECTI":
            neden = (s.get("sorunlar") or ["ayrıntı kayıtta"])[0]
            u.append(f"Son geri yükleme sınaması ({_tarih(s['gun'])}) geçmedi: {neden}. "
                     f"Yedek geri yüklenemeyebilir — bakmak gerekir.")
        elif s["yas_gun"] > GERI_YUKLEME_UYARI_GUN:
            u.append(f"Yedekten geri yükleme en son {s['yas_gun']} gün önce sınandı. Yedek "
                     f"servisi bunu 30 günde bir, program açıkken kendiliğinden yapar.")
    b = (oz["disk"] or {}).get("buyume")
    if b and b.get("veri_bayt") is not None and b["veri_bayt"] > DISK_BUYUME_UYARI_BAYT:
        u.append(f"Veri klasörü bu hafta {_mb(b['veri_bayt'])} büyüdü; olağandan fazla.")
    od = oz["model"].get("oz_denetim")
    if od and (od.get("sayim") or {}).get("FAIL"):
        u.append(f"Öz denetimde {od['sayim']['FAIL']} ihlal var — Model sayfasındaki kırmızı "
                 f"satırda ne yapılacağı yazıyor.")
    return u


def ozet(gun: dt.date | None = None, simdi: dt.datetime | None = None) -> dict:
    # Tahmin zaman damgaları UTC (ml_live utcnow); yargı günü de UTC gününe
    # göre (ml_live.maturity). Testte `simdi` verilir ve ikisi aynı sayılır.
    bugun_utc = dt.datetime.utcnow().date() if simdi is None else simdi.date()
    simdi = simdi or dt.datetime.now()
    gun = gun or simdi.date()
    pzt, paz = hafta(gun)
    tahminler = _oku_csv(PREDICTION_LOG)
    golge = _oku_csv(GOLGE_LOG)

    oz = {
        "hafta": {"pazartesi": pzt.isoformat(), "pazar": paz.isoformat(),
                  "onceki": (pzt - dt.timedelta(days=7)).isoformat(),
                  "sonraki": (pzt + dt.timedelta(days=7)).isoformat()
                             if pzt + dt.timedelta(days=7) <= simdi.date() else None,
                  "devam_ediyor": paz >= simdi.date()},
        "hesaplandi": simdi.isoformat(timespec="seconds"),
        "islem_gunleri": islem_gunleri(pzt, simdi, tahminler, golge),
        "tahminler": tahmin_ozeti(pzt, paz, bugun_utc, tahminler),
        "yedek": yedek_durumu(pzt, simdi.date()),
        "geri_yukleme": geri_yukleme_durumu(simdi.date()),
        "disk": disk_ozeti(pzt, paz, olcumler()),
        "model": model_ozeti(pzt, paz),
    }
    oz["uyarilar"] = uyarilar(oz)
    oz["durum"] = "dikkat" if oz["uyarilar"] else "iyi"
    return oz
