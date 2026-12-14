// =============================================================================
// Aurion — Bugün  (route: /bugun)
//
// AÇILIŞ SAYFASI. Tek soruyu cevaplar: BUGÜN NE YAPMALIYIM?
//
// 06.12.2026 YENİDEN KURGU — "programı açan kişi ilk bakışta anlamalı"
//   Eski sayfa üç bant halindeydi (Piyasa → Model → Güven) ve sayfanın
//   asıl cevabı ("bugün alım yok") ikinci bandın içinde küçük yazıyla
//   duruyordu. En üstteki "İyimser 63" kadranı ise yanındaki "kısa vade aşağı"
//   ile çelişiyormuş gibi okunuyordu; "Tut · 50 · %100" halkası tek renkti,
//   "1575/150" bir hata sanılıyordu. Yeni düzen:
//     1. Cevap  — tek büyük cümle + gerekçesi + ne yapılabileceği
//     2. Kartlar — piyasa · haber tonu · modelin deneme portföyü · portföyüm.
//        Her kartın etiketi NE ölçtüğünü söyler ("haberlerin tonu" ≠ fiyat yönü),
//        böylece iki sinyal çelişkili değil, farklı şeyler olarak okunur.
//     3. Öneriler — yalnız AL çağrısı varsa (liste + grafik, eskisi gibi)
//     4. Güven  — sade dille; kalibrasyon / model yaşı / veri kayması yalnız
//        Uzman görünümünde (bkz. lib/gorunum.ts).
//
// DÜRÜSTLÜK KURALI DEĞİŞMEDİ: modelin hisse seçme gücü kanıtlanmadıkça bu
// sayfa bunu söyler — yalnız t-değeriyle değil, düz cümleyle.
// =============================================================================
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useNavigate, useOutletContext } from 'react-router-dom'
import type { SharedData } from '../App'
import { API, ADMIN, adminFetch } from '../lib/api'
import { useConfig } from '../lib/useConfig'
import { useUzman } from '../lib/gorunum'
import { fmt, yuzde, oranYuzde } from '../lib/format'
import { tazelikDurumu, sureYaz } from '../lib/tazelik'
import { ruhHaliHesapla, type AggRow } from '../lib/sentiment'
import { Gauge, DotStrip, BarWithRef, PriceBarriers } from '../components/viz'
import { TerimTip, Icon } from '../components/ui'
import { AlKarsilastirma, type GetiriKarsilastirma } from '../components/finance/AlKarsilastirma'
import { useEvidence } from '../components/finance/useEvidence'

// ── Arka uç şekilleri ────────────────────────────────────────────────────────
interface AdminStatus {
  model_age_hours?: number | null
  /** Rejim kapısı: XU100 EMA200'ün altındaysa yeni AL askıda. */
  regime?: { regime?: string; xu100?: number | null; ema?: number | null } | null
}
interface DriftResp {
  status?: string
  calibration?: {
    n_evaluated?: number | null; min_required?: number | null
    /** İlk dürüst okumanın TAHMİNİ tarihi (YYYY-MM-DD) — arka uç hesaplar. */
    ilk_okuma_tahmini?: string | null
  }
}
interface PaperSummary {
  positions?: Array<{ symbol: string }>
  total_return: number
  benchmark_return: number | null
  market_status: string
}
interface Commentary {
  stance?: { direction: 'YUKARI' | 'YATAY' | 'AŞAĞI'; confidence: string }
}

/** "2026-10-28" → "28 Ekim" */
const tarihYaz = (iso: string) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString('tr-TR', { day: 'numeric', month: 'long' })

const TANITIM_ANAHTAR = 'si_tanitim_kapali'

type Ton = 'up' | 'down' | 'warn' | 'flat'

export default function TodayPage() {
  const { assets, oracle } = useOutletContext<SharedData>()
  const navigate = useNavigate()
  const cfg = useConfig()
  const [uzman] = useUzman()

  const [agg, setAgg] = useState<AggRow[] | null>(null)
  const [st, setSt] = useState<AdminStatus | null>(null)
  const [alGetiri, setAlGetiri] = useState<GetiriKarsilastirma | null>(null)
  const kanit = useEvidence()
  const [golge, setGolge] = useState<{ sinav_gunu: number; esik_gun: number } | null>(null)
  const [dr, setDr] = useState<DriftResp | null>(null)
  const [paper, setPaper] = useState<PaperSummary | null>(null)
  const [yorum, setYorum] = useState<Commentary | null>(null)
  // Portföyüm (14.12.2026): kullanıcının gerçek varlıkları, oracle'da değerlenir.
  const [benim, setBenim] = useState<{
    varliklar: unknown[]
    toplam: { deger: number; gunluk: number | null; gunluk_oran: number | null; kz: number | null; kz_oran: number | null }
  } | null>(null)
  const [tanitim, setTanitim] = useState(() => localStorage.getItem(TANITIM_ANAHTAR) !== '1')

  useEffect(() => {
    let dur = false
    const al = () => {
      fetch(`${API}/signals/aggregate?hours=48`).then(r => r.ok ? r.json() : null)
        .then(d => { if (!dur && d) setAgg(d) }).catch(() => {})
      adminFetch(`${ADMIN}/portfoyum`).then(r => r.ok ? r.json() : null)
        .then(d => { if (!dur && d?.toplam) setBenim(d) }).catch(() => {})
      adminFetch(`${ADMIN}/status`).then(r => r.ok ? r.json() : null)
        .then(d => { if (!dur && d) setSt(d) }).catch(() => {})
      adminFetch(`${ADMIN}/prediction-log?limit=50`).then(r => r.ok ? r.json() : null)
        .then(d => { if (!dur && d?.summary?.getiri) setAlGetiri(d.summary.getiri) })
        .catch(() => {})
      adminFetch(`${ADMIN}/drift`).then(r => r.ok ? r.json() : null)
        .then(d => { if (!dur && d) setDr(d) }).catch(() => {})
      adminFetch(`${ADMIN}/paper-portfolio`).then(r => r.ok ? r.json() : null)
        .then(d => { if (!dur && d) setPaper(d) }).catch(() => {})
      adminFetch(`${ADMIN}/commentary`).then(r => r.ok ? r.json() : null)
        .then(d => { if (!dur && d && !d.error) setYorum(d) }).catch(() => {})
      adminFetch(`${ADMIN}/golge`).then(r => r.ok ? r.json() : null)
        .then(d => { if (!dur && d && !d.error) setGolge(d) }).catch(() => {})
    }
    al()
    const t = setInterval(al, 120_000)
    return () => { dur = true; clearInterval(t) }
  }, [])

  // ── Türetilenler ──────────────────────────────────────────────────────────

  const ruh = useMemo(() => ruhHaliHesapla(agg ?? []), [agg])

  const sonAnaliz = useMemo(() => {
    const m = new Map<string, typeof oracle[number]>()
    for (const o of oracle) {
      const v = m.get(o.symbol)
      if (!v || (o.analyzedAt ?? '') > (v.analyzedAt ?? '')) m.set(o.symbol, o)
    }
    return m
  }, [oracle])

  const cagrilar = useMemo(() =>
    [...sonAnaliz.values()]
      .filter(o => o.recommendation.includes('ALIM'))
      .sort((a, b) => b.confidence - a.confidence),
    [sonAnaliz])

  const [secili, setSecili] = useState<string | null>(null)
  const sembol = secili ?? cagrilar[0]?.symbol ?? null
  const analiz = sembol ? sonAnaliz.get(sembol) ?? null : null
  const varlik = sembol ? assets.find(a => a.symbol === sembol) ?? null : null

  /** Piyasa genişliği — BIST hisselerinin kaçı son seansı artıda kapattı. */
  const genislik = useMemo(() => {
    const bist = assets.filter(a => a.assetType === 'BIST'
      && a.close != null && a.open != null && a.open !== 0)
    const artida = bist.filter(a => (a.close as number) > (a.open as number)).length
    return { artida, toplam: bist.length }
  }, [assets])

  /** Başabaş isabet oranı — hedef/stop mesafelerinden türetilir (maliyet hariç). */
  const basabas = useMemo(() => {
    const { tp_atr_mult: tp, sl_atr_mult: sl } = cfg.model
    return tp + sl > 0 ? (sl / (tp + sl)) * 100 : null
  }, [cfg])

  const tazelik = tazelikDurumu(varlik?.recordedAt, analiz?.analyzedAt)

  const rejim = st?.regime
  const dususte = rejim?.regime === 'RISK_OFF' && !!rejim.xu100 && !!rejim.ema
  const yukseliste = rejim?.regime === 'RISK_ON'
  const endeksMesafe = rejim?.xu100 && rejim?.ema ? (rejim.ema / rejim.xu100 - 1) * 100 : null

  const secimKanitli = kanit?.measured ? !!kanit.ranking?.proven : null

  const sapmaVar = ['DRIFT', 'ALERT'].includes((dr?.status ?? '').toUpperCase())
  const kalibre = dr?.calibration
  const modelYasGun = st?.model_age_hours != null ? Math.round(st.model_age_hours / 24) : null

  const getiri = paper ? paper.total_return * 100 : null
  const kiyas = paper?.benchmark_return != null ? paper.benchmark_return * 100 : null

  const yon = yorum?.stance?.direction ?? null

  // ── Sayfanın cevabı ───────────────────────────────────────────────────────
  const yukleniyor = st == null && oracle.length === 0
  const cevap: { ton: Ton; baslik: string; aciklama: ReactNode } = yukleniyor
    ? { ton: 'flat', baslik: 'Veriler yükleniyor…',
        aciklama: 'Model ve fiyat servisleri birkaç saniye içinde cevap verir.' }
    : cagrilar.length > 0
      ? { ton: 'up',
          baslik: `Bugün ${cagrilar.length} hissede alım sinyali var`,
          aciklama: <>
            Model bu hisselerde önümüzdeki 10 işlem gününde fiyatın önce hedefe
            ulaşma ihtimalini yeterince yüksek görüyor. Her birinin hedef ve
            zarar-kes seviyesi aşağıda.
            {secimKanitli === false && <> <b>Not:</b> modelin hisse seçme gücü henüz
              kanıtlanmadı — sinyali tek başına alım sebebi sayma.</>}
          </> }
      : dususte
        ? { ton: 'warn',
            baslik: 'Bugün alım yok — piyasa düşüş trendinde',
            aciklama: <>
              BIST-100 (<span className="u-num">{fmt(rejim!.xu100!, 0)}</span>) uzun
              vadeli ortalamasının (<span className="u-num">{fmt(rejim!.ema!, 0)}</span>)
              {' '}<b className="u-num">{yuzde(endeksMesafe, 1)}</b> altında. Model düşen
              piyasada yeni alım önermiyor; endeks bu seviyeyi geçince öneriler
              kendiliğinden başlar. Beklemek de bir karar.
            </> }
        : { ton: 'flat',
            baslik: 'Bugün alım sinyali yok',
            aciklama: <>
              Hiçbir hisse modelin eşiklerini geçmedi. Bu bir arıza değil — model
              bugün beklemeyi öneriyor.
            </> }

  const kapatTanitim = () => { localStorage.setItem(TANITIM_ANAHTAR, '1'); setTanitim(false) }

  return (
    <div className="ui2 bugun">

      {/* ══ 0 ══ İlk açılış tanıtımı — bir kez kapatılınca bir daha çıkmaz ══ */}
      {tanitim && (
        <section className="b-tanitim" aria-label="Aurion nasıl çalışır">
          <div className="b-tanitim__bas">
            <b>Aurion nasıl çalışır?</b>
            <button className="b-link" onClick={kapatTanitim}>Anladım, gizle</button>
          </div>
          <ol className="b-tanitim__adim">
            <li><b>Her işlem günü kapanıştan sonra</b> model {sonAnaliz.size || 50} BIST
              hissesini inceler.</li>
            <li>Her hisse için sorar: <b>önümüzdeki 10 işlem gününde fiyat önce hedefe mi,
              zarar-kes seviyesine mi değer?</b> İhtimal yeterince yüksek ve piyasa
              uygunsa <b>AL</b> der.</li>
            <li>Her tahminini kaydedip vadesi gelince kendisi puanlar. Ne kadar
              güvenilir olduğunu <b>Model</b> sekmesinde görebilirsin.</li>
          </ol>
          <span className="u-sub">Kişisel analiz aracıdır, yatırım tavsiyesi değildir.</span>
        </section>
      )}

      {/* ══ 1 ══ Cevap ═══════════════════════════════════════════════════════ */}
      <section className={`b-cevap b-cevap--${cevap.ton}`}>
        <h1 className="b-cevap__baslik">{cevap.baslik}</h1>
        <p className="b-cevap__aciklama">{cevap.aciklama}</p>
        <div className="b-cevap__eylem">
          {cagrilar.length > 0 && (
            <button className="b-btn b-btn--ana"
                    onClick={() => document.getElementById('b-oneriler')?.scrollIntoView({ behavior: 'smooth' })}>
              Önerileri gör
            </button>
          )}
          <button className="b-btn" onClick={() => navigate('/sembol')}>
            <Icon name="trending-up" size={14} /> Bir hisseye bak
          </button>
          <button className="b-btn" onClick={() => navigate('/tarayici?g=temel')}>
            <Icon name="target" size={14} /> Hisseleri karşılaştır
          </button>
          <button className="b-btn" onClick={() => navigate('/portfolio')}>
            <Icon name="briefcase" size={14} /> Portföyüm
          </button>
          {!tanitim && (
            <button className="b-link" onClick={() => setTanitim(true)}>Nasıl çalışır?</button>
          )}
        </div>
      </section>

      {/* ══ 2 ══ Kartlar ═════════════════════════════════════════════════════ */}
      <section className="b-kartlar">
        {/* Piyasa — trend (rejim) + son seansın genişliği */}
        <div className="b-kart">
          <span className="b-kart__etiket">Piyasa yönü</span>
          <span className={`b-kart__deger ${dususte ? 'u-down' : yukseliste ? 'u-up' : ''}`}>
            {dususte ? 'Düşüş trendi' : yukseliste ? 'Yükseliş trendi' : '—'}
          </span>
          {genislik.toplam > 0 && (
            <>
              <DotStrip artida={genislik.artida} toplam={genislik.toplam}
                        genislik={400} yukseklik={22} />
              <span className="u-sub">
                Son seansta <b className="u-num">{genislik.toplam}</b> hisseden{' '}
                <b className="u-num">{genislik.artida}</b> tanesi yükseldi.
              </span>
            </>
          )}
          {yon && (
            <span className="u-sub">
              Kısa vadeli görünüm:{' '}
              <b className={yon === 'YUKARI' ? 'u-up' : yon === 'AŞAĞI' ? 'u-down' : ''}>
                {yon.toLocaleLowerCase('tr-TR')}</b>
              {yorum?.stance?.confidence && ` (${yorum.stance.confidence.toLocaleLowerCase('tr-TR')} güven)`}
            </span>
          )}
        </div>

        {/* Haber tonu — fiyat yönü DEĞİL; etiket bunu açıkça söylüyor */}
        <div className="b-kart">
          <span className="b-kart__etiket">Haberlerin tonu</span>
          <div style={{ display: 'flex', justifyContent: 'center' }}>
            <Gauge deger={ruh.puan} genislik={150} />
          </div>
          <span className="u-sub">
            Son 48 saatteki {ruh.haberSayisi.toLocaleString('tr-TR')} haberin genel havası.
            Fiyatın yönünü göstermez.
          </span>
        </div>

        {/* Modelin deneme portföyü */}
        <button className="b-kart b-kart--tik" onClick={() => navigate('/model-portfoy')}>
          <span className="b-kart__etiket">Modelin deneme portföyü</span>
          <span className={`b-kart__deger u-num ${getiri == null ? '' : getiri >= 0 ? 'u-up' : 'u-down'}`}>
            {getiri == null ? '—' : yuzde(getiri, 1, true)}
          </span>
          {kiyas != null && getiri != null && (
            <span className="u-sub">
              BIST-100 aynı dönemde <b className="u-num">{yuzde(kiyas, 1, true)}</b> —
              model endeksten{' '}
              <b className={getiri - kiyas >= 0 ? 'u-up' : 'u-down'}>
                {fmt(Math.abs(getiri - kiyas), 1)} puan {getiri - kiyas >= 0 ? 'iyi' : 'kötü'}
              </b>.
            </span>
          )}
          <span className="u-sub">Gerçek para değil: modelin kendi kurallarıyla tuttuğu sanal portföy.</span>
          <span className="b-kart__git">Ayrıntı →</span>
        </button>

        {/* Kullanıcının kendi portföyü */}
        <button className="b-kart b-kart--tik" onClick={() => navigate('/portfolio')}>
          <span className="b-kart__etiket">Portföyüm</span>
          {benim && benim.varliklar.length > 0 ? (
            <>
              <span className={`b-kart__deger u-num ${benim.toplam.gunluk == null ? '' : benim.toplam.gunluk >= 0 ? 'u-up' : 'u-down'}`}>
                {benim.toplam.gunluk_oran == null ? `${fmt(benim.toplam.deger, 0)} ₺` : `Bugün ${oranYuzde(benim.toplam.gunluk_oran, 2, true)}`}
              </span>
              <span className="u-sub">
                Değeri <b className="u-num">{fmt(benim.toplam.deger, 0)} ₺</b>
                {benim.toplam.kz != null && <>
                  {' '}· başından beri{' '}
                  <b className={`u-num ${benim.toplam.kz >= 0 ? 'u-up' : 'u-down'}`}>
                    {oranYuzde(benim.toplam.kz_oran, 1, true)}
                  </b>
                </>}
              </span>
              <span className="b-kart__git">Portföye git →</span>
            </>
          ) : (
            <>
              <span className="b-kart__deger" style={{ color: 'var(--u-text-3)' }}>Henüz boş</span>
              <span className="u-sub">
                Hisselerini, gram altınını ve fonlarını ekle; değerini, günlük
                değişimini ve kâr/zararını burada gör.
              </span>
              <span className="b-kart__git">Varlık ekle →</span>
            </>
          )}
        </button>
      </section>

      {/* ══ 3 ══ Öneriler — yalnız AL çağrısı varsa ═════════════════════════
          Çağrı, gerekçesi ve grafiği YAN YANA: karar ile kanıt aynı yerde. */}
      {cagrilar.length > 0 && (
        <section className="u-band" id="b-oneriler">
          <div className="u-band__head">
            <h2 className="u-band__q">Bugünün önerileri</h2>
            <span className="u-sub">bir hisseye tıkla, grafiği ve seviyeleri sağda görünsün</span>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '286px minmax(0, 1fr)',
                        gap: 'var(--u-s5)', alignItems: 'start' }}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              {cagrilar.slice(0, 7).map(c => (
                <button key={c.symbol} onClick={() => setSecili(c.symbol)}
                        className={`u-pick${c.symbol === sembol ? ' u-pick--on' : ''}`}>
                  <span style={{ display: 'flex', flexDirection: 'column', gap: 5, minWidth: 0 }}>
                    <span style={{ display: 'flex', alignItems: 'baseline', gap: 'var(--u-s2)' }}>
                      <b style={{ fontSize: 'var(--u-t-lead)' }}>{c.symbol}</b>
                      <span className="u-sub" style={{ color: 'var(--u-up)' }}>{c.recommendation}</span>
                    </span>
                    <BarWithRef deger={c.confidence * 100} esik={basabas}
                                gosterDeger={false} yukseklik={5} />
                  </span>
                  <span className="u-num u-exact" style={{ alignSelf: 'center' }}>
                    {oranYuzde(c.confidence, 0)}
                  </span>
                </button>
              ))}
              <span className="u-sub" style={{ padding: '6px var(--u-s3) 0' }}>
                Yüzde, modelin <TerimTip ad="Güven">güvenidir</TerimTip>.
                {uzman
                  ? <> Çubuktaki işaret başabaş eşiği ({yuzde(basabas, 0)}, maliyet hariç).
                      Geçmiş sınavda üstteki hisseler alttakilerden iyi gitmedi — sırayı
                      seçim için kullanmayın.</>
                  : <> Üstteki hisseler geçmişte alttakilerden daha iyi gitmedi; sıraya
                      değil, seviyelere bak.</>}
              </span>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--u-s3)', minWidth: 0 }}>
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 'var(--u-s3)', flexWrap: 'wrap' }}>
                <span className="u-hero">{analiz?.symbol ?? '—'}</span>
                {analiz && (
                  <span style={{ fontSize: 'var(--u-t-lead)', fontWeight: 600, color: 'var(--u-up)' }}>
                    {analiz.recommendation}</span>
                )}
                {varlik?.close != null && (
                  <span className="u-num"
                        style={{ fontSize: 'var(--u-t-num)', fontWeight: 600,
                                 color: tazelik.mesaj ? 'var(--u-text-3)' : undefined }}>
                    {fmt(varlik.close)}
                  </span>
                )}
                {tazelik.mesaj && (
                  <span className="u-seg" title={tazelik.mesaj}
                        style={{ color: 'var(--u-warn)', borderColor: 'var(--u-warn)', cursor: 'help' }}>
                    {tazelik.analizdenEski ? 'fiyat analizden eski' : sureYaz(tazelik.yasDk)}
                  </span>
                )}
                <div style={{ flexGrow: 1 }} />
                <span className="u-sub">
                  <TerimTip ad="Hedef">Hedef</TerimTip>{' '}
                  <b className="u-num u-up">{fmt(analiz?.shortTermTarget ?? null)}</b>
                  {' · '}
                  <TerimTip ad="Stop">Zarar-kes</TerimTip>{' '}
                  <b className="u-num u-down">{fmt(analiz?.shortTermStop ?? null)}</b>
                  {uzman && <>
                    {' · '}<TerimTip ad="R:R">R:R</TerimTip>{' '}
                    <b className="u-num">{fmt(analiz?.riskRewardRatio ?? null)}</b>
                    {' · '}Boyut{' '}
                    <b className="u-num">
                      {analiz?.positionSizePct != null ? oranYuzde(analiz.positionSizePct, 1) : '—'}
                    </b>
                  </>}
                </span>
              </div>
              {sembol && (
                <PriceBarriers sembol={sembol} analiz={analiz} yukseklik={300}
                               ondalik={varlik?.assetType === 'FOREX' ? 4 : 2} />
              )}
            </div>
          </div>
        </section>
      )}

      {/* ══ 4 ══ Güven ═══════════════════════════════════════════════════════
          Sade: iki soru, düz cümle. Uzman: bakım ölçüleri de (eski üçüncü bant). */}
      <section className="u-band">
        <div className="u-band__head">
          <h2 className="u-band__q">Modele ne kadar güvenebilirim?</h2>
          <button className="b-link" onClick={() => navigate('/model')}>ayrıntılar Model sekmesinde →</button>
        </div>

        <div className="b-guven">
          <div className="u-cell" style={{ minHeight: 0 }}>
            <span className="u-label">İyi hisseyi kötüden ayırabiliyor mu?</span>
            <span className="b-kart__deger" style={{
              color: secimKanitli == null ? undefined : secimKanitli ? 'var(--u-up)' : 'var(--u-warn)' }}>
              {secimKanitli == null ? 'Ölçülüyor' : secimKanitli ? 'Evet' : 'Henüz kanıtlanmadı'}
            </span>
            <span className="u-sub">
              {secimKanitli === false
                ? <>{fmt(kanit?.n_days ?? null, 0)} günlük geçmiş sınavda modelin “daha iyi”
                    dediği hisseler ötekilerden belirgin şekilde iyi gitmedi. Bu yüzden
                    sistemi iki güvenlik kuralı yönetiyor: <b>düşen piyasada alım yok</b> ve{' '}
                    <b>riskli hisseye alım yok</b>.</>
                : secimKanitli ? 'Geçmiş sınavda modelin seçtiği hisseler ötekilerden iyi gitti.'
                : 'Yeterli geçmiş birikince burada sonuç görünecek.'}
              {golge && <> Daha iyi olabilecek yeni bir model canlı sınavda:{' '}
                <b className="u-num">{golge.sinav_gunu}/{golge.esik_gun}</b> gün.</>}
            </span>
          </div>

          <div className="u-cell" style={{ minHeight: 0 }}>
            <span className="u-label">AL dediklerine uymak işe yaradı mı?</span>
            <AlKarsilastirma veri={alGetiri} sade={!uzman} />
          </div>

          {uzman && (
            <>
              <div className="u-cell" style={{ minHeight: 0 }}>
                <span className="u-label">Puanlanan tahmin</span>
                <span className="u-big u-num">
                  {kalibre?.n_evaluated != null ? fmt(kalibre.n_evaluated, 0) : '—'}
                </span>
                <span className="u-sub">
                  {kalibre?.min_required != null && (kalibre.n_evaluated ?? 0) >= kalibre.min_required
                    ? <>Kalibrasyon için gereken en az {fmt(kalibre.min_required, 0)} tahmin
                        birikti; güven yüzdeleri gerçekle karşılaştırılabiliyor.</>
                    : kalibre?.ilk_okuma_tahmini
                      ? <>Güven yüzdeleri gerçekle ilk kez{' '}
                          <b style={{ color: 'var(--u-text)' }}>{tarihYaz(kalibre.ilk_okuma_tahmini)}</b>
                          {' '}civarında karşılaştırılabilecek.</>
                      : 'Bir tahmin ancak ~20 gün sonra puanlanabiliyor.'}
                </span>
              </div>
              <div className="u-cell" style={{ minHeight: 0 }}>
                <span className="u-label">Model yaşı</span>
                <span className="u-big u-num">{modelYasGun == null ? '—' : `${modelYasGun} gün`}</span>
                <span className="u-sub">Terfi kararı için 30 günlük taze veri gerekiyor.</span>
              </div>
              <div className="u-cell" style={{ minHeight: 0 }}>
                <span className="u-label">Veri kayması</span>
                <span className={`u-big ${sapmaVar ? 'u-warn' : 'u-flat'}`}
                      style={{ fontSize: 'var(--u-t-num)', fontWeight: 700 }}>
                  {dr?.status ? (sapmaVar ? 'Sapma var' : 'Normal') : '—'}
                </span>
                <span className="u-sub">
                  Canlı veri eğitim verisinden uzaklaşıyorsa uyarır. Otomatik eğitimi <b>tetiklemez</b>.
                </span>
              </div>
            </>
          )}
        </div>
      </section>
    </div>
  )
}
