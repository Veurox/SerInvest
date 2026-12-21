"""Haber hangi varlıkla ilgili, jeopolitik mi, ne tür bir olay — saf kurallar.

21.12.2026 denetimi: eşleştirme düz metin aramasıydı ve hisselere ilgisiz
haber bağlıyordu ("zorlu ekonomik koşullar" → ZOREN, "mavi ışık" → MAVI,
bütün Fenerbahçe maçları → FENER, "Türk Hava Kuvvetleri" → THYAO,
"25 milyon dolarlık" → USDTRY). Şimdi:
  · Borsa KODU yalnız BÜYÜK HARFLE yazılmışsa sayılır (MAVI evet, mavi hayır).
  · Şirket ADI sözcük başından eşleşir.
  · Spor haberi şirket haberi değildir; Fenerbahçe için mali bağlam aranır.
  · Önce başlığa bakılır, bulunmazsa özetin ilk bölümüne.
"""
from __future__ import annotations

import re

from ton import kucuk


def katla(metin: str) -> str:
    """Küçük harf + ı→i: 'HOLDING' ile 'Holding' aynı sayılsın."""
    return kucuk(metin).replace("ı", "i")


BIST_KEYWORDS = {
    # ── BIST-30 (Haber-yoğun) ──────────────────────────────────────────────
    "thyao": "THYAO", "thy": "THYAO", "ajet": "THYAO", "türk hava yolları": "THYAO", "turkish airlines": "THYAO", 
    "garan": "GARAN", "garanti bankası": "GARAN", "garanti bbva": "GARAN", "garanti bank": "GARAN",
    "akbnk": "AKBNK", "akbank": "AKBNK",
    "eregl": "EREGL", "erdemir": "EREGL", "ereğli demir": "EREGL",
    "sise":  "SISE",  "şişecam": "SISE", "sisecam": "SISE",
    "kchol": "KCHOL", "koç holding": "KCHOL", "koc holding": "KCHOL",
    "arclk": "ARCLK", "arçelik": "ARCLK", "arcelik": "ARCLK",
    "bimas": "BIMAS", "bim": "BIMAS", "bim mağaza": "BIMAS", "bim birleşik": "BIMAS",
    "asels": "ASELS", "aselsan": "ASELS",
    "froto": "FROTO", "ford otosan": "FROTO",
    "tuprs": "TUPRS", "tüpraş": "TUPRS", "tupras": "TUPRS",
    "sasa":  "SASA",  "sasa polyester": "SASA",
    "sahol": "SAHOL", "sabancı holding": "SAHOL", "sabancı sahol": "SAHOL",
    "ttkom": "TTKOM", "türk telekom": "TTKOM", "turk telekom": "TTKOM",
    "tcell": "TCELL", "turkcell": "TCELL",
    "pgsus": "PGSUS", "pegasus hava": "PGSUS", "pegasus airlines": "PGSUS",
    "mgros": "MGROS", "migros": "MGROS",
    "ekgyo": "EKGYO", "emlak gyo": "EKGYO", "emlak konut": "EKGYO",
    "halkb": "HALKB", "halkbank": "HALKB", "halk bankası": "HALKB",
    "vakbn": "VAKBN", "vakıfbank": "VAKBN", "vakifbank": "VAKBN", "vakıf bank": "VAKBN",
    "ykbnk": "YKBNK", "yapı kredi": "YKBNK", "yapi kredi": "YKBNK", "ykb ": "YKBNK",
    "petkm": "PETKM", "petkim": "PETKM",
    "krdmd": "KRDMD", "kardemir": "KRDMD",
    "dohol": "DOHOL", "doğan holding": "DOHOL", "dogan holding": "DOHOL",
    "ccola": "CCOLA", "coca-cola içecek": "CCOLA", "coca cola içecek": "CCOLA",
    "isctr": "ISCTR", "iş bankası": "ISCTR", "isbank": "ISCTR", "is bankasi": "ISCTR",
    "toaso": "TOASO", "tofaş": "TOASO", "tofas": "TOASO",
    "vestl": "VESTL", "vestel": "VESTL",

    # ── BIST-50 (Genişletilmiş) ────────────────────────────────────────────
    "tavhl": "TAVHL", "tav havalimanları": "TAVHL", "tav havalimanlari": "TAVHL", "tav airport": "TAVHL",
    "aefes": "AEFES", "anadolu efes": "AEFES",
    "enkai": "ENKAI", "enka inşaat": "ENKAI", "enka insaat": "ENKAI",
    "tralt": "TRALT",
    "trmet": "TRMET",
    "mpark": "MPARK", "mlp sağlık": "MPARK", "mlp saglik": "MPARK",
    "gubrf": "GUBRF", "gübre fabrika": "GUBRF", "gubre fabrika": "GUBRF",
    "akcns": "AKCNS", "akçansa": "AKCNS", "akcansa": "AKCNS",
    "cimsa": "CIMSA", "çimsa": "CIMSA",
    "doas":  "DOAS",  "doğuş otomotiv": "DOAS", "dogus otomotiv": "DOAS",
    "aksen": "AKSEN", "aksa enerji": "AKSEN",
    "sokm":  "SOKM",  "şok market": "SOKM", "sok market": "SOKM", "şok marketler": "SOKM",
    "brisa": "BRISA", "brisa lastik": "BRISA", "bridgestone sabancı": "BRISA",

    # ── BIST-100 Ek (kalan haber-yoğun büyük şirketler) ────────────────────
    "agesa": "AGESA", "agesa hayat": "AGESA", "agesa emeklilik": "AGESA",
    "alark": "ALARK", "alarko holding": "ALARK", "alarko": "ALARK",
    "anhyt": "ANHYT", "anadolu hayat": "ANHYT", "anadolu sigorta": "ANSGR",
    "askgs": "ASUZU", "anadolu isuzu": "ASUZU", "ısuzu": "ASUZU",
    "bagfs": "BAGFS", "bagfaş": "BAGFS", "bagfas": "BAGFS",
    "bera":  "BERA",  "bera holding": "BERA",
    "bobet": "BOBET", "boğaziçi beton": "BOBET",
    "bucim": "BUCIM", "bursa çimento": "BUCIM",
    "cante": "CANTE", "çan2 termik": "CANTE",
    "ctkns": "CTKNS", "çatkın gıda": "CTKNS",
    "deva":  "DEVA",  "deva holding": "DEVA", "deva ilaç": "DEVA",
    "ecilc": "ECILC", "eczacıbaşı ilaç": "ECILC", "eczacıbaşı yatırım": "ECZYT",
    "eczyt": "ECZYT",
    "egeen": "EGEEN", "ege endüstri": "EGEEN",
    "ekos":  "EKOS",  "ekos enerji": "EKOS",
    "fenerbahçe": "FENER", "fenerbahce": "FENER", "fb spor": "FENER",
    "gesan": "GESAN", "girişim elektrik": "GESAN",
    "goodyear": "GOODY", "goodyear lastik": "GOODY",
    "hekts": "HEKTS", "hektaş": "HEKTS", "hektas": "HEKTS",
    "ipekg": "IPEKE", "ipek doğal enerji": "IPEKE",
    "izmdc": "IZMDC", "izmir demir çelik": "IZMDC",
    "kartn": "KARTN", "kartonsan": "KARTN",
    "kayse": "KAYSE", "kayseri şeker": "KAYSE",
    "kfein": "KFEIN", "kafein yazılım": "KFEIN",
    "kontr": "KONTR", "kontrolmatik": "KONTR",
    "kordsa": "KORDS","kordsa teknik": "KORDS",
    "koton": "KOTON", "koton mağazacılık": "KOTON",
    "kozaa": "KOZAA", "koza anadolu": "KOZAA",
    "kozal": "KOZAL", "koza altın": "KOZAL", "koza altin": "KOZAL",
    "logo":  "LOGO",  "logo yazılım": "LOGO", "logo yazilim": "LOGO",
    "mavi":  "MAVI",  "mavi giyim": "MAVI",
    "naturelnet enerji": "NATEN",
    "netas": "NETAS", "netaş": "NETAS",
    "odas":  "ODAS",  "odaş elektrik": "ODAS", "odas elektrik": "ODAS",
    "otkar": "OTKAR", "otokar": "OTKAR",
    "oyakc": "OYAKC", "oyak çimento": "OYAKC",
    "papil": "PAPIL", "papilon savunma": "PAPIL",
    "penta": "PENTA", "penta teknoloji": "PENTA",
    "qua":   "QUAGR", "qua granite": "QUAGR",
    "selec": "SELEC", "selçuk ecza": "SELEC", "selcuk ecza": "SELEC",
    "skbnk": "SKBNK", "şekerbank": "SKBNK", "sekerbank": "SKBNK",
    "smrtg": "SMRTG", "smart güneş": "SMRTG", "smart gunes": "SMRTG",
    "tkfen": "TKFEN", "tekfen holding": "TKFEN", "tekfen inşaat": "TKFEN",
    "tmsn":  "TMSN",  "tümosan motor": "TMSN", "tumosan motor": "TMSN",
    "trgyo": "TRGYO", "torunlar gyo": "TRGYO",
    "tskb": "TSKB", "türkiye sınai kalkınma": "TSKB",
    "ttrak": "TTRAK", "türk traktör": "TTRAK", "turk traktor": "TTRAK",
    "ulker": "ULKER", "ülker bisküvi": "ULKER", "ulker biskuvi": "ULKER",
    "vesbe": "VESBE", "vestel beyaz": "VESBE",
    "yatas": "YATAS", "yataş yatak": "YATAS", "yatas yatak": "YATAS",
    "zorlu enerji": "ZOREN",
    "alkim": "ALKIM", "alkim kimya": "ALKIM",
    "ayen":  "AYEN",  "ayen enerji": "AYEN",
    "kervn": "KERVN", "kervan gıda": "KERVN", "kervan gida": "KERVN",
    "tatgd": "TATGD", "tat gıda": "TATGD", "tat gida": "TATGD",

    # ── Ek Sık Görülen Şirketler ────────────────────────────────────────────
    "enjsa":  "ENJSA", "enerjisa": "ENJSA", "enerjisa enerji": "ENJSA",
    "hlgyo":  "HLGYO", "halk gyo": "HLGYO", "halk gayrimenkul": "HLGYO",
    "ykgyo":  "YKGYO", "yapı kredi gyo": "YKGYO", "yapi kredi gyo": "YKGYO",
    "tursg":  "TURSG", "türkiye sigorta": "TURSG", "turkiye sigorta": "TURSG",
    "aghol":  "AGHOL", "anadolu grubu": "AGHOL", "anadolu group": "AGHOL",
    "ttgyo":  "TTGYO", "türkerler gyo": "TTGYO",
    "indes":  "INDES", "index grup": "INDES", "index group": "INDES",
    "prkme":  "PRKME", "park elektrik": "PRKME",
    "bfren":  "BFREN", "bosch fren": "BFREN",
    "cment":  "CMENT", "çimentaş": "CMENT", "cimentas": "CMENT",
    "izocm":  "IZOCM", "izocam": "IZOCM",
    "lmkdc":  "LMKDC", "limak çimento": "LMKDC",
    "karsn":  "KARSN", "karsan otomotiv": "KARSN", "karsan": "KARSN",
    "nthol":  "NTHOL", "net holding": "NTHOL",
    "tcman":  "TCMAN",
    "adese":  "ADESE", "adese alışveriş": "ADESE",
    "albrk":  "ALBRK", "albaraka türk": "ALBRK", "albaraka": "ALBRK",
    "kuyas":  "KUYAS", "kuyaş": "KUYAS",
    "mhrtn":  "MHRTN", "mehur inşaat": "MHRTN",
    "issen":  "ISSEN",
    "avhol":  "AVHOL", "avrasya holding": "AVHOL",
    "banvt":  "BANVT", "bandırma vitamin": "BANVT",
    "rygyo":  "RYGYO", "ray sigorta": "RAYSG",
    "bmsch":  "BMSCH", "bmsc holding": "BMSCH",
    "euhol":  "EUHOL", "euro holding": "EUHOL",
}

COMMODITY_KEYWORDS = {
    "gold": "XAUUSD", "altın": "XAUUSD", "xau": "XAUUSD",
    "silver": "XAGUSD", "gümüş": "XAGUSD", "xag": "XAGUSD",
    "oil": "BRENTOIL", "petrol": "BRENTOIL", "brent": "BRENTOIL", "crude": "BRENTOIL",
    "natural gas": "NATGAS", "doğalgaz": "NATGAS", "doğal gaz": "NATGAS", "lng": "NATGAS",
    "copper": "COPPER", "bakır": "COPPER",
}

# Sıra önemli: ilk eşleşen kazanır.
MACRO_KEYWORDS = {
    "bist": "BIST100", "borsa istanbul": "BIST100", "bist100": "BIST100", "bist 100": "BIST100",
    "dow jones": "DJI", "s&p 500": "SP500", "s&p500": "SP500", "nasdaq": "NASDAQ",
    "fed": "FED", "federal reserve": "FED", "fomc": "FED",
    "tcmb": "TCMB", "merkez bankası": "TCMB",
    "enflasyon": "INFLATION", "inflation": "INFLATION", "tüfe": "INFLATION",
    "usdtry": "USDTRY", "usd/try": "USDTRY",
    "eurtry": "EURTRY", "euro/tl": "EURTRY",
    "bitcoin": "BTC", "btc": "BTC", "kripto": "BTC",
    "faiz": "TCMB",              # yabancı merkez bankaları aşağıda ayıklanır
    "bütçe": "MACRO_TR", "budget": "MACRO_TR",
    "gdp": "MACRO_GLOBAL", "büyüme": "MACRO_TR", "growth": "MACRO_GLOBAL",
    "jeopolitik": "GEOPOLITICAL", "geopolitic": "GEOPOLITICAL", "savaş": "GEOPOLITICAL",
    "war": "GEOPOLITICAL", "sanctions": "GEOPOLITICAL", "yaptırım": "GEOPOLITICAL",
}

GENEL = ("GLOBAL", "GENERAL")   # hiçbir varlıkla eşleşmeyen haber (ad tarihsel; "küresel piyasa" DEĞİL)


def _re(*parca: str) -> re.Pattern:
    return re.compile("|".join(rf"(?<!\w)(?:{katla(p)})" for p in parca))


_SPOR = _re(r"maç(?:ı|ın|ta|a|lar)?\w*", r"gol(?:ü|ler|cü)?\b", r"futbol\w*", r"basketbol\w*", r"voleybol\w*", r"hakem\w*",
            r"teknik direktör\w*", r"başantrenör\w*", r"antrenör\w*", r"derbi\w*", r"şampiyon\w*", r"kupa\w*", r"süper lig\w*",
            r"euroleague", r"stad\w*", r"yarı final\w*", r"ilk 11\w*", r"galibiyet\w*", r"yenil(?:gi|di)\w*", r"mağlup\w*",
            r"taraftar\w*", r"set verme\w*", r"altın set\w*", r"sette", r"pasör\w*", r"(?!sponsor)\w+spor(?!\w)", r"deplasman\w*", r"milli takım\w*", r"canlı izle\w*")
_MALI = _re(r"hisse\w*", r"borsa\w*", r"kap(?:'\w+)?(?!\w)", r"sermaye\w*", r"bedelli\w*", r"bilanço\w*", r"temettü\w*", r"net kar\w*",
            r"halka arz\w*", r"tahvil\w*", r"hedef fiyat\w*", r"sponsor\w*")
# Market kataloğu / günlük bülten: şirketin adı geçer ama şirket haberi değildir
_REKLAM = _re(r"aktüel\w*", r"katalo\w*", r"hangi ürün\w*", r"1 alana 1", r"indirimleri\w*", r"60 saniyede ekonomi\w*", r"raflarda",
              r"satışta!", r"yarın satışta", r"(?:bim|şok|migros|a101)'?[ea]? .*geliyor")
_ALTIN_DEGIL = _re(r"altın(?: madalya| set| kemer| koza film| portakal| palmiye| gol| küre| kural| çağ| ayakkabı| kız| değerinde)\w*")
_BORSA = _re(r"borsa(?:da|nın|ya|yı)?(?!\w)", r"hisse senetleri(?:nde)?(?!\w)")
_YABANCI = _re(r"asya", r"avrupa\w*", r"abd\w*", r"new york\w*", r"wall street\w*", r"japon\w*", r"çin\w*", r"tokyo\w*", r"hong kong\w*",
               r"londra\w*", r"alman\w*", r"ingiltere\w*", r"rus\w*", r"hindistan\w*", r"isviçre\w*", r"ispanya\w*", r"kanada\w*",
               r"küresel\w*", r"dünya\w*", r"kripto\w*", r"ecb", r"boj", r"nvidia\w*", r"nasdaq\w*")
_DOLAR = _re(r"dolar/tl", r"dolar kuru\w*", r"dolar (?:kaç|ne kadar|yeni|rekor|güne|bugün|haftaya|yükseldi|düştü|geriledi|kaç tl)",
             r"dolar(?:,| ve) euro\w*", r"euro(?:,| ve) dolar\w*", r"dolar(?:'da|da) \w+", r"dolar \d+[.,]?\d* (?:lira|tl)\w*")
_JEOPOLITIK = _re(r"savaş(?!çı|an)\w*", r"çatışma\w*", r"yaptırım\w*", r"jeopolitik\w*", r"nato(?!\w)", r"nato'\w+", r"bm güvenlik\w*", r"füze\w*",
                  r"ateşkes\w*", r"işgal\w*", r"(?:hava|füze|iha|dron|drone|tanker) saldırı\w*", r"askeri operasyon\w*",
                  r"war(?!\w)", r"sanctions?(?!\w)", r"geopolitic\w*", r"missiles?(?!\w)", r"ceasefire", r"invasion")


def _kod_mu(anahtar: str, kod: str) -> bool:
    return katla(anahtar) == katla(kod)


# (derlenmiş desen, kod): borsa kodları özgün yazımda, adlar katlanmış metinde aranır
_KODLAR = [(re.compile(rf"(?<!\w){k}(?!\w)"), k) for k in sorted({t for a, t in BIST_KEYWORDS.items() if _kod_mu(a, t)})]


def _ad_deseni(ad: str) -> re.Pattern:
    ad = katla(ad.strip())
    son = "" if " " in ad or len(ad) > 6 else r"(?!\w)"     # kısa ad tam sözcük olmalı
    return re.compile(rf"(?<!\w){re.escape(ad)}{son}")


_ADLAR = [(_ad_deseni(a), t) for a, t in BIST_KEYWORDS.items() if not _kod_mu(a, t)]
# Kodu adıyla aynı olan markalar (Tüpraş değil; Vestel gibi değil) ad olarak da geçerli
_ADLAR += [(_ad_deseni(a), t) for a, t in BIST_KEYWORDS.items() if _kod_mu(a, t) and a in ("koton",)]
_EMTIA = [(_ad_deseni(a), t) for a, t in COMMODITY_KEYWORDS.items()]
_MAKRO = [(_ad_deseni(a), t) for a, t in MACRO_KEYWORDS.items()]


_KULUP = {"FENER", "AEFES"}       # adı aynı zamanda spor kulübü: mali bağlam şart


def _bist(ozgun: str, k: str, baglam: str) -> str | None:
    bagirma = ozgun.upper() == ozgun                       # tümü büyük harf başlıkta kod ayırt edilemez
    kod = None if bagirma else next((t for rx, t in _KODLAR if rx.search(ozgun)), None)
    if _REKLAM.search(baglam):
        return None
    kod = kod or next((t for rx, t in _ADLAR if rx.search(k)), None)
    if kod and not _MALI.search(baglam) and (kod in _KULUP or _SPOR.search(baglam)):
        return None
    return kod


def varlik(baslik: str, ozet: str = "") -> tuple[str, str]:
    """(varlık, tür). Önce başlık; başlıkta yoksa özetin ilk 300 harfi."""
    ozet = re.sub(r"<[^>]+>", " ", ozet or "")[:300]
    baglam = katla(f"{baslik} {ozet}")
    for ozgun in (baslik or "", ozet):
        if not ozgun.strip():
            continue
        k = katla(ozgun)
        if kod := _bist(ozgun, k, baglam):
            return kod, "BIST"
        if _BORSA.search(k) and not _YABANCI.search(k) and not _SPOR.search(k):
            return "BIST100", "MACRO"
        for rx, t in _EMTIA:
            if rx.search(k) and not (t == "XAUUSD" and _ALTIN_DEGIL.search(k)):
                return t, "COMMODITY"
        for rx, t in _MAKRO:
            if rx.search(k) and not (t == "TCMB" and _YABANCI.search(k)):
                return t, "MACRO"
        if _DOLAR.search(k):
            return "USDTRY", "MACRO"
    return GENEL


def jeopolitik(metin: str) -> bool:
    """Savaş/yaptırım/çatışma. Faiz, enflasyon, seçim, 'merkez' jeopolitik DEĞİLDİR."""
    return _JEOPOLITIK.search(katla(metin)) is not None
