// =============================================================================
// SerInvest — Haftalık özet  (Model → "Bu hafta")
//
// PLAN_2026-10 Faz 4: "kaçan işlem günleri, yedek durumu, disk büyümesi".
// Program akşamları sık kapalı kalıyor; kaçan günler sonradan tamamlanıyor,
// yedek makine açıkken alınıyor. Bunlar ayrı ekranlardaydı; burada bir hafta
// tek bakışta: önce "yolunda mı?" cümlesi, sonra günler, sonra sayılar.
// Dosya düzeyindeki ayrıntı Uzman görünümünde.
// =============================================================================
import { useEffect, useState } from 'react'
import { ADMIN, adminFetch } from '../../lib/api'
import { fmt, oranYuzde } from '../../lib/format'

type GunDurum = 'canli' | 'sonradan' | 'eksik' | 'bekliyor' | 'tatil' | 'kayit_oncesi'
interface Gun {
  gun: string; ad: string; durum: GunDurum; aciklama?: string
  n_tahmin: number; yarim: boolean; golge: 'canli' | 'sonradan' | 'eksik' | null
}
interface Sonuc { n: number; hedef: number; stop: number; ortada: number; ort_getiri: number | null }
interface Ozet {
  hafta: { pazartesi: string; pazar: string; onceki: string; sonraki: string | null; devam_ediyor: boolean }
  hesaplandi: string
  durum: 'iyi' | 'dikkat'
  uyarilar: string[]
  islem_gunleri: Gun[]
  tahminler: {
    hafta: { tahmin: number; al: number; al_semboller: string[]; sembol: number }
    vade: { toplam: number; degerlendirilen: number; geciken: number; al: Sonuc; tumu: Sonuc }
  }
  yedek: {
    erisim: boolean
    gunler?: { gun: string; ad: string; var: boolean; bayt: number | null }[]
    son?: { gun: string; saat: string | null; bayt: number; yas_gun: number } | null
    adet?: number; toplam_bayt?: number
    /** Haftanın tamamı en eski saklanan yedekten önce: yedekler silinmiş. */
    en_eski?: string | null; saklanmiyor?: boolean
  }
  /** Son geri yükleme sınaması — şu anki durum (yedek servisi 30 günde bir sınar). */
  geri_yukleme?: {
    erisim: boolean; adet?: number
    son?: {
      zaman: string; gun: string; yas_gun: number; sonuc: string; sure_sn: number | null
      tahmin_gunlugu: { yedek: number; canli: number; eksik: number } | null
      postgres: { tablo: number; satir: number; canli_satir: number } | null
      sorunlar: string[]
    } | null
  }
  disk: {
    olcum: { gun: string; veri_bayt: number; yedek_bayt: number | null } | null
    taban_gun?: string
    buyume?: { veri_bayt: number; yedek_bayt: number | null } | null
    en_buyuk?: { dosya: string; bayt: number }[]
    en_cok_buyuyen?: { dosya: string; artis: number }[]
  }
  model: {
    portfoy: { getiri: number; endeks: number | null; bas: string; son: string } | null
    golge: { sinav_gunu: number; esik_gun: number; durum: string } | null
    oz_denetim: { genel: string; sayim: Record<string, number>
                  sorunlar: { durum: string; baslik: string }[] } | null
  }
  error?: string
}

const GUN_METNI: Record<GunDurum, string> = {
  canli: 'Kaydedildi', sonradan: 'Sonradan tamamlandı', eksik: 'Kayıt yok',
  bekliyor: 'Henüz kapanmadı', tatil: 'Tatil', kayit_oncesi: 'Kayıt başlamadan önce',
}
const GUN_TON: Record<GunDurum, string> = {
  canli: 'up', sonradan: 'up', eksik: 'down', bekliyor: 'flat', tatil: 'flat', kayit_oncesi: 'flat',
}

const tarih = (iso: string, yil = false) =>
  new Date(iso + 'T00:00:00').toLocaleDateString('tr-TR',
    yil ? { day: 'numeric', month: 'long', year: 'numeric' } : { day: 'numeric', month: 'long' })

const boyut = (b: number | null | undefined) => {
  if (b == null) return '—'
  const mb = b / 1024 ** 2
  return mb >= 1024 ? `${fmt(mb / 1024, 2)} GB` : `${fmt(mb, mb < 10 ? 1 : 0)} MB`
}
const artis = (b: number | null | undefined) =>
  b == null ? '—' : `${b >= 0 ? '+' : '−'}${boyut(Math.abs(b))}`

const KISA: Record<string, string> = {
  Pazartesi: 'Pt', Salı: 'Sa', Çarşamba: 'Ça', Perşembe: 'Pe', Cuma: 'Cu', Cumartesi: 'Ct', Pazar: 'Pz',
}

const kacGunOnce = (n: number) => n === 0 ? 'bugün' : n === 1 ? 'dün' : `${n} gün önce`

export function HaftalikOzet() {
  /** Gösterilen haftanın herhangi bir günü; null = bu hafta. */
  const [gun, setGun] = useState<string | null>(null)
  const [oz, setOz] = useState<Ozet | null>(null)
  const [hata, setHata] = useState<string | null>(null)
  /** Son tamamlanan isteğin anahtarı; istenenden farklıysa yükleniyor. */
  const [yuklenen, setYuklenen] = useState<string | null>(null)
  const anahtar = gun ?? 'bu'
  const yukleniyor = yuklenen !== anahtar

  useEffect(() => {
    let dur = false
    adminFetch(`${ADMIN}/haftalik-ozet${gun ? `?gun=${gun}` : ''}`)
      .then(r => r.json())
      .then((d: Ozet) => {
        if (dur) return
        if (d.error) { setHata(d.error); setOz(null) } else { setOz(d); setHata(null) }
      })
      .catch(() => { if (!dur) setHata('Özet alınamadı — oracle servisi çalışıyor mu?') })
      .finally(() => { if (!dur) setYuklenen(gun ?? 'bu') })
    return () => { dur = true }
  }, [gun])

  if (!oz) {
    return (
      <div className="b-cevap" style={{ marginBottom: 'var(--u-s4)' }}>
        <p className="b-cevap__aciklama">{hata ?? (yukleniyor ? 'Hafta özetleniyor…' : '—')}</p>
      </div>
    )
  }

  const h = oz.hafta
  const t = oz.tahminler
  const y = oz.yedek
  const d = oz.disk
  const m = oz.model
  const gy = oz.geri_yukleme
  const sonradan = oz.islem_gunleri.filter(g => g.durum === 'sonradan').length
  const yedekGun = y.gunler?.filter(g => g.var).length ?? 0
  const kapanan = oz.islem_gunleri.filter(g => g.durum === 'canli' || g.durum === 'sonradan').length

  return (
    <div className="ho" style={{ opacity: yukleniyor ? 0.6 : 1 }}>
      {/* Hafta gezinme */}
      <div className="ho-gezin">
        <button className="b-btn" onClick={() => setGun(h.onceki)} aria-label="Önceki hafta">‹ Önceki</button>
        <div className="ho-gezin__baslik">
          {tarih(h.pazartesi)} – {tarih(h.pazar, true)}
          {h.devam_ediyor && <span className="ho-gezin__not">· hafta sürüyor</span>}
        </div>
        <button className="b-btn" disabled={!h.sonraki} style={{ opacity: h.sonraki ? 1 : 0.4 }}
                onClick={() => h.sonraki && setGun(h.sonraki)} aria-label="Sonraki hafta">Sonraki ›</button>
        {gun && <button className="b-link" onClick={() => setGun(null)}>Bu haftaya dön</button>}
      </div>

      {/* Cevap */}
      <div className={`b-cevap b-cevap--${oz.durum === 'iyi' ? 'up' : 'warn'}`} style={{ marginBottom: 'var(--u-s4)' }}>
        <h2 className="b-cevap__baslik">
          {oz.durum === 'iyi'
            ? (h.devam_ediyor ? 'Bu hafta şimdiye kadar her şey yolunda' : 'Bu hafta her şey yolunda gitti')
            : `${oz.uyarilar.length} şeye bakmak gerekiyor`}
        </h2>
        {oz.durum === 'iyi'
          ? <p className="b-cevap__aciklama">
              {kapanan === 0
                ? 'Bu hafta henüz kapanmış işlem günü yok. '
                : <>Kapanan {kapanan} işlem gününün tahmini kayıtlı
                    {sonradan > 0 && <> ({sonradan} gün program kapalıydı, sonradan tamamlandı)</>}. </>}
              {t.vade.toplam > 0 && <>Vadesi dolan {t.vade.toplam} tahminin hepsi değerlendirildi. </>}
              {y.erisim && !y.saklanmiyor && (h.devam_ediyor
                ? y.son && <>Son yedek <b>{kacGunOnce(y.son.yas_gun)}</b> alındı.</>
                : <>Hafta içinde <b>{yedekGun}</b> gün yedek alındı.</>)}
            </p>
          : <ul className="ho-uyarilar">{oz.uyarilar.map((u, i) => <li key={i}>{u}</li>)}</ul>}
      </div>

      {/* Günler */}
      <div className="u-label" style={{ marginBottom: 'var(--u-s2)' }}>
        İşlem günleri
        <span className="ho-ipucu">
          {' '}· her akşam kapanıştan sonra modelin tahmini kaydedilir; program kapalıysa
          ertesi açılışta sonradan tamamlanır
        </span>
      </div>
      <div className="ho-gunler" style={{ marginBottom: 'var(--u-s4)' }}>
        {oz.islem_gunleri.map(g => (
          <div key={g.gun} className={`ho-gun ho-gun--${GUN_TON[g.durum]}`}>
            <div className="ho-gun__ad">{g.ad}<span>{tarih(g.gun)}</span></div>
            <div className="ho-gun__durum">
              {g.durum === 'canli' || g.durum === 'sonradan' ? '✓ ' : g.durum === 'eksik' ? '✗ ' : ''}
              {g.durum === 'tatil' ? (g.aciklama ?? 'Tatil') : GUN_METNI[g.durum]}
            </div>
            {g.yarim && <div className="ho-gun__not">Yarım gün (arife)</div>}
            <div className="ho-gun__not uzman-only">
              {g.n_tahmin > 0 && <>{g.n_tahmin} hisse</>}
              {g.golge && <>{g.n_tahmin > 0 ? ' · ' : ''}gölge: {g.golge === 'eksik' ? 'yok' : g.golge === 'sonradan' ? 'sonradan' : 'kayıtlı'}</>}
            </div>
          </div>
        ))}
      </div>

      {/* Dört kart */}
      <div className="b-kartlar" style={{ marginBottom: 'var(--u-s4)' }}>
        <div className="b-kart">
          <div className="b-kart__etiket">Haftanın tahminleri</div>
          <div className="b-kart__deger">
            {t.hafta.al === 0 ? 'Alım önerisi yok' : `${t.hafta.al} alım önerisi`}
          </div>
          <div className="u-sub">
            {t.hafta.tahmin === 0
              ? 'Bu hafta kayıtlı tahmin yok.'
              : <>{t.hafta.sembol} hisse için {t.hafta.tahmin} tahmin kaydedildi
                  {t.hafta.al > 0 && <>: {t.hafta.al_semboller.join(', ')}</>}.</>}
          </div>
        </div>

        <div className="b-kart">
          <div className="b-kart__etiket">Sonucu belli olanlar</div>
          <div className="b-kart__deger">
            {t.vade.toplam === 0 ? '—' : `${t.vade.degerlendirilen} / ${t.vade.toplam}`}
          </div>
          <div className="u-sub">
            {t.vade.toplam === 0
              ? 'Bu hafta vadesi dolan tahmin yok (tahminler 20 gün sonra yargılanır).'
              : t.vade.al.n === 0
                ? <>Vadesi dolan tahminlerin {t.vade.degerlendirilen} tanesi değerlendirildi; aralarında alım önerisi yoktu.</>
                : <>Alım önerilerinden <b>{t.vade.al.hedef}</b> tanesi kazançla, <b>{t.vade.al.stop}</b> tanesi zararla
                    bitti{t.vade.al.ortada > 0 && <>, {t.vade.al.ortada} tanesi yatay</>}.
                    {t.vade.al.ort_getiri != null && <> Ortalama sonuç <b>{oranYuzde(t.vade.al.ort_getiri, 1, true)}</b>.</>}</>}
            {t.vade.geciken > 0 && <> <span style={{ color: 'var(--u-warn)' }}>{t.vade.geciken} tanesi değerlendirme bekliyor.</span></>}
          </div>
        </div>

        <div className="b-kart">
          <div className="b-kart__etiket">Modelin deneme portföyü</div>
          <div className="b-kart__deger"
               style={{ color: m.portfoy == null || Math.abs(m.portfoy.getiri) < 0.00005 ? undefined
                             : m.portfoy.getiri > 0 ? 'var(--u-up)' : 'var(--u-down)' }}>
            {m.portfoy ? oranYuzde(m.portfoy.getiri, 2, true) : '—'}
          </div>
          <div className="u-sub">
            {m.portfoy == null
              ? 'Bu hafta için portföy kaydı yok.'
              : m.portfoy.endeks == null
                ? 'Haftalık değişim.'
                : <>Aynı dönemde BIST 100: <b>{oranYuzde(m.portfoy.endeks, 2, true)}</b>.</>}
            {m.portfoy && m.portfoy.bas !== m.portfoy.son && <> ({tarih(m.portfoy.bas)} – {tarih(m.portfoy.son)})</>}
          </div>
        </div>

        <div className="b-kart">
          <div className="b-kart__etiket">Yedek</div>
          <div className="b-kart__deger"
               style={{ color: !y.erisim || !y.son ? 'var(--u-down)'
                             : h.devam_ediyor && y.son.yas_gun > 2 ? 'var(--u-warn)' : undefined }}>
            {!y.erisim ? 'Okunamadı'
              : !h.devam_ediyor ? (y.saklanmiyor ? 'Silindi' : `${yedekGun} gün`)
              : y.son ? kacGunOnce(y.son.yas_gun).replace(/^./, c => c.toLocaleUpperCase('tr-TR')) : 'Yok'}
          </div>
          <div className="u-sub">
            {!y.erisim
              ? 'Yedek klasörüne ulaşılamıyor.'
              : y.saklanmiyor
              ? <>Bu haftanın yedekleri artık saklanmıyor: en yeni {y.adet} yedek tutulur, en eskisi {y.en_eski ? tarih(y.en_eski) : '—'}.</>
              : h.devam_ediyor
              ? <>
                  {y.son && <>Son yedek {tarih(y.son.gun)}{y.son.saat ? `, ${y.son.saat.slice(11, 16)}` : ''} · {boyut(y.son.bayt)}. </>}
                  Bu hafta {yedekGun} gün yedek alındı.
                </>
              : <>Haftanın {yedekGun} gününde yedek alındı. Yedek program açıkken günde bir kez alınır.</>}
          </div>
          {y.erisim && !y.saklanmiyor && y.gunler && y.gunler.length > 0 && (
            <div className="ho-yedek-gunler" aria-label="Haftanın yedekleri">
              {y.gunler.map(g => (
                <span key={g.gun} title={`${g.ad}: ${g.var ? 'yedek var' : 'yedek yok'}`}
                      className={g.var ? 'var' : ''}>{KISA[g.ad] ?? g.ad.slice(0, 2)}</span>
              ))}
            </div>
          )}
          {h.devam_ediyor && gy?.erisim && (
            <div className="u-sub ho-sinama">
              {gy.son
                ? <>Geri yükleme en son <b>{tarih(gy.son.gun)}</b> denendi:{' '}
                    <b style={{ color: gy.son.sonuc === 'GECTI' ? 'var(--u-up)' : 'var(--u-down)' }}>
                      {gy.son.sonuc === 'GECTI' ? 'sorunsuz' : 'sorun çıktı'}</b>.</>
                : 'Yedekten geri yükleme henüz denenmedi.'}
              <span className="ho-ipucu"> Yedek 30 günde bir gerçekten geri yüklenip denenir.</span>
            </div>
          )}
        </div>
      </div>

      {/* Disk */}
      <div className="b-kart" style={{ marginBottom: 'var(--u-s4)' }}>
        <div className="b-kart__etiket">Disk</div>
        {d.olcum == null
          ? <div className="u-sub">Bu hafta disk ölçümü yok. Ölçüm program açıkken günde bir kez alınır.</div>
          : <>
              <div className="u-sub">
                Veriler <b>{boyut(d.olcum.veri_bayt)}</b>
                {d.buyume && <> (bu hafta {artis(d.buyume.veri_bayt)})</>}
                {d.olcum.yedek_bayt != null && <> · yedekler <b>{boyut(d.olcum.yedek_bayt)}</b>
                  {d.buyume?.yedek_bayt != null && <> ({artis(d.buyume.yedek_bayt)})</>}</>}.
                {!d.buyume && <> Büyüme bir önceki haftanın ölçümüyle karşılaştırılır; bu ilk ölçüm haftası.</>}
                {y.erisim && y.adet ? <> En yeni {y.adet} yedek saklanıyor, eskiler kendiliğinden silinir.</> : null}
              </div>
              <div className="uzman-only ho-dosyalar">
                {d.en_cok_buyuyen && d.en_cok_buyuyen.length > 0 && (
                  <div>
                    <div className="ho-dosyalar__baslik">En çok büyüyen ({d.taban_gun ? tarih(d.taban_gun) : '—'} → {tarih(d.olcum.gun)})</div>
                    {d.en_cok_buyuyen.map(f => (
                      <div key={f.dosya} className="ho-dosya"><span>{f.dosya}</span><b>{artis(f.artis)}</b></div>
                    ))}
                  </div>
                )}
                {d.en_buyuk && d.en_buyuk.length > 0 && (
                  <div>
                    <div className="ho-dosyalar__baslik">En büyük dosyalar</div>
                    {d.en_buyuk.map(f => (
                      <div key={f.dosya} className="ho-dosya"><span>{f.dosya}</span><b>{boyut(f.bayt)}</b></div>
                    ))}
                  </div>
                )}
              </div>
            </>}
      </div>

      {/* Uzman: gölge sınav + öz denetim */}
      <div className="uzman-only b-kart" style={{ marginBottom: 'var(--u-s4)' }}>
        <div className="b-kart__etiket">Arka plan · şu anki durum</div>
        <div className="u-sub">
          {m.golge
            ? <>Gölge sınav: <b>{m.golge.sinav_gunu}/{m.golge.esik_gun}</b> gün ({m.golge.durum.toLocaleLowerCase('tr-TR')}). </>
            : 'Gölge sınav raporu yok. '}
          {m.oz_denetim
            ? (m.oz_denetim.sorunlar.length === 0
                ? 'Öz denetimde sorun yok.'
                : <>Öz denetim: {m.oz_denetim.sorunlar.map(s => `${s.durum === 'FAIL' ? 'ihlal' : 'uyarı'} — ${s.baslik}`).join('; ')}.</>)
            : 'Öz denetim sonucu yok.'}
          {gy?.son && <>
            {' '}Geri yükleme sınaması {tarih(gy.son.gun)}: {gy.son.sonuc === 'GECTI' ? 'geçti' : 'kaldı'}
            {gy.son.tahmin_gunlugu && <> — tahmin günlüğü {fmt(gy.son.tahmin_gunlugu.yedek, 0)} satır</>}
            {gy.son.postgres && <>, veritabanı {gy.son.postgres.tablo} tablo · {fmt(gy.son.postgres.satir, 0)} satır</>}
            {gy.son.sure_sn != null && <> ({gy.son.sure_sn} sn)</>}.
          </>}
          {' '}Özet {new Date(oz.hesaplandi).toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit' })}'de hesaplandı.
        </div>
      </div>
    </div>
  )
}
