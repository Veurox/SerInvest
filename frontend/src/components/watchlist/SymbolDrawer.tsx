// =============================================================================
// SerInvest — Sembol Drawer
// İzleme listesinde bir sembole tıklayınca açılır: büyük grafik (ChartPanel) +
// teknik göstergeler + (varsa) AI tavsiyesi.
// =============================================================================
import { useEffect } from 'react'
import { ChartPanel, TechnicalSummary } from '../finance'
import { CompanyLogo } from '../common/CompanyLogo'
import { TerimTip } from '../ui/TerimTip'
import { fmt, recColor, yuzde } from '../../lib/format'
import { COMPANY_NAMES } from '../../lib/companies'
import { gunlukDegisim } from '../../lib/degisim'
import type { PriceData, OracleAnalysis } from '../../lib/types'

const fmtVol = (v: number | null): string => {
  if (v == null) return '—'
  if (v >= 1e9) return `${(v / 1e9).toLocaleString('tr-TR', { maximumFractionDigits: 2 })}B`
  if (v >= 1e6) return `${(v / 1e6).toLocaleString('tr-TR', { maximumFractionDigits: 2 })}M`
  if (v >= 1e3) return `${(v / 1e3).toLocaleString('tr-TR', { maximumFractionDigits: 1 })}K`
  return v.toLocaleString('tr-TR', { maximumFractionDigits: 0 })
}

function Val({ k, v, color }: { k: string; v: React.ReactNode; color?: string }) {
  return (
    <div className="sym-val">
      {/* Etiket, sözlükte karşılığı varsa ipucu tetikler; yoksa düz metin. */}
      <div className="k"><TerimTip ad={k} /></div>
      <div className="v" style={{ color: color ?? 'var(--text-primary)' }}>{v}</div>
    </div>
  )
}

export function SymbolDrawer({
  symbol, asset, oracle, availableSymbols, apiBase, onClose,
}: {
  symbol: string
  asset: PriceData | undefined
  oracle: OracleAnalysis | undefined
  availableSymbols: string[]
  apiBase: string
  onClose: () => void
}) {
  // ESC ile kapat
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  const dec = asset?.assetType === 'FOREX' ? 4 : 2
  const degisim = gunlukDegisim(asset)
  const change = degisim?.fark ?? null
  const changePct = degisim ? degisim.oran * 100 : null
  const chgColor = changePct == null ? 'var(--text-muted)' : changePct >= 0 ? 'var(--profit)' : 'var(--loss)'
  const company = COMPANY_NAMES[symbol]

  const rsiColor = asset?.rsi == null ? 'var(--text-muted)' : asset.rsi > 70 ? 'var(--loss)' : asset.rsi < 30 ? 'var(--profit)' : 'var(--text-primary)'

  return (
    <div className="sym-drawer-overlay" onClick={onClose}>
      <div className="sym-drawer" onClick={e => e.stopPropagation()}>
        {/* Başlık */}
        <div className="sym-drawer-head">
          <div className="sym-drawer-title">
            <CompanyLogo symbol={symbol} size={40} />
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
                <span style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--fw-black)' }}>{symbol}</span>
                <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-muted)', padding: '1px 7px',
                  borderRadius: 'var(--radius-full)', background: 'var(--bg-surface-2)' }}>{asset?.assetType ?? '—'}</span>
              </div>
              {company && <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-muted)', marginTop: 2 }}>{company}</div>}
            </div>
          </div>
          <button onClick={onClose} className="ico-btn" style={{
            background: 'var(--bg-surface-2)', border: '1px solid var(--border-default)',
            color: 'var(--text-muted)', width: 30, height: 30, borderRadius: 'var(--radius-sm)',
            cursor: 'pointer', fontSize: 16, lineHeight: 1,
          }} title="Kapat (Esc)">×</button>
        </div>

        {/* Fiyat + değişim */}
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 'var(--space-3)' }}>
          <span className="sym-drawer-px">{fmt(asset?.close ?? null, dec)}</span>
          {changePct != null && (
            <span style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--fw-bold)', color: chgColor, fontVariantNumeric: 'tabular-nums' }}>
              {changePct >= 0 ? '▲ +' : '▼ '}{fmt(change, dec)} ({yuzde(changePct, 2, true)})
            </span>
          )}
        </div>

        {/* AI tavsiyesi (varsa). Hedef/stop/R:R yalnız ALIM'da gösterilir —
            Sembol sayfasıyla aynı kural: NÖTR bir analizin hedefi bir çağrı
            değildir, göstermek "al" deniyormuş izlenimi verir (18.10.2026). */}
        {oracle && (() => {
          const c = recColor(oracle.recommendation)
          const alim = oracle.recommendation.includes('ALIM')
          return (
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', marginTop: 'var(--space-3)',
              padding: 'var(--space-2) var(--space-3)', background: c.bg, border: `1px solid ${c.border}`,
              borderRadius: 'var(--radius-sm)', flexWrap: 'wrap' }}>
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-muted)', fontWeight: 'var(--fw-bold)' }}>AI</span>
              <span style={{ fontWeight: 'var(--fw-bold)', color: c.color }}>
                <TerimTip ad="AI Kararı">{oracle.recommendation}</TerimTip>
              </span>
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>
                <TerimTip ad="Güven">güven</TerimTip> {yuzde(oracle.confidence * 100, 0)}
              </span>
              {alim && oracle.shortTermTarget != null && <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-muted)' }}><TerimTip ad="Hedef" /> {fmt(oracle.shortTermTarget, dec)}</span>}
              {alim && oracle.shortTermStop != null && <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-muted)' }}><TerimTip ad="Stop" /> {fmt(oracle.shortTermStop, dec)}</span>}
              {alim && oracle.riskRewardRatio != null && <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-muted)' }}><TerimTip ad="R:R" /> {fmt(oracle.riskRewardRatio, 2)}</span>}
            </div>
          )
        })()}

        {/* Grafik */}
        <ChartPanel symbol={symbol} apiBase={apiBase} decimals={dec} availableSymbols={availableSymbols} />

        {/* Teknik özet */}
        <TechnicalSummary asset={asset} />

        {/* Teknik değerler */}
        <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-muted)', textTransform: 'uppercase',
          letterSpacing: '0.05em', fontWeight: 'var(--fw-bold)', marginTop: 'var(--space-5)', marginBottom: 'var(--space-2)' }}>
          Teknik Göstergeler
        </div>
        <div className="sym-vals">
          <Val k="Önceki Kapanış" v={fmt(asset?.prevClose ?? null, dec)} />
          <Val k="Açılış" v={fmt(asset?.open ?? null, dec)} />
          <Val k="Gün Yüksek" v={fmt(asset?.high ?? null, dec)} />
          <Val k="Gün Düşük" v={fmt(asset?.low ?? null, dec)} />
          <Val k="Hacim" v={fmtVol(asset?.volume ?? null)} />
          <Val k="RSI (14)" v={asset?.rsi != null ? fmt(asset.rsi, 1) : '—'} color={rsiColor} />
          <Val k="MACD Hist" v={asset?.macdHistogram != null ? fmt(asset.macdHistogram, 3) : '—'}
            color={asset?.macdHistogram == null ? undefined : asset.macdHistogram >= 0 ? 'var(--profit)' : 'var(--loss)'} />
          <Val k="EMA 20" v={fmt(asset?.ema20 ?? null, dec)} />
          <Val k="EMA 50" v={fmt(asset?.ema50 ?? null, dec)} />
          <Val k="EMA 200" v={fmt(asset?.ema200 ?? null, dec)}
            color={asset?.close != null && asset?.ema200 != null ? (asset.close > asset.ema200 ? 'var(--profit)' : 'var(--loss)') : undefined} />
          <Val k="BB Üst" v={fmt(asset?.bbUpper ?? null, dec)} />
          <Val k="BB Alt" v={fmt(asset?.bbLower ?? null, dec)} />
        </div>
      </div>
    </div>
  )
}
