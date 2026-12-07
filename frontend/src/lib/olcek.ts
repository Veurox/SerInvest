// =============================================================================
// Ekran ölçeği — monitöre göre otomatik büyütme (07.12.2026)
//
// Arayüz piksel cinsinden çizildi (satır içi stiller dahil). 24" Full HD
// (~92 PPI) ekranda doğru duruyor; 27" 2K (~109 PPI) ekranda aynı piksel
// fiziksel olarak ~%16 küçük → "küçük kalıyor". Tarayıcı monitörün fiziksel
// boyutunu bilmez, ama yaygın monitörlerde PPI ekranın KISA kenarının piksel
// sayısıyla birlikte artar: 1080 → 24", 1440 → 27" ya da 34" geniş,
// 2160 → 27–32" 4K. Ölçek oradan: 1080 → %100, 1440 → %120, 2160 → %150.
// Windows ölçeklemesi (ör. 4K'da %150) screen.* değerlerini zaten küçülttüğü
// için çift büyütme olmaz.
//
// Uygulama: kökte CSS `zoom` (Chrome/Edge; Firefox 126+). Yan etkileri:
//   • vh/vw birimleri de büyüyor → 100vh ekrandan taşar. Telafi: vh() ve
//     CSS'te calc(100vh / var(--olcek, 1)).
//   • lightweight-charts fare konumunu görsel pikselle, boyunu kendi
//     pikseliyle ölçüyor → artı imleci fareden kayıyordu (ölçüldü). Grafik
//     kutusu zoom'dan muaf tutulur, yazısı ayrıca büyütülür (PriceChart).
//   • getBoundingClientRect / clientX görsel piksel döndürür; fixed konumlu
//     balonlar ve sürükleme farkları ölçeğe bölünür (olcekNe()).
// Pencere darsa otomatik büyütme yapılmaz: büyütmeden sonra en az 1280 piksel
// genişlik kalmalı, yoksa sayfalar sıkışır.
// =============================================================================
import { useSyncExternalStore } from 'react'

const ANAHTAR = 'si_olcek'
const EN_AZ_GENISLIK = 1280
const AZAMI = 1.5
/** Elle seçilebilen ölçekler (Otomatik'in yanında). */
export const OLCEK_SECENEKLERI = [0.9, 1, 1.1, 1.2, 1.35, 1.5] as const

export type OlcekAyari = 'oto' | number

let uygulanan = 1
const dinleyiciler = new Set<() => void>()
const yay = () => dinleyiciler.forEach(f => f())

export function ayarOku(): OlcekAyari {
  const v = localStorage.getItem(ANAHTAR)
  const n = v == null ? NaN : Number(v)
  return Number.isFinite(n) && n >= 0.5 && n <= 2 ? n : 'oto'
}

/** Bu monitör ve pencere için otomatik ölçek (0,05 adımlı). */
export function otoOlcek(): number {
  const kisa = Math.min(window.screen?.width || 0, window.screen?.height || 0)
  if (!kisa) return 1
  const ham = 1 + (Math.max(0, kisa - 1080) / 1080) * 0.55
  const pencereSiniri = Math.max(1, window.innerWidth / EN_AZ_GENISLIK)
  return Math.round(Math.min(ham, AZAMI, pencereSiniri) * 20) / 20
}

/** Şu an uygulanan ölçek — görsel pikseli sayfa pikseline çevirmek için böl. */
export const olcekNe = (): number => uygulanan

export function olcekUygula(): void {
  const a = ayarOku()
  const z = a === 'oto' ? otoOlcek() : a
  const kok = document.documentElement
  kok.style.zoom = z === 1 ? '' : String(z)
  kok.style.setProperty('--olcek', String(z))
  if (z !== uygulanan) { uygulanan = z; yay() }
}

export function olcekAyarla(a: OlcekAyari): void {
  if (a === 'oto') localStorage.removeItem(ANAHTAR)
  else localStorage.setItem(ANAHTAR, String(a))
  olcekUygula()
  yay()
}

/** Uygulama açılırken bir kez: ilk çizimden ÖNCE (titreme olmasın). */
export function olcekBaslat(): void {
  olcekUygula()
  let bekle: number | undefined
  const tetik = () => { window.clearTimeout(bekle); bekle = window.setTimeout(olcekUygula, 150) }
  window.addEventListener('resize', tetik)
  // Pencere başka monitöre taşınınca: Chrome screen 'change' olayı, yoksa
  // pencereye dönüldüğünde yeniden bak.
  ;(window.screen as unknown as EventTarget | undefined)?.addEventListener?.('change', tetik)
  window.addEventListener('focus', tetik)
  window.addEventListener('storage', e => { if (e.key === ANAHTAR) olcekUygula() })
}

function abone(cb: () => void) {
  dinleyiciler.add(cb)
  return () => { dinleyiciler.delete(cb) }
}
const ayarAnahtari = () => localStorage.getItem(ANAHTAR) ?? 'oto'

/** [uygulanan ölçek, ayar, ayarla] */
export function useOlcek(): [number, OlcekAyari, (a: OlcekAyari) => void] {
  const etkin = useSyncExternalStore(abone, olcekNe, () => 1)
  useSyncExternalStore(abone, ayarAnahtari, () => 'oto')
  return [etkin, ayarOku(), olcekAyarla]
}

/** vh birimi ölçek telafili: zoom altında 100vh ekrandan taşar.
 *  vh(100) → "calc(100vh / var(--olcek, 1))"; eksi piksel çıkarılır. */
export const vh = (n: number, eksi = 0): string =>
  eksi ? `calc(${n}vh / var(--olcek, 1) - ${eksi}px)` : `calc(${n}vh / var(--olcek, 1))`
