// =============================================================================
// Portföyüm — kullanıcının GERÇEK varlıkları (14.12.2026)
// -----------------------------------------------------------------------------
// Soru: "Param bugün ne yaptı?" Hisse (adet), 24 ayar gram altın ve gram
// gümüş (gram), TEFAS fonları (pay). Her satır miktar + ortalama maliyet; değerleme oracle'da
// (ai-oracle-service/portfoyum.py), bu sayfa yalnız gösterir ve girdi alır.
//
// Eski Portföyüm sayfasının (alış/satış defteri, temettü, "TUT/SAT/EKLE"
// tavsiyesi) yerine geldi. Model burada bir şey önermez: hisse sıralayamadığı
// ölçüldü (docs/MODEL_KANIT.md). Modelin sanal portföyü ayrı sayfada.
//
// Fiyat tarihleri: fon fiyatı TEFAS'ın yayımladığı son gün — HER ZAMAN tarihiyle
// yazılır (kullanıcı kararı 14.12.2026). Hisse/maden tarihi yalnız bugün
// değilse yazılır (hafta sonu, tatil, eksik veri).
// =============================================================================
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { ADMIN, adminFetch } from '../lib/api'
import { fmt, oranYuzde } from '../lib/format'
import { COMPANY_NAMES } from '../lib/companies'

type Tur = 'HISSE' | 'ALTIN' | 'GUMUS' | 'FON'

interface Satir {
  id: string; tur: Tur; kod: string; ad: string | null; not: string
  miktar: number; birim_maliyet: number; maliyet: number
  fiyat: number | null; fiyat_tarihi: string | null
  onceki_fiyat: number | null; onceki_tarihi: string | null
  deger: number | null; kz: number | null; kz_oran: number | null
  gunluk: number | null; gunluk_oran: number | null
}
interface Toplam {
  deger: number; maliyet: number; kz: number | null; kz_oran: number | null
  gunluk: number | null; gunluk_oran: number | null; eksik: string[]
}
interface Durum {
  varliklar: Satir[]
  toplam: Toplam
  dagilim: { tur: Tur; ad: string; deger: number; oran: number | null }[]
  fon_tarihleri: string[]
  hesaplandi: string
  seans_suruyor: boolean
  son_kayit: { gun: string; kayit: string; sonradan: boolean; metin: string } | null
}

const TURLER: { tur: Tur; ad: string; grup: string; birim: string; miktarAd: string }[] = [
  { tur: 'HISSE', ad: 'Hisse',      grup: 'Hisseler', birim: 'adet', miktarAd: 'Adet' },
  { tur: 'ALTIN', ad: 'Gram altın', grup: 'Altın',    birim: 'gram', miktarAd: 'Gram' },
  { tur: 'GUMUS', ad: 'Gram gümüş', grup: 'Gümüş',    birim: 'gram', miktarAd: 'Gram' },
  { tur: 'FON',   ad: 'Fon',        grup: 'Fonlar',   birim: 'pay',  miktarAd: 'Pay adedi' },
]
const turBilgi = (t: Tur) => TURLER.find(x => x.tur === t)!
/** Değerli madenler: kodu yok (tek satır), değeri ons × dolar kurundan. */
const MADEN: Partial<Record<Tur, { alt: string; aciklama: string }>> = {
  ALTIN: { alt: '24 ayar', aciklama: '24 ayar gram altın.' },
  GUMUS: { alt: 'saf (999)', aciklama: 'Gram gümüş.' },
}
const madenMi = (t: Tur) => t in MADEN

const AYLAR = ['Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara']
const kisaTarih = (iso: string | null) => {
  if (!iso) return ''
  const [, a, g] = iso.slice(0, 10).split('-').map(Number)
  return `${g} ${AYLAR[a - 1]}`
}
const bugunIso = () => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const tl = (x: number | null | undefined, basamak = 0, isaret = false) =>
  x == null ? '—' : `${isaret && x > 0 ? '+' : ''}${fmt(x, basamak)} ₺`
const ton = (x: number | null | undefined) => (x == null || x === 0 ? '' : x > 0 ? 'u-up' : 'u-down')

/** Fiyatın basamağı. Hisse kuruşla (355,75); fon payı TEFAS'taki gibi
 *  daha ince (54,6738 · 0,924990) — küçük fonlarda iki basamak değişimi yutar. */
const fiyatBasamak = (f: number, tur: Tur = 'HISSE') =>
  tur === 'FON' ? (f < 10 ? 6 : 4) : f < 10 ? 4 : 2
/** Miktar: gram ve fon payı küsuratlı olabilir; gereksiz sıfır yazma. */
const miktarYaz = (m: number) => m.toLocaleString('tr-TR', { maximumFractionDigits: 4 })

/**
 * Kullanıcının yazdığı sayıyı okur. Türkçe yazım esas: "1.234,56".
 * Yalnız nokta varsa: tek nokta + tam 3 basamak → binlik ("12.500" = 12500),
 * aksi hâlde ondalık ("85.4"). Belirsizliği kullanıcı alttaki önizlemede görür.
 */
function sayiOku(s: string): number | null {
  const t = s.replace(/\s|₺/g, '')
  if (!t) return null
  let n: string
  if (t.includes(',')) n = t.replace(/\./g, '').replace(',', '.')
  else if ((t.match(/\./g) || []).length > 1 || /^\d{1,3}\.\d{3}$/.test(t)) n = t.replace(/\./g, '')
  else n = t
  if (!/^-?\d+(\.\d+)?$/.test(n)) return null
  const x = Number(n)
  return Number.isFinite(x) ? x : null
}

// ── Sayfa ────────────────────────────────────────────────────────────────────

export default function PortfoyumPage() {
  const [d, setD] = useState<Durum | null>(null)
  const [hata, setHata] = useState<string | null>(null)
  const [yukleniyor, setYukleniyor] = useState(true)
  const [form, setForm] = useState<Partial<Satir> | null>(null)     // açık pencere
  const [silinecek, setSilinecek] = useState<Satir | null>(null)

  const yukle = useCallback(async () => {
    setYukleniyor(true)
    try {
      const r = await adminFetch(`${ADMIN}/portfoyum`)
      const j = await r.json()
      if (!r.ok) throw new Error(j?.error || `HTTP ${r.status}`)
      setD(j); setHata(null)
    } catch (e) {
      setHata(e instanceof Error ? e.message : String(e))
    } finally {
      setYukleniyor(false)
    }
  }, [])

  useEffect(() => {
    yukle()
    const t = setInterval(yukle, 5 * 60_000)          // arka uç fiyatı 5 dk önbellekte tutuyor
    return () => clearInterval(t)
  }, [yukle])

  const bos = d != null && d.varliklar.length === 0

  return (
    <div className="ui2 pfy">
      <Cevap d={d} hata={hata} yukleniyor={yukleniyor} onEkle={() => setForm({})} />

      {d && !bos && (
        <>
          <Kartlar d={d} />
          <section className="u-band">
            <div className="u-band__head">
              <h2 className="u-band__q">Neyim var?</h2>
              <button className="b-btn" onClick={yukle} disabled={yukleniyor}>
                {yukleniyor ? 'Yenileniyor…' : 'Fiyatları yenile'}
              </button>
            </div>
            <Tablo d={d} onDuzenle={s => setForm(s)} onSil={s => setSilinecek(s)} />
            <p className="u-sub pfy-dipnot">
              Hisse fiyatları borsadan yaklaşık 15 dakika gecikmeli gelir; seans kapanınca günün
              kapanış fiyatıdır. Altın ve gümüş piyasa fiyatıdır (ons × dolar kuru): bankanın alış
              fiyatı daha düşüktür, gümüşte fark altındakinden büyüktür. Fon fiyatını TEFAS günde bir kez yayımlar; tarihi yanında yazılı.
            </p>
          </section>
          {d.son_kayit && (
            <section className="u-band">
              <div className="u-band__head">
                <h2 className="u-band__q">Son akşam kaydı</h2>
                <span className="u-sub">
                  {kisaTarih(d.son_kayit.gun)} · {d.son_kayit.kayit.slice(11, 16)}
                  {d.son_kayit.sonradan && ' (sonradan alındı)'}
                </span>
              </div>
              <p className="pfy-kayit">{d.son_kayit.metin}</p>
              <p className="u-sub uzman-only">
                Her işlem günü 18:40'ta (arife 13:40) portföyün o günkü değeri kaydedilir; makine o saatte
                kapalıysa ilk açılışta son kapanış günü için alınır ve bugünkü miktarlar kullanılır.
                Dosya: oracle-data/portfoyum_gunluk.jsonl (günlük yedekte).
              </p>
            </section>
          )}
        </>
      )}

      {form && (
        <VarlikFormu
          ilk={form}
          onKapat={() => setForm(null)}
          onKaydedildi={() => { setForm(null); yukle() }}
        />
      )}
      {silinecek && (
        <SilOnay
          s={silinecek}
          onKapat={() => setSilinecek(null)}
          onSilindi={() => { setSilinecek(null); yukle() }}
        />
      )}
    </div>
  )
}

// ── Üst cevap ────────────────────────────────────────────────────────────────

function Cevap({ d, hata, yukleniyor, onEkle }: {
  d: Durum | null; hata: string | null; yukleniyor: boolean; onEkle: () => void
}) {
  let baslik: string, aciklama: string, tonu = ''
  if (hata && !d) {
    baslik = 'Portföy şu an okunamadı'
    aciklama = `Sunucuya ulaşılamadı (${hata}). Birazdan yeniden denenecek.`
    tonu = 'warn'
  } else if (!d) {
    baslik = 'Portföyün hesaplanıyor…'
    aciklama = 'Hisse, maden ve fon fiyatları alınıyor; birkaç saniye sürebilir.'
  } else if (d.varliklar.length === 0) {
    baslik = 'Portföyün henüz boş'
    aciklama = 'Elindeki hisseleri, gram altını, gümüşü ve fonları ekle: miktarını ve ortalama maliyetini yaz. '
      + 'Aurion her gün güncel değerini, günlük değişimini ve kâr/zararını gösterir.'
  } else {
    const t = d.toplam
    if (t.gunluk == null || t.gunluk_oran == null) {
      baslik = `Portföyün değeri ${tl(t.deger)}`
    } else if (Math.abs(t.gunluk_oran) < 0.00005) {
      baslik = `Portföyün bugün değişmedi: ${tl(t.deger)}`
    } else {
      baslik = `Portföyün bugün ${oranYuzde(Math.abs(t.gunluk_oran), 2)} ${t.gunluk > 0 ? 'arttı' : 'azaldı'} `
        + `(${tl(t.gunluk, 0, true)})`
      tonu = t.gunluk > 0 ? 'up' : 'down'
    }
    aciklama = `Toplam değer ${tl(t.deger)}. Başından beri ${t.kz == null ? '—' : tl(t.kz, 0, true)}`
      + `${t.kz_oran == null ? '' : ` (${oranYuzde(t.kz_oran, 1, true)})`}.`
    if (!d.seans_suruyor) aciklama += ' Borsa kapalı: hisseler son kapanış fiyatıyla.'
    if (t.eksik.length) aciklama += ` Fiyatı alınamayan: ${t.eksik.join(', ')} (toplama katılmadı).`
  }
  return (
    <section className={`b-cevap${tonu ? ` b-cevap--${tonu}` : ''}`}>
      <h1 className="b-cevap__baslik">{baslik}</h1>
      <p className="b-cevap__aciklama">{aciklama}</p>
      <div className="b-cevap__eylem">
        <button className="b-btn b-btn--ana" onClick={onEkle}>+ Varlık ekle</button>
        {yukleniyor && d && <span className="u-sub">Fiyatlar yenileniyor…</span>}
      </div>
    </section>
  )
}

// ── Kartlar ──────────────────────────────────────────────────────────────────

function Kartlar({ d }: { d: Durum }) {
  const t = d.toplam
  const fonT = d.fon_tarihleri
  return (
    <section className="b-kartlar">
      <div className="b-kart">
        <span className="b-kart__etiket">Toplam değer</span>
        <span className="b-kart__deger u-num">{tl(t.deger)}</span>
        <span className="u-sub">Yatırdığın: <b className="u-num">{tl(t.maliyet)}</b></span>
      </div>
      <div className="b-kart">
        <span className="b-kart__etiket">Bugün</span>
        <span className={`b-kart__deger u-num ${ton(t.gunluk)}`}>{tl(t.gunluk, 0, true)}</span>
        <span className="u-sub">
          {t.gunluk_oran == null ? 'Önceki fiyat yok' : <>
            <b className={`u-num ${ton(t.gunluk)}`}>{oranYuzde(t.gunluk_oran, 2, true)}</b> bir önceki kapanışa göre
          </>}
          {fonT.length > 0 && <> · fonlar {fonT.map(kisaTarih).join(' / ')} fiyatıyla</>}
        </span>
      </div>
      <div className="b-kart">
        <span className="b-kart__etiket">Toplam kâr/zarar</span>
        <span className={`b-kart__deger u-num ${ton(t.kz)}`}>{tl(t.kz, 0, true)}</span>
        <span className="u-sub">
          <b className={`u-num ${ton(t.kz)}`}>{oranYuzde(t.kz_oran, 1, true)}</b> ortalama maliyetine göre
        </span>
      </div>
      <div className="b-kart">
        <span className="b-kart__etiket">Dağılım</span>
        <div className="pfy-serit" aria-hidden>
          {d.dagilim.map(x => (
            <span key={x.tur} className={`pfy-serit__${x.tur.toLowerCase()}`}
              style={{ flexGrow: Math.max(x.oran ?? 0, 0.0001) }} />
          ))}
        </div>
        <div className="pfy-dagilim">
          {d.dagilim.map(x => (
            <span key={x.tur}>
              <i className={`pfy-nokta pfy-serit__${x.tur.toLowerCase()}`} />
              {x.ad} <b className="u-num">{oranYuzde(x.oran, 0)}</b>
            </span>
          ))}
        </div>
      </div>
    </section>
  )
}

// ── Tablo ────────────────────────────────────────────────────────────────────

function Tablo({ d, onDuzenle, onSil }: {
  d: Durum; onDuzenle: (s: Satir) => void; onSil: (s: Satir) => void
}) {
  const bugun = bugunIso()
  return (
    <div className="dt-wrap pfy-tablo">
      <table className="dt">
        <thead>
          <tr>
            <th>Varlık</th>
            <th className="sag">Miktar</th>
            <th className="sag">Ort. maliyet</th>
            <th className="sag">Fiyat</th>
            <th className="sag">Değer</th>
            <th className="sag">Bugün</th>
            <th className="sag">Kâr/zarar</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {TURLER.map(({ tur, grup, birim }) => {
            const satirlar = d.varliklar.filter(s => s.tur === tur)
            if (!satirlar.length) return null
            const g = d.dagilim.find(x => x.tur === tur)
            return [
              <tr key={`${tur}-baslik`} className="pfy-grup">
                <td colSpan={4}>{grup}</td>
                <td className="sag u-num">{tl(g?.deger)}</td>
                <td colSpan={3} />
              </tr>,
              ...satirlar.map(s => {
                const tarihYaz = s.fiyat_tarihi && (tur === 'FON' || s.fiyat_tarihi !== bugun)
                const ad = MADEN[tur]?.alt ?? (tur === 'HISSE' ? COMPANY_NAMES[s.kod] ?? '' : s.ad ?? '')
                return (
                  <tr key={s.id}>
                    <td>
                      <div className="pfy-ad">
                        <b>{madenMi(tur) ? turBilgi(tur).ad : s.kod}</b>
                        <span title={ad || undefined}>{ad}</span>
                      </div>
                    </td>
                    <td className="sag u-num">{miktarYaz(s.miktar)} <span className="pfy-birim">{birim}</span></td>
                    <td className="sag u-num">{fmt(s.birim_maliyet, fiyatBasamak(s.birim_maliyet, tur))}</td>
                    <td className="sag u-num">
                      {s.fiyat == null ? <span className="u-warn">alınamadı</span> : fmt(s.fiyat, fiyatBasamak(s.fiyat, tur))}
                      {tarihYaz && <div className="pfy-tarih">{kisaTarih(s.fiyat_tarihi)} fiyatı</div>}
                    </td>
                    <td className="sag u-num"><b>{tl(s.deger)}</b></td>
                    <td className={`sag u-num ${ton(s.gunluk)}`}>
                      {tl(s.gunluk, 0, true)}
                      {s.gunluk_oran != null && <div className="pfy-oran">{oranYuzde(s.gunluk_oran, 2, true)}</div>}
                    </td>
                    <td className={`sag u-num ${ton(s.kz)}`}>
                      {tl(s.kz, 0, true)}
                      {s.kz_oran != null && <div className="pfy-oran">{oranYuzde(s.kz_oran, 1, true)}</div>}
                    </td>
                    <td className="sag pfy-eylem">
                      <button className="b-link" onClick={() => onDuzenle(s)}>Düzenle</button>
                      <button className="b-link pfy-sil" onClick={() => onSil(s)}>Sil</button>
                    </td>
                  </tr>
                )
              }),
            ]
          })}
        </tbody>
      </table>
    </div>
  )
}

// ── Ekle / düzenle penceresi ─────────────────────────────────────────────────

function Pencere({ baslik, onKapat, children }: {
  baslik: string; onKapat: () => void; children: ReactNode
}) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') onKapat() }
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  }, [onKapat])
  return (
    <div className="pfy-perde" onMouseDown={onKapat}>
      <div className="pfy-pencere" role="dialog" aria-modal="true" aria-label={baslik}
        onMouseDown={e => e.stopPropagation()}>
        <div className="pfy-pencere__bas">
          <h3>{baslik}</h3>
          <button className="b-link" onClick={onKapat} aria-label="Kapat">✕</button>
        </div>
        {children}
      </div>
    </div>
  )
}

function VarlikFormu({ ilk, onKapat, onKaydedildi }: {
  ilk: Partial<Satir>; onKapat: () => void; onKaydedildi: () => void
}) {
  const duzenleme = !!ilk.id
  const [tur, setTur] = useState<Tur>(ilk.tur ?? 'HISSE')
  const [kod, setKod] = useState(ilk.tur && madenMi(ilk.tur) ? '' : ilk.kod ?? '')
  const [miktarS, setMiktarS] = useState(ilk.miktar != null ? miktarYaz(ilk.miktar) : '')
  const [maliyetTipi, setMaliyetTipi] = useState<'birim' | 'toplam'>('birim')
  const [maliyetS, setMaliyetS] = useState(
    ilk.birim_maliyet != null ? ilk.birim_maliyet.toLocaleString('tr-TR', { maximumFractionDigits: 6 }) : '')
  const [notS, setNotS] = useState(ilk.not ?? '')
  const [gonderiliyor, setGonderiliyor] = useState(false)
  const [hata, setHata] = useState<string | null>(null)

  const b = turBilgi(tur)
  const miktar = sayiOku(miktarS)
  const maliyet = sayiOku(maliyetS)
  const birim = maliyet == null ? null : maliyetTipi === 'birim' ? maliyet : miktar ? maliyet / miktar : null
  const toplam = maliyet == null ? null : maliyetTipi === 'toplam' ? maliyet : miktar ? maliyet * miktar : null

  const maliyetTipiDegis = (t: 'birim' | 'toplam') => {
    // Yazılmış değeri yeni tipe çevir: kullanıcı aynı parayı iki kez yazmasın.
    const yeni = t === 'birim' ? birim : toplam
    setMaliyetTipi(t)
    if (yeni != null) setMaliyetS(yeni.toLocaleString('tr-TR', { maximumFractionDigits: t === 'birim' ? 6 : 2 }))
  }

  const eksik = useMemo(() => {
    if (!madenMi(tur) && !/^[A-Za-z0-9]{2,6}$/.test(kod.trim().replace(/\.IS$/i, ''))) return 'Kodu yaz (ör. ASELS, AFT).'
    if (miktar == null || miktar <= 0) return `${b.miktarAd} sıfırdan büyük olmalı.`
    if (maliyet == null || maliyet <= 0) return 'Maliyeti yaz.'
    return null
  }, [tur, kod, miktar, maliyet, b.miktarAd])

  const gonder = async () => {
    if (eksik) { setHata(eksik); return }
    setGonderiliyor(true); setHata(null)
    try {
      const r = await adminFetch(`${ADMIN}/portfoyum/kaydet`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: ilk.id, tur, kod: madenMi(tur) ? 'GRAM' : kod.trim(), miktar,
          ...(maliyetTipi === 'birim' ? { birim_maliyet: maliyet } : { toplam_maliyet: maliyet }),
          not: notS,
        }),
      })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(j?.error || `Kaydedilemedi (HTTP ${r.status}).`)
      onKaydedildi()
    } catch (e) {
      setHata(e instanceof Error ? e.message : String(e))
      setGonderiliyor(false)
    }
  }

  return (
    <Pencere baslik={duzenleme ? 'Varlığı düzenle' : 'Varlık ekle'} onKapat={onKapat}>
      <form className="pfy-form" onSubmit={e => { e.preventDefault(); gonder() }}>
        <div className="pfy-alan">
          <span className="pfy-etiket">Ne?</span>
          <div className="pfy-secim" role="group">
            {TURLER.map(t => (
              <button type="button" key={t.tur} className="u-seg" aria-pressed={tur === t.tur}
                disabled={duzenleme && tur !== t.tur} onClick={() => setTur(t.tur)}>{t.ad}</button>
            ))}
          </div>
        </div>

        {!madenMi(tur) ? (
          <label className="pfy-alan">
            <span className="pfy-etiket">{tur === 'HISSE' ? 'Hisse kodu' : 'Fon kodu (TEFAS)'}</span>
            <input value={kod} onChange={e => setKod(e.target.value.toUpperCase())} autoFocus={!duzenleme}
              placeholder={tur === 'HISSE' ? 'ör. ASELS' : 'ör. AFT'} maxLength={9} />
          </label>
        ) : (
          <p className="u-sub">{MADEN[tur]?.aciklama} Değeri piyasa fiyatından (ons × dolar kuru) hesaplanır.</p>
        )}

        <label className="pfy-alan">
          <span className="pfy-etiket">{b.miktarAd}</span>
          <input value={miktarS} onChange={e => setMiktarS(e.target.value)} inputMode="decimal"
            placeholder={tur === 'ALTIN' ? 'ör. 12,5' : tur === 'GUMUS' ? 'ör. 250' : tur === 'FON' ? 'ör. 2.500' : 'ör. 100'} />
          {miktar != null && <span className="pfy-onizleme">= {miktarYaz(miktar)} {b.birim}</span>}
        </label>

        <div className="pfy-alan">
          <span className="pfy-etiket">Ortalama maliyet</span>
          <div className="pfy-secim" role="group">
            <button type="button" className="u-seg" aria-pressed={maliyetTipi === 'birim'}
              onClick={() => maliyetTipiDegis('birim')}>1 {b.birim} için (₺)</button>
            <button type="button" className="u-seg" aria-pressed={maliyetTipi === 'toplam'}
              onClick={() => maliyetTipiDegis('toplam')}>Toplam ödediğim (₺)</button>
          </div>
          <input value={maliyetS} onChange={e => setMaliyetS(e.target.value)} inputMode="decimal"
            placeholder={maliyetTipi === 'birim' ? 'ör. 85,40' : 'ör. 25.000'} />
          {birim != null && toplam != null && (
            <span className="pfy-onizleme">
              = 1 {b.birim} {fmt(birim, fiyatBasamak(birim, tur))} ₺ · toplam {fmt(toplam, 2)} ₺
            </span>
          )}
        </div>

        <label className="pfy-alan">
          <span className="pfy-etiket">Not (isteğe bağlı)</span>
          <input value={notS} onChange={e => setNotS(e.target.value)} maxLength={200}
            placeholder="ör. hangi aracı kurumda" />
        </label>

        {hata && <p className="pfy-hata">{hata}</p>}

        <div className="pfy-form__alt">
          <button type="button" className="b-btn" onClick={onKapat}>Vazgeç</button>
          <button type="submit" className="b-btn b-btn--ana" disabled={gonderiliyor}>
            {gonderiliyor ? (tur === 'FON' ? 'TEFAS\'tan kontrol ediliyor…' : 'Kaydediliyor…') : 'Kaydet'}
          </button>
        </div>
      </form>
    </Pencere>
  )
}

function SilOnay({ s, onKapat, onSilindi }: { s: Satir; onKapat: () => void; onSilindi: () => void }) {
  const [hata, setHata] = useState<string | null>(null)
  const [bekle, setBekle] = useState(false)
  const ad = madenMi(s.tur) ? turBilgi(s.tur).ad : s.kod
  const sil = async () => {
    setBekle(true)
    try {
      const r = await adminFetch(`${ADMIN}/portfoyum/sil`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: s.id }),
      })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(j?.error || `Silinemedi (HTTP ${r.status}).`)
      onSilindi()
    } catch (e) {
      setHata(e instanceof Error ? e.message : String(e)); setBekle(false)
    }
  }
  return (
    <Pencere baslik={`${ad} silinsin mi?`} onKapat={onKapat}>
      <p className="u-sub">
        {ad} ({miktarYaz(s.miktar)} {turBilgi(s.tur).birim}) portföyünden çıkar. Geçmiş akşam
        kayıtları değişmez. Sattıysan silebilirsin; bir kısmını sattıysan bunun yerine miktarı düzenle.
      </p>
      {hata && <p className="pfy-hata">{hata}</p>}
      <div className="pfy-form__alt">
        <button className="b-btn" onClick={onKapat}>Vazgeç</button>
        <button className="b-btn pfy-sil-btn" onClick={sil} disabled={bekle}>{bekle ? 'Siliniyor…' : 'Evet, sil'}</button>
      </div>
    </Pencere>
  )
}
