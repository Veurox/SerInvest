// =============================================================================
// SerInvest — bir sembolün grafik barları (/market/{sembol}/chart?tf=…)
//
// NEDEN ORTAK (18.10.2026)
// Çoklu grafik hücresi (ChartTile) ve fiyat-bariyer grafiği (PriceBarriers)
// aynı isteği aynı biçimde yapıyor, ikisi de efektin içinde "yükleniyor"
// durumunu elle sıfırlıyordu. Artık sonuç hangi istekten geldiğini (anahtar)
// taşır; yükleniyor/hata ondan TÜRETİLİR. Yeni sembol ya da aralık yüklenirken
// önceki grafik ekranda kalır — eskiden de öyleydi; hata ise yalnız güncel
// isteğe aittir.
// =============================================================================
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { API } from './api'
import type { Bar } from './bars'

interface Cevap {
  symbol?: string; points?: Bar[]; error?: string
  change_pct?: number | null; base?: number | null
  base_date?: string | null; short_history?: boolean
}

/**
 * Dönem değişimi ARKA UÇTAN gelir (21.12.2026). Eskiden her grafik kendi ilk
 * barından hesaplıyordu; günün ilk barı açılıştır, gece boşluğu kayboluyordu:
 * tabandan açılan ASTOR "1 gün %0,00" görünüyordu (gerçek -%9,99).
 */
export interface DonemDegisimi {
  /** Yüzde (-9.99); taban bilinmiyorsa null. */
  yuzde: number | null
  /** Değişimin ölçüldüğü fiyat ve günü. */
  taban: number | null
  tabanGun: string | null
  /** Sembolün geçmişi seçilen dönemden kısa — taban ilk işlem günü. */
  kisaGecmis: boolean
}
const DEGISIM_YOK: DonemDegisimi = { yuzde: null, taban: null, tabanGun: null, kisaGecmis: false }

export interface GrafikVerisi {
  bars: Bar[]
  degisim: DonemDegisimi
  yukleniyor: boolean
  hata: string | null
}

const BOS: Bar[] = []

/**
 * @param onYuklendi  veri geldiğinde bir kez çağrılır (ör. üst bileşene barları
 *                    bildirmek için). Kimliği değişse de istek yinelenmez.
 */
export function useGrafikVerisi(sembol: string, tf: string,
                                onYuklendi?: (bars: Bar[]) => void): GrafikVerisi {
  const anahtar = `${sembol}:${tf}`
  const [sonuc, setSonuc] = useState<{ anahtar: string; bars: Bar[]; degisim: DonemDegisimi; hata: string | null } | null>(null)
  const cb = useRef(onYuklendi)
  useLayoutEffect(() => { cb.current = onYuklendi })

  useEffect(() => {
    let dur = false
    fetch(`${API}/market/${encodeURIComponent(sembol)}/chart?tf=${tf}`)
      .then(r => r.json())
      .then((j: Cevap) => {
        if (dur) return
        if (j.error || !j.points?.length) {
          setSonuc({ anahtar, bars: BOS, degisim: DEGISIM_YOK, hata: j.error || 'veri yok' })
        } else {
          setSonuc({ anahtar, bars: j.points, hata: null, degisim: {
            yuzde: j.change_pct ?? null, taban: j.base ?? null,
            tabanGun: j.base_date ?? null, kisaGecmis: !!j.short_history } })
          cb.current?.(j.points)
        }
      })
      .catch(e => { if (!dur) setSonuc({ anahtar, bars: BOS, degisim: DEGISIM_YOK, hata: String(e) }) })
    return () => { dur = true }
  }, [anahtar, sembol, tf])

  const guncel = sonuc?.anahtar === anahtar ? sonuc : null
  return {
    bars: guncel ? guncel.bars : (sonuc?.bars ?? BOS),
    degisim: guncel ? guncel.degisim : (sonuc?.degisim ?? DEGISIM_YOK),
    yukleniyor: guncel == null,
    hata: guncel?.hata ?? null,
  }
}
