"""Haber yönü ve hisse eşleştirme (21.12.2026). Örneklerin hepsi canlıda YANLIŞ okunmuş gerçek başlıklar."""
import pytest

import eslestir
import ton


@pytest.mark.parametrize("baslik,beklenen", [
    ("Verisure hisseleri neden bugün yükseliyor?", 1),              # eski puan −0,97
    ("Technoprobe geri alım programı başlattı, hisseler yükseldi", 1),   # −0,68
    ("Arçelik, 200 milyon avroluk yatırımla Manisa'da çamaşır makinesi işletmesini açtı", 1),   # −0,83
    ("İspanya’nın AB uyumlu enflasyonu kasımda yüzde 4,1’e geriledi", 1),   # −0,69: enflasyon düşüşü iyidir
    ("Enflasyon yeniden yükseldi", -1),
    ("ICE kanola vadeli işlemleri soya yağı ve petrolde düşüşe rağmen yükseldi", 1),   # son yüklem geçerli
    ("Petrol, ABD'deki fırtına riski ve Orta Doğu gerilimiyle yükseldi", 1),   # risk sebep, yükselen petrol
    ("BIST100 Sert Düştü! Piyasalar Haftayı Nasıl Kapatacak?", -1),
    ("Fon soruşturması: Türkiye Sigorta eski Genel Müdürü Taha Çakmak tutuklandı", -1),
    ("SPK'dan '130 uyarı' iddiasına yalanlama", 0),                 # yalanlama: yön uydurma
    ("Ünlü oyuncu yarışmayı kazandı", 0),                           # "kaza" sayılıyordu
    ("NATO Liderler Zirvesi Ankara'da toplanıyor", 0),              # "zirve" sayılıyordu
    ("Borsa Erzurumspor canlı maç", 0),                             # +0,94
    ("", 0),
])
def test_yon(baslik, beklenen):
    assert ton.yon(baslik) == beklenen


def test_puan_siddet_iddia_etmez():
    assert ton.puanla("Borsa günü yükselişle kapattı") == (ton.PUAN, "BULLISH")
    assert ton.puanla("Borsa günü düşüşle kapattı") == (-ton.PUAN, "BEARISH")
    assert ton.puanla("Borsa İstanbul'dan açıklama") == (0.0, "NEUTRAL")


def test_turkce_kucuk_harf():
    assert ton.kucuk("İHALE KAZANDI IĞDIR") == "ihale kazandı ığdır"


@pytest.mark.parametrize("baslik,varlik", [
    ("Almanya'da zorlu ekonomik koşulların etkisiyle ikinci el pazarı", "GLOBAL"),   # ZOREN sayılıyordu
    ("Zorlu Enerji, CDP’nin A Listesi’nde", "ZOREN"),
    ("Yollarda hız sınırı kırmızı değil mavi olunca kural değişiyor", "GLOBAL"),     # MAVI
    ("MAVI hisseleri güne yükselişle başladı", "MAVI"),
    ("Fenerbahçe-Trabzonspor maçında ilk 11'ler belli oldu", "GLOBAL"),              # FENER
    ("Fenerbahçe hisseleri tavan yaptı", "FENER"),
    ("VakıfBank, Kadınlar Kulüpler Dünya Şampiyonası'nda yarı finale çıktı", "GLOBAL"),
    ("Amedspor, Fenerbahçe'nin yıldızını kapıyor", "GLOBAL"),                       # "kap" ≠ "kapıyor"
    ("Payne şov yaptı, Anadolu Efes kazandı", "GLOBAL"),
    ("VakıfBank, Beşiktaş'ı altın sette devirdi", "GLOBAL"),
    ("AKSUNGUR Türk Hava Kuvvetleri envanterinde", "GLOBAL"),                       # THYAO
    ("THY, 11 ayda 88,7 milyon yolcuya hizmet verdi", "THYAO"),
    ("Türkiye çimento ihracatında dünya ikincisi", "GLOBAL"),                       # TCMAN
    ("BİM’E PHILIPS ŞARJLI SÜPÜRGE GELİYOR! (BİM 20-26 ARALIK)", "GLOBAL"),          # katalog
    ("60 saniyede ekonomide bugün (17 Aralık 2026)", "GLOBAL"),
    ("Pfizer'ın yatırımı 25 milyon dolarlık", "GLOBAL"),                            # USDTRY
    ("Dolar 51 lira oldu", "USDTRY"),
    ("TCMB faizleri sabit tuttu", "TCMB"),                                          # FED sayılıyordu
    ("Fed yetkilisi ilave faiz artışlarının sinyallerini verdi", "FED"),
    ("SON DAKİKA | Borsa salı gününü yükselişle tamamladı", "BIST100"),
    ("Asya borsaları günü düşüşle kapattı", "GLOBAL"),
    ("Milli sporcu altın madalya kazandı", "GLOBAL"),
])
def test_varlik(baslik, varlik):
    assert eslestir.varlik(baslik)[0] == varlik


def test_once_baslik_sonra_ozet():
    assert eslestir.varlik("Altın günü düşüşle kapattı", "Akbank analistleri değerlendirdi")[0] == "XAUUSD"
    assert eslestir.varlik("Dev şirketin kredi notu yükseldi", "Fitch, Şişecam'ın notunu artırdı")[0] == "SISE"


def test_jeopolitik_tanimi():
    assert eslestir.jeopolitik("Rusya'ya yeni yaptırım kararı")
    assert eslestir.jeopolitik("İran'da füze saldırısı")
    for degil in ("TCMB rezervlerinde artış", "Merkez Bankası faiz kararı", "ABD Senatosu bütçeyi onayladı",
                  "Enflasyon beklentisi geriledi", "Yazılım ödülleri: software award"):
        assert not eslestir.jeopolitik(degil), degil
