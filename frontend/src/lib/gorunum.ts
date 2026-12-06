// =============================================================================
// Görünüm düzeyi — Sade / Uzman (06.12.2026)
//
// Ekranlar modelin iç ölçülerini (kalibrasyon, t-değeri, veri kayması, rejim
// kapısı) ilk bakışta gösteriyordu; programı ilk açan kişi "ne yapmalıyım"
// sorusunun cevabını bunların arasında arıyordu. Varsayılan artık SADE: her
// bölüm tek cümleyle cevap verir. Ölçüler silinmedi — "Uzman" görünümünde ve
// Model sayfasında duruyor.
//
// Tek kaynak localStorage; bütün bileşenler aynı anda güncellensin diye
// useSyncExternalStore ile dinleniyor (bir sekmede değişince diğer
// bileşenlerin yeniden çizilmesi için).
// =============================================================================
import { useSyncExternalStore } from 'react'

const ANAHTAR = 'si_uzman'
const dinleyiciler = new Set<() => void>()

export const uzmanMi = (): boolean => localStorage.getItem(ANAHTAR) === '1'

export function uzmanAyarla(acik: boolean): void {
  localStorage.setItem(ANAHTAR, acik ? '1' : '0')
  dinleyiciler.forEach(f => f())
}

function abone(cb: () => void) {
  dinleyiciler.add(cb)
  // Başka sekmede değişirse de yakala
  const depo = (e: StorageEvent) => { if (e.key === ANAHTAR) cb() }
  window.addEventListener('storage', depo)
  return () => { dinleyiciler.delete(cb); window.removeEventListener('storage', depo) }
}

/** [uzman mı, ayarla] */
export function useUzman(): [boolean, (acik: boolean) => void] {
  const deger = useSyncExternalStore(abone, uzmanMi, () => false)
  return [deger, uzmanAyarla]
}
