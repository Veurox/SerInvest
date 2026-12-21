// =============================================================================
// SerInvest — Günlük değişim · TEK KAYNAK (21.12.2026)
// -----------------------------------------------------------------------------
// Günlük değişim ÖNCEKİ KAPANIŞA göredir; aracı kurumların ve borsanın gösterdiği
// sayı budur. Önceden yedi ayrı yerde (kapanış − AÇILIŞ) yazılmıştı: gece boşluğu
// yok sayılıyordu. Tabandan açılıp orada kalan ASTOR (-%9,99) ekranda %0,00'dı.
//
// Önceki kapanış yoksa sonuç null'dır ve ekranda "—" görünür. Açılışa DÜŞÜLMEZ:
// yanlış sayı, eksik sayıdan kötüdür.
// =============================================================================
interface Fiyatli { close: number | null; prevClose?: number | null }

/** Önceki kapanışa göre değişim: `fark` fiyat biriminde, `oran` 0–1. */
export function gunlukDegisim(a: Fiyatli | null | undefined): { fark: number; oran: number } | null {
  if (a?.close == null || a.prevClose == null || a.prevClose <= 0) return null
  const fark = a.close - a.prevClose
  return { fark, oran: fark / a.prevClose }
}

/** Önceki kapanışa göre değişim, YÜZDE biriminde (-9.99) — `yuzde()` ile yazılır. */
export const yuzdeDegisim = (a: Fiyatli | null | undefined): number | null => {
  const d = gunlukDegisim(a)
  return d ? d.oran * 100 : null
}

/** Kaç hisse artıda — önceki kapanışı bilinmeyenler sayıma girmez. */
export function genislikSay(varliklar: (Fiyatli & { assetType: string })[]): { artida: number; toplam: number } {
  const d = varliklar.filter(a => a.assetType === 'BIST').map(gunlukDegisim).filter(x => x != null)
  return { artida: d.filter(x => x.fark > 0).length, toplam: d.length }
}
