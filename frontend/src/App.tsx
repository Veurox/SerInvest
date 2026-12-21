// =============================================================================
// SerInvest — Layout (header + navigasyon + ortak veri)
// React Router ile sayfalara bölünmüş yapının kök layout'u.
// Ortak veri (assets/oracle/news/fundamentals/status) <Outlet context> ile geçer.
// =============================================================================
import { useEffect, useState, useCallback, useRef } from 'react'
import { Outlet, useNavigate } from 'react-router-dom'
import { CommandPalette, Icon } from './components/ui'
import type { Command } from './components/ui'
import { MacroTicker, DriftBadge } from './components/finance'
import { WatchlistSidebar } from './components/watchlist/WatchlistSidebar'
import { SymbolDrawer } from './components/watchlist/SymbolDrawer'
import { API, getAdminKey, adminFetch } from './lib/api'
import { fiyatlarBayat } from './lib/tazelik'
import type {
  SystemStatus, PriceData, NewsSignal, OracleAnalysis, FundamentalData,
} from './lib/types'
import { StatusBanner } from './components/common/StatusBanner'
// ── Uygulama kabuğu (ULTRAPLAN Faz 1) ───────────────────────────────────────
import { WorkspaceTabs } from './shell/WorkspaceTabs'
import { RightDock, DockWidget } from './shell/RightDock'
import { StatusBar } from './shell/StatusBar'
import { Logo } from './components/common/Logo'
import { usePiyasa } from './lib/piyasa'
import { useUzman } from './lib/gorunum'
import { useOlcek, otoOlcek, OLCEK_SECENEKLERI } from './lib/olcek'

// ── Outlet Context — sayfalar bu ortak veriyi useOutletContext ile alır ──────
export interface SharedData {
  assets: PriceData[]
  oracle: OracleAnalysis[]
  news: NewsSignal[]
  fundamentals: FundamentalData[]
  sysStatus: SystemStatus | null
  openChart: (symbol: string) => void   // sembolün grafik drawer'ını açar
}

/** Bir troy ons = 31,1035 gram (gram altın hesabı için). */
const ONS_GRAM = 31.1035

// Route sırası — klavye kısayolları (1-8) bu sırayı kullanır.
// Klavye kısayolları (1-8) bu sırayı kullanır — nav sırasıyla hizalı kalmalı.
// Faz F: /oracle, /fundamental, /dip-radar birleşip /tarayici oldu.
// Klavye kısayolları (1-5) üst sekme sırasıyla hizalı — docs/PLAN_ARAYUZ.md §1.
const ROUTES = ['/bugun', '/sembol', '/tarayici', '/portfolio', '/model']

export default function App() {
  const navigate = useNavigate()

  const [assets, setAssets]             = useState<PriceData[]>([])
  const [oracle, setOracle]             = useState<OracleAnalysis[]>([])
  const [news, setNews]                 = useState<NewsSignal[]>([])
  const [fundamentals, setFundamentals] = useState<FundamentalData[]>([])
  const [loading, setLoading]           = useState(true)
  const [startupMsg, setStartupMsg]     = useState('Sistem başlatılıyor...')
  const [lastUpdate, setLastUpdate]     = useState('')
  const [sysStatus, setSysStatus]       = useState<SystemStatus | null>(null)
  const [paletteOpen, setPaletteOpen]   = useState(false)
  const [shortcutsOpen, setShortcutsOpen] = useState(false)   // Faz H1 — "?" listesi
  // Piyasa durumu arka uç takviminden (tatil + arife) — bkz. lib/piyasa.ts
  const piyasa = usePiyasa()
  const [uzman, setUzman] = useUzman()
  const [olcek, olcekAyar, olcekAyarla] = useOlcek()
  const marketOpen = piyasa.islem
  const marketOpenRef = useRef(marketOpen)
  useEffect(() => { marketOpenRef.current = marketOpen }, [marketOpen])
  const seenOracleIds = useRef<Set<string>>(
    new Set(JSON.parse(localStorage.getItem('si_seen_oracle') ?? '[]') as string[])
  )

  // ── Sol izleme listesi paneli + sembol grafik drawer'ı ──────────────────────
  const [sidebarOpen, setSidebarOpen] = useState(() => localStorage.getItem('si_wl_open') !== '0')
  const [chartSymbol, setChartSymbol] = useState<string | null>(null)
  useEffect(() => { localStorage.setItem('si_wl_open', sidebarOpen ? '1' : '0') }, [sidebarOpen])

  // ── Tema (light / dark) ─────────────────────────────────────────────────
  const [theme, setTheme] = useState<'light' | 'dark'>(() =>
    (localStorage.getItem('si_theme') as 'light' | 'dark' | null) ?? 'light'
  )
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
    localStorage.setItem('si_theme', theme)
  }, [theme])
  const toggleTheme = () => setTheme(t => t === 'light' ? 'dark' : 'light')

  // ── Klavye kısayolları ──────────────────────────────────────────────
  // 1-7: sayfa    Ctrl+K: arama    Ctrl+P: command palette
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName?.toLowerCase()
      const isTyping = tag === 'input' || tag === 'textarea' || tag === 'select'

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'p') {
        e.preventDefault()
        setPaletteOpen(p => !p)
        return
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        navigate('/')
        setTimeout(() => {
          document.querySelector<HTMLInputElement>('input[placeholder*="Hisse ara"]')?.focus()
        }, 50)
        return
      }
      if (isTyping) {
        // Esc metin kutusundan çıkar — fare olmadan kutuya kilitlenip kalmamak için
        if (e.key === 'Escape') (e.target as HTMLElement)?.blur()
        return
      }

      // ── Faz H1 ────────────────────────────────────────────────────────────
      // `/` → sayfadaki arama kutusuna odaklan. Terminal alışkanlığı; hangi
      // sayfada olursan ol arama kutusu neredeyse oraya gider.
      if (e.key === '/') {
        const box = document.querySelector<HTMLInputElement>(
          'input[placeholder*="ara" i], input[type="search"]')
        if (box) { e.preventDefault(); box.focus(); box.select(); return }
      }
      // `?` → kısayol listesi
      if (e.key === '?') { e.preventDefault(); setShortcutsOpen(s => !s); return }
      // Esc → açık olan katmanı kapat (kısayol listesi → grafik çekmecesi)
      if (e.key === 'Escape') {
        if (shortcutsOpen) { setShortcutsOpen(false); return }
        if (paletteOpen)   { setPaletteOpen(false); return }
      }

      const num = parseInt(e.key, 10)
      if (!isNaN(num) && num >= 1 && num <= ROUTES.length) {
        e.preventDefault()
        navigate(ROUTES[num - 1])
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
    // shortcutsOpen/paletteOpen bağımlılığa DAHİL: aksi hâlde Esc kapatma dalı
    // eski durumu görür ve açık katmanı kapatmaz.
  }, [navigate, shortcutsOpen, paletteOpen])

  // ── Command Palette komutları ──────────────────────────────────────
  const adminCommand = async (path: string, name: string) => {
    try {
      const r = await fetch(`${API}/admin/oracle/${path}`, {
        method: 'POST',
        headers: { 'X-Admin-Key': getAdminKey() },
      })
      const j = await r.json()
      if (r.ok) alert(`✓ ${name}: ${j.message ?? 'Başlatıldı'}`)
      else      alert(`✗ ${name}: ${j.error ?? 'Hata'}`)
    } catch (e) {
      alert(`Hata: ${e}`)
    }
  }
  const commands: Command[] = [
    // ── Navigasyon ──
    { id: 'nav-overview',    group: 'Navigasyon', icon: <Icon name="overview" size={16} />, label: 'Piyasa Genel',    hint: '1', action: () => navigate('/') },
    // Fırsat Radarı → AI Tavsiye ile birleşti (07/2026: ikisi aynı listeyi üretiyordu)
    { id: 'nav-oracle',      group: 'Navigasyon', icon: <Icon name="sparkle" size={16} />, label: 'AI Tavsiye',       hint: '2',
      keywords: ['fırsat', 'radar', 'sinyal', 'öneri', 'tavsiye'], action: () => navigate('/tarayici') },
    { id: 'nav-portfolio',   group: 'Navigasyon', icon: <Icon name="briefcase" size={16} />, label: 'Portföyüm',        hint: '4', action: () => navigate('/portfolio') },
    { id: 'nav-history',     group: 'Navigasyon', icon: <Icon name="history" size={16} />, label: 'Tahmin Geçmişi',  hint: '5', action: () => navigate('/history') },
    { id: 'nav-news',        group: 'Navigasyon', icon: <Icon name="news" size={16} />, label: 'Haberler',         hint: '6', action: () => navigate('/news') },
    { id: 'nav-fundamental', group: 'Navigasyon', icon: <Icon name="fundamental" size={16} />, label: 'Temel Analiz',     hint: '7', action: () => navigate('/tarayici?g=temel') },
    { id: 'nav-model',       group: 'Navigasyon', icon: <Icon name="mlops" size={16} />, label: 'Model (durum + kontroller)', hint: '8', action: () => navigate('/model') },
    { id: 'nav-model-portfoy', group: 'Navigasyon', icon: <Icon name="bot" size={16} />, label: 'Model Portföyü',  hint: '9',
      keywords: ['model', 'portföy', 'paper', 'otonom', 'sanal'], action: () => navigate('/model-portfoy') },
    { id: 'nav-dip-radar',   group: 'Navigasyon', icon: <Icon name="trending-down" size={16} />, label: 'Dip Fırsat Radarı',
      keywords: ['dip', 'fırsat', 'düşüş', 'alım', 'destek', 'düşen'], action: () => navigate('/dip-radar') },
    { id: 'nav-admin',       group: 'Navigasyon', icon: <Icon name="settings" size={16} />, label: 'Yönetim (eski sayfa)', action: () => navigate('/admin') },
    // ── Aksiyon ──
    { id: 'act-search',      group: 'Aksiyon', icon: <Icon name="search" size={16} />, label: 'Hisse ara', hint: 'Ctrl+K',
      keywords: ['arama', 'search'],
      action: () => { navigate('/'); setTimeout(() => document.querySelector<HTMLInputElement>('input[placeholder*="Hisse ara"]')?.focus(), 50) } },
    // ── Sistem ──
    { id: 'sys-retrain',     group: 'Sistem', icon: <Icon name="refresh" size={16} />, label: 'Modeli yeniden eğit',
      keywords: ['retrain', 'eğitim'],
      action: () => { if (confirm('Model yeniden eğitilsin mi? (1-5dk)')) adminCommand('retrain', 'Retrain') } },
    { id: 'sys-walkforward', group: 'Sistem', icon: <Icon name="trending-up" size={16} />, label: 'Walk-forward backtest başlat',
      keywords: ['backtest', 'wf'],
      action: () => { if (confirm('Walk-forward backtest başlatılsın mı? (15-30dk)')) adminCommand('walkforward', 'Walk-Forward') } },
    { id: 'sys-analyze',     group: 'Sistem', icon: <Icon name="zap" size={16} />, label: 'Anlık analiz döngüsü',
      keywords: ['cycle', 'tarama'],
      action: () => adminCommand('analyze-now', 'Analiz') },
    { id: 'sys-reset',       group: 'Sistem', icon: <Icon name="reset" size={16} />, label: 'Veriyi yenile + terfi sınavı',
      keywords: ['reset', 'sıfırla', 'eğit', 'veri'],
      action: () => { if (confirm('Eğitim verisi baştan indirilsin ve terfi sınavı çalışsın mı? Rakip geçmezse model değişmez.')) adminCommand('reset-model', 'Veri + terfi sınavı') } },
  ]

  // ── Ortak veri fetch ────────────────────────────────────────────────
  /**
   * Fiyat listesi bayat mı? (28.09.2026)
   * Açılışta ekran fiyatı HEMEN istiyor ama taze fiyatın gelmesi ~2 dk
   * sürüyor; sonraki yenileme borsa kapalıyken 5 dk sonraydı. Sonuç: açılışta
   * ~7 dk eski fiyat. Liste bayatken 20 sn'de bir soruluyor; taze fiyat
   * gelince normal aralığa dönülüyor. Servis tamamen durursa 20 sn'de bir
   * sormaya devam eder — yerel ağda yük değil, ve izleme listesi başlığı
   * durumu zaten gösteriyor.
   */
  const fiyatBayatRef = useRef(false)
  const yenilemeAraligi = (acik: boolean) =>
    fiyatBayatRef.current ? 20_000 : acik ? 30_000 : 300_000

  const fetchAll = useCallback(async (): Promise<boolean> => {
    try {
      const [assetsRes, oracleRes, newsRes, statusRes, fundRes] = await Promise.allSettled([
        fetch(`${API}/market/overview`),
        fetch(`${API}/oracle/overview`),
        fetch(`${API}/signals/latest?limit=200`),
        fetch(`${API}/status`),
        fetch(`${API}/fundamental/overview`),
      ])

      let anyOk = false
      if (assetsRes.status === 'fulfilled' && assetsRes.value.ok) {
        const varliklar = await assetsRes.value.json()
        fiyatBayatRef.current = fiyatlarBayat(varliklar)
        setAssets(varliklar)
        setLastUpdate(new Date().toLocaleTimeString('tr-TR'))
        anyOk = true
      }
      if (oracleRes.status === 'fulfilled' && oracleRes.value.ok) {
        setOracle(await oracleRes.value.json()); anyOk = true
      }
      if (newsRes.status === 'fulfilled' && newsRes.value.ok) {
        setNews(await newsRes.value.json()); anyOk = true
      }
      if (statusRes.status === 'fulfilled' && statusRes.value.ok) {
        setSysStatus(await statusRes.value.json()); anyOk = true
      }
      if (fundRes.status === 'fulfilled' && fundRes.value.ok) {
        setFundamentals(await fundRes.value.json()); anyOk = true
      }
      return anyOk
    } catch { return false }
  }, [])

  // Browser bildirimi — yeni BUY oracle gelince tetikle
  const notifyOracle = useCallback((analysis: OracleAnalysis[]) => {
    if (typeof Notification === 'undefined') return
    const newBuys = analysis.filter(a =>
      (a.recommendation.includes('ALIM')) && !seenOracleIds.current.has(a.id)
    )
    if (newBuys.length === 0) return
    newBuys.forEach(a => seenOracleIds.current.add(a.id))
    localStorage.setItem('si_seen_oracle', JSON.stringify([...seenOracleIds.current]))
    if (Notification.permission !== 'granted') return
    newBuys.forEach(a => {
      new Notification(`Aurion — ${a.symbol}`, {
        body: `${a.recommendation} · Güven %${(a.confidence * 100).toFixed(0)}`,
        icon: '/favicon.ico',
        tag: `oracle-${a.id}`,
      })
    })
  }, [])

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | null = null

    const tick = async () => {
      if (cancelled) return
      const open = marketOpenRef.current
      await fetchAll()
      if (!cancelled) timer = setTimeout(tick, yenilemeAraligi(open))
    }

    const start = async () => {
      for (let attempt = 1; attempt <= 20; attempt++) {
        if (cancelled) return
        setStartupMsg(`Servisler başlatılıyor... (${attempt}/20)`)
        const ok = await fetchAll()
        if (ok) break
        if (attempt < 20) await new Promise(r => setTimeout(r, 4000))
      }
      if (!cancelled) {
        setLoading(false)
        timer = setTimeout(tick, yenilemeAraligi(marketOpenRef.current))
      }
    }
    start()
    return () => { cancelled = true; if (timer) clearTimeout(timer) }
  }, [fetchAll])

  // Bildirim — oracle listesi değişince kontrol et
  useEffect(() => { if (oracle.length > 0) notifyOracle(oracle) }, [oracle, notifyOracle])

  const alSayisi = (() => {
    const son = new Map<string, OracleAnalysis>()
    for (const o of oracle) {
      const v = son.get(o.symbol)
      if (!v || (o.analyzedAt ?? '') > (v.analyzedAt ?? '')) son.set(o.symbol, o)
    }
    return [...son.values()].filter(o => o.recommendation.includes('ALIM')).length
  })()

  const shared: SharedData = { assets, oracle, news, fundamentals, sysStatus, openChart: setChartSymbol }

  return (
    // `sade` sınıfı: `.uzman-only` işaretli dipnot ve istatistikler gizlenir
    // (bkz. lib/gorunum.ts). Sayfa sayfa koşul yazmak yerine tek kural.
    <div className={`shell${uzman ? '' : ' sade'}`}>
      <header className="app-header shell__top">
        <Logo />

        {/* Makro ticker — her sayfada sürekli görünür */}
        <div style={{ flex: 1, marginLeft: 'var(--space-5)', overflowX: 'auto' }}>
          <MacroTicker
            items={[
              {
                symbol: 'USDTRY', label: 'USD/TRY', decimals: 2,
                close: assets.find(a => a.symbol === 'USDTRY')?.close ?? null,
                prevClose: assets.find(a => a.symbol === 'USDTRY')?.prevClose ?? null,
              },
              {
                symbol: 'EURTRY', label: 'EUR/TRY', decimals: 2,
                close: assets.find(a => a.symbol === 'EURTRY')?.close ?? null,
                prevClose: assets.find(a => a.symbol === 'EURTRY')?.prevClose ?? null,
              },
              // Gram altın, TL (06.12.2026 kullanıcı isteği): ons ($) × USD/TRY
              // ÷ 31,1035 g. Önceki kapanış da aynı formülle — günlük değişim hem
              // ons fiyatının hem kurun hareketini içerir, TL yatırımcının
              // gördüğü gibi. İkisinden biri yoksa kalem hiç gösterilmez.
              (() => {
                const x = assets.find(a => a.symbol === 'XAUUSD')
                const u = assets.find(a => a.symbol === 'USDTRY')
                const gram = (o?: number | null, k?: number | null) =>
                  o != null && k != null ? (o * k) / ONS_GRAM : null
                return {
                  symbol: 'GRAMALTIN', label: 'Gram Altın', decimals: 2, unit: '₺',
                  close: gram(x?.close, u?.close),
                  prevClose: gram(x?.prevClose, u?.prevClose),
                }
              })(),
              {
                symbol: 'BRENTOIL', label: 'Brent', decimals: 2, unit: '$',
                close: assets.find(a => a.symbol === 'BRENTOIL')?.close ?? null,
                prevClose: assets.find(a => a.symbol === 'BRENTOIL')?.prevClose ?? null,
              },
            ]}
          />
        </div>

        <div className="header-meta">
          {assets.length > 0 && (
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5,
              fontSize: 'var(--text-xs)', fontWeight: 'var(--fw-bold)',
              color: marketOpen ? 'var(--profit)' : 'var(--text-muted)' }}>
              <span style={{ width: 7, height: 7, borderRadius: '50%', flexShrink: 0,
                background: marketOpen ? 'var(--profit)' : 'var(--text-muted)',
                boxShadow: marketOpen ? '0 0 0 2px rgba(34,197,94,.25)' : 'none',
              }} />
              <span title={piyasa.sebep ?? undefined}>
                {marketOpen ? 'Piyasa Açık' : 'Piyasa Kapalı'}
              </span>
            </span>
          )}
          {lastUpdate && <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-muted)' }}>{lastUpdate}</span>}
          {typeof Notification !== 'undefined' && Notification.permission === 'default' && (
            <button
              onClick={() => Notification.requestPermission()}
              title="Yeni BUY sinyalleri için bildirim aç"
              style={{ background: 'var(--accent-bg)', border: '1px solid var(--accent)', color: 'var(--accent)',
                fontSize: 'var(--text-xs)', padding: '2px 8px', borderRadius: 'var(--radius-sm)',
                cursor: 'pointer', fontWeight: 'var(--fw-bold)', whiteSpace: 'nowrap' }}>
              Bildirim Aç
            </button>
          )}
          {/* Model bakım rozeti yalnız Uzman görünümünde: sade görünümde
              "⚠ —" ne olduğu anlaşılmayan bir alarm gibi duruyordu. */}
          {uzman && <DriftBadge apiBase={API} adminFetch={adminFetch} compact />}

          {/* Sade / Uzman (06.12.2026). İzleme listesi ve komut paleti
              düğmeleri buradan kalktı: gezinme çubuğunun sağında aynıları
              zaten var, iki kopya kalabalıktan başka bir şey değildi. */}
          <div className="gorunum-sec" role="group" aria-label="Görünüm düzeyi">
            <button aria-pressed={!uzman} onClick={() => setUzman(false)}
                    title="Sade: her bölüm tek cümleyle cevap verir">Sade</button>
            <button aria-pressed={uzman} onClick={() => setUzman(true)}
                    title="Uzman: modelin ölçüleri, istatistikler ve bakım bilgisi de görünür">Uzman</button>
          </div>
          {/* Arayüz boyutu (07.12.2026): Otomatik monitöre göre büyütür —
              Full HD %100, 2K %120, 4K %150 (lib/olcek.ts). */}
          <select className="olcek-sec" aria-label="Arayüz boyutu"
                  value={olcekAyar === 'oto' ? 'oto' : String(olcekAyar)}
                  onChange={e => olcekAyarla(e.target.value === 'oto' ? 'oto' : Number(e.target.value))}
                  title={`Arayüz boyutu: şu an %${Math.round(olcek * 100)}. Otomatik, monitörün çözünürlüğüne göre büyütür (Full HD %100, 2K %120).`}>
            <option value="oto">Aa Otomatik · %{Math.round((olcekAyar === 'oto' ? olcek : otoOlcek()) * 100)}</option>
            {OLCEK_SECENEKLERI.map(o => (
              <option key={o} value={String(o)}>Aa %{Math.round(o * 100)}</option>
            ))}
          </select>
          <button
            onClick={toggleTheme}
            title={theme === 'light' ? 'Karanlık temaya geç' : 'Aydınlık temaya geç'}
            aria-label="Tema değiştir"
            style={{
              background: 'var(--bg-surface-2)', border: '1px solid var(--border-strong)',
              color: 'var(--text-secondary)', width: '32px', height: '28px',
              borderRadius: 'var(--radius-sm)', cursor: 'pointer',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              fontSize: '14px', lineHeight: 1, padding: 0,
              transition: 'background var(--transition-fast), color var(--transition-fast)',
            }}
          >
            <Icon name={theme === 'light' ? 'moon' : 'sun'} size={15} />
          </button>
        </div>
      </header>

      {/* Kısayol listesi (Faz H1) — "?" ile açılır, Esc veya tıklama ile kapanır.
          Kısayolları keşfedilebilir yapmak şart: yazılı olmayan kısayol yok
          sayılır. */}
      {shortcutsOpen && (
        <div className="sc-overlay" onClick={() => setShortcutsOpen(false)}>
          <div className="sc-box" onClick={e => e.stopPropagation()}>
            <div className="sc-box__head">
              Klavye kısayolları
              <button onClick={() => setShortcutsOpen(false)} aria-label="Kapat">×</button>
            </div>
            {[
              { g: 'Genel', items: [
                ['/', 'Sayfadaki arama kutusuna git'],
                ['?', 'Bu listeyi aç / kapat'],
                ['Esc', 'Açık katmanı kapat · metin kutusundan çık'],
                ['Ctrl+P', 'Komut paleti'],
                ['Ctrl+K', 'Hisse ara'],
                ['1 – 9', 'Sayfalar arasında geçiş'],
              ]},
              { g: 'Çoklu Grafik', items: [
                ['1 – 8', 'Kaç grafik gösterilsin'],
                ['C', 'Mum ↔ çizgi'],
                ['← →', 'Hücreler arasında gez'],
                ['Enter', 'Seçili hücrenin detayını aç'],
              ]},
            ].map(sec => (
              <div key={sec.g} className="sc-sec">
                <div className="sc-sec__title">{sec.g}</div>
                {sec.items.map(([k, d]) => (
                  <div key={k} className="sc-row">
                    <kbd>{k}</kbd><span>{d}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Command Palette — global */}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        commands={commands}
      />

      <div className="shell__body app-body">
        {/* Orta sütun: sekmeler sabit, yalnız içerik kayar.
            Sol ikon şeridi 17.08.2026'da kaldırıldı: 4 ikonu üst sekmelerin
            birebir kopyasıydı, 3 çizim aracı devre dışıydı. İşlevsel iki
            düğmesi (palet, sağ panel) gezinme çubuğunun sağ ucuna taşındı. */}
        <div className="shell__center">
          <WorkspaceTabs
            badges={{
              // "Model önerileri" rozeti ÖNERİ sayısıdır (son analizi AL olan
              // sembol), analiz sayısı değil — 0 öneri varken "50" yazıyordu.
              oracle: alSayisi, news: news.length, fundamentals: fundamentals.length,
            }}
            dockOpen={sidebarOpen}
            onToggleDock={() => setSidebarOpen(o => !o)}
            onOpenPalette={() => setPaletteOpen(true)}
          />

          <main className="main shell__main">
            {loading && (
              <div className="loading"><div className="spinner" /><span>{startupMsg}</span></div>
            )}

            {!loading && (
              <>
                <StatusBanner
                  status={sysStatus}
                  assetsReady={assets.length > 0}
                  oracleReady={oracle.length > 0}
                  newsReady={news.length > 0}
                />
                {/* Aktif route içeriği — ortak veri context ile geçer */}
                <Outlet context={shared} />
              </>
            )}
          </main>
        </div>

        {/* Sağ panel yığını — Faz 2'de ML ve Haberler widget'ları eklenecek */}
        {sidebarOpen && (
          <RightDock>
            <DockWidget id="watchlist" title="İzleme Listesi" flush>
              <WatchlistSidebar
                assets={assets}
                onSelect={setChartSymbol}
                activeSymbol={chartSymbol}
                onCollapse={() => setSidebarOpen(false)}
                embedded
              />
            </DockWidget>
          </RightDock>
        )}
      </div>

      <StatusBar
        piyasa={piyasa}
        status={sysStatus}
        assetCount={assets.length}
        oracleCount={oracle.length}
        newsCount={news.length}
        lastUpdate={lastUpdate}
      />

      {/* Sembol grafik + değerler drawer'ı */}
      {chartSymbol && (
        <SymbolDrawer
          symbol={chartSymbol}
          asset={assets.find(a => a.symbol === chartSymbol)}
          oracle={oracle.find(o => o.symbol === chartSymbol)}
          availableSymbols={assets.filter(a => a.assetType !== 'GLOBAL').map(a => a.symbol).sort()}
          apiBase={API}
          onClose={() => setChartSymbol(null)}
        />
      )}
    </div>
  )
}
