"""Haber başlığının YÖNÜ — açık kurallar, yapay zekâ modeli yok.

NEDEN (21.12.2026): yön, film/ürün yorumlarıyla eğitilmiş bir BERT modelinden
geliyordu. Skoru görmeden elle etiketlenen 71 başlıkta 41'ini doğru, 24'ünü
TERS okudu ("hisseleri neden bugün yükseliyor?" → −0,97) ve yansız başlıkların
%89'una uçlarda puan verdi. Türkçe haber başlığında yön fiilin kendisindedir;
kural okumadığı başlığa yön UYDURMAZ, 0 (yansız) der.

KURAL: başlıktaki SON yön sözcüğü geçerlidir (Türkçede yüklem sonda:
"petroldeki düşüşe rağmen yükseldi" → olumlu). Enflasyon, borç, zarar gibi
artması kötü olan bir şeyin hareketi ters çevrilir.
"""
from __future__ import annotations

import re

PUAN = 0.6          # yönü okunan başlığın puanı; şiddet ölçülmüyor, iddia da edilmiyor


def kucuk(metin: str) -> str:
    """Türkçe küçük harf. str.lower() 'İ'yi iki karaktere böler, 'I'yı 'i' yapar."""
    return (metin or "").replace("İ", "i").replace("I", "ı").lower().replace("â", "a").replace("’", "'")


# Hareket: neyin hareket ettiğine göre anlamı döner (enflasyon yükseldi = kötü)
_YUKARI = (r"yüksel\w*", r"art(?:tı|ıyor|ış|ışı|ışla|ırdı|ırıyor|ıracak|acak|mış|arak|makta)\w*", r"ulaştı\b", r"aştı\b", r"tırman\w*",
           r"zirve(?:de|ye|sinde|sine|yi|sini)?", r"sıçra\w*", r"fırla\w*", r"uçtu", r"(?:üç|iki|dört|\d+'?[ea]) katla\w*",
           r"hızlan\w*", r"rekor(?: (?:kır|seviye|tazele|düzey)\w*)?", r"ris(?:e|es|ing)\b", r"gains?\b",
           r"jumps?\b", r"surg(?:e|es|ed|ing)\b", r"soar\w*", r"rall(?:y|ies|ied)\b", r"climb\w*", r"highs?\b")
_ASAGI = (r"düş(?:tü|üş|üyor|ürdü|ürüyor|ürecek|erken|ük|ecek|en|mesi)\w*", r"gerile\w*", r"azal\w*", r"in(?:di|iyor|işte)\b",
          r"eri(?:di|yor|me)\w*", r"çak(?:ıldı|ılıyor)\w*", r"daral\w*", r"yavaşla\w*", r"di(?:be|bi|bini|p|pte|plerde)\b", r"değer kayb\w*",
          r"fall(?:s|ing)?\b", r"fell\b", r"drops?\b", r"slid(?:e|es)?\b", r"slump\w*", r"plung\w*", r"tumbl\w*",
          r"declin\w*", r"lows?\b", r"sink\w*")
# Olay: yönü konudan bağımsız
_IYI = (r"toparlan\w*", r"iyileş\w*", r"kazandır\w*", r"değer kazan\w*", r"müjde\w*", r"yeniden başl\w*", r"fazla verdi\w*", r"güçlen(?:di|iyor|mesi|erek)\w*", r"ralli\w*", r"büyü(?:dü|yor|me|mesi|meye|tüyor|ttü|yecek)\b",
        r"(?:beklenti|tahmin)\w* (?:aştı|üzerinde|üstünde)\w*", r"sözleşme(?:si)? imzala\w*", r"\w*(?:avro|euro|dolar|lira|tl)'?\w* ?\w* (?:sözleşme|anlaşma)\w*",
        r"anlaşma(?:ya)? (?:var|imzala|sağla)\w*", r"anlaşma(?:sı)?$", r"iş ?birliği\w*", r"ihaleyi? (?:kazan|al)\w*", r"(?:temettü|kar payı) (?:dağıt|açıkla|öde)\w*",
        r"geri al(?:ım|dı)\w*", r"net kar\w*", r"kar açıkla\w*", r"kara geç\w*", r"(?:yeni|yeşil|dev|milyon|milyar|\w+l[ıiuü]k)\w* (?:\S+ ){0,3}yatırım\w*", r"yatırım\w* (?:\S+ ){0,3}tamamla\w*",
        r"(?:fabrika|tesis)\w* (?:\S+ ){0,2}(?:aç|hizmete)\w*", r"hizmete (?:aç|gir|al)\w*", r"ihracat\w* (?:\S+ )?başl\w*",
        r"\w+l[ıiuü]k (?:\S+ )?(?:kredi|finansman|sipariş)\b", r"hisse alım\w*", r"(?:büyük|güçlü|yoğun) (?:güven|ilgi|talep)\w*",
        r"pozitif\w*", r"a listesi\w*", r"a not\w*", r"yeni(?:den)? sözleşme\w*", r"\bödül\w*", r"onay(?:ladı|landı|ı)\b",
        r"açılı[şy]\w*", r"üretime başla\w*", r"alım(?:a|ına|larına)? (?:yeniden )?(?:döndü|başla)\w*",
        r"destek (?:sağla|ver)\w*", r"barış\w*", r"uzlaşı? sağla\w*", r"uzlaş(?:tı|ma sağla)\w*", r"övgü\w*", r"ateşkes\w*", r"olumlu\w*", r"umu(?:du|tlar)\w*", r"beats?\b", r"upgrad\w*", r"boost\b")
_KOTU = (r"iflas\w*", r"konkordato\w*", r"kaybettir\w*", r"kapatıldı\b", r"tasfiye\w*", r"soruşturma\w*", r"suç duyurusu\w*", r"gözaltı\w*", r"tutuklan\w*", r"kayyum\w*",
         r"(?:para|idari|\btl|milyon|milyar\w*|lira\w*) ceza(?:sı|yı|ları)?\b", r"ceza (?:kes|ver|yağ)\w*", r"zarar (?:açıkla|et|yaz|kaydet)\w*", r"net zarar\w*",
         r"zarara\b", r"çök(?:tü|üş|üyor)\w*", r"satış (?:baskı|dalga)\w*", r"sert satış\w*", r"kriz\w*", r"savaş\w*", r"saldırı\w*", r"yaptırım\w*",
         r"altında kal(?:dı|abilir|acak)\w*", r"negatif\w*", r"vurgun\w*", r"hapis\w*", r"beklenti\w* (?:altında|karşılayamadı|karşılamadı)\w*", r"kayıp\w*", r"kaybet\w*", r"kayb[ae]\w*", r"zayıf\w*", r"kötüleş\w*", r"kötümser\w*",
         r"endişe\w*", r"baskı(?:sı)? altında\w*", r"askıya al\w*", r"iptal\w*", r"durdur\w*", r"uyar(?:ı|dı|ısı|ıyor)\w*", r"tehlike\w*", r"istifa\w*", r"grev\w*",
         r"\byangın\w*", r"patlama\w*", r"deprem\w*", r"olumsuz\w*", r"alarm\w*", r"resesyon\w*", r"görüşünü kaldır\w*", r"downgrad\w*",
         r"miss(?:es|ed)?\b", r"war\b", r"attacks?\b", r"crisis\b", r"warns?\b", r"weak\w*", r"loss(?:es)?\b")
# Artması kötü, azalması iyi olanlar (hareket sözcüğünden önceki birkaç sözcükte aranır)
_TERS = (r"enflasyon\w*", r"işsizli\w*", r"\bborc\w*", r"\bborç\w*", r"\baçık\b", r"\baçığ\w*", r"maliyet\w*", r"zarar\w*", r"risk\w*", r"kayıp\w*", r"\bcds\b",
         r"\bfaiz\w*", r"gerilim\w*", r"\bvergi\w*", r"\bdolar(?:/tl|ın| kuru)?\b(?= (?:yeni|rekor|yüksel|art|tarihi|zirve))", r"\bkur\b",
         r"inflation", r"unemployment", r"deficit", r"icra\w*", r"konkordato\w*", r"iflas\w*", r"temerrüt\w*", r"takipteki\w*", r"fatura\w*")
# Yön sözcüğü içeren ama yön bildirmeyen kalıplar → önce silinir
_SIL = (r"(?:liderler|nato|g20|g7|bm|ab|iklim|zeugma|ekonomi|devlet başkanları|cop\d*)\w*'?\w* zirve\w*", r"zirvesi\b(?! (?:gör|yap))", r"yükselen piyasa\w*",
        r"düşük (?:karbon|emisyon|faizli)\w*", r"yüksek (?:hızlı|teknoloji|lisans|mahkeme|öğretim|yargı|istişare|seçim)\w*", r"savaş(?:çı|an)\w*", r"kurtuluş savaşı\w*",
        r"alarm sistemi\w*", r"risk yönetimi\w*", r"sermaye art\w*", r"(?:dron|iha|uçak|uçağı|füze)\w* düşür\w*", r"kayıp kaçak\w*", r"düşünce\w*", r"düşün\w*", r"artık\b", r"artı\b", r"kriz masası\w*")

# Bu kalıp varsa başlık bir iddiayı yalanlıyor; yön okunmaz
_YALANLAMA = re.compile(r"(?<!\w)(?:yalanla\w*|asılsız\w*|iddia(?:sı|ları)? doğru değil)")

_B = r"(?<!\w)"
_derle = lambda liste: re.compile("|".join(f"(?:{_B}{p})" for p in liste))
_R_YUKARI, _R_ASAGI, _R_IYI, _R_KOTU, _R_TERS, _R_SIL = map(_derle, (_YUKARI, _ASAGI, _IYI, _KOTU, _TERS, _SIL))


def yon(baslik: str) -> int:
    """+1 olumlu · −1 olumsuz · 0 yansız ya da okunamadı."""
    m = _R_SIL.sub(" ", kucuk(baslik))
    if _YALANLAMA.search(m):
        return 0
    bulgu = []
    for regex, isaret, hareket in ((_R_YUKARI, 1, True), (_R_ASAGI, -1, True),
                                   (_R_IYI, 1, False), (_R_KOTU, -1, False)):
        for e in regex.finditer(m):
            s = isaret
            if hareket:
                # "…riski ve gerilimiyle yükseldi": risk sebep, yükselen başka şey
                once = re.split(r"\w+[iıuü]?yl[ea]\b|\bile\b|\brağmen\b|\bnedeniyle\b|[,;:!?|](?=\s)", m[:e.start()])[-1]
                if _R_TERS.search(" ".join(once.split()[-5:])):
                    s = -s
            bulgu.append((e.start(), s))
    return max(bulgu)[1] if bulgu else 0


def puanla(baslik: str) -> tuple[float, str]:
    y = yon(baslik)
    return y * PUAN, {1: "BULLISH", -1: "BEARISH", 0: "NEUTRAL"}[y]
