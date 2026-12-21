// =============================================================================
// Borsa haberlerinin tonu — hesap SUNUCUDA (core-api GET /signals/tone).
//
// Eskiden burada hesaplanıyordu ve piyasa yorumu (Python) aynı şeyi 24 saatlik
// pencereyle ikinci kez hesaplıyordu: iki ekran iki farklı sayı. Formül artık
// tek yerde; burası yalnız taşıyıcı.
// =============================================================================

export interface HaberTonu {
  hours: number
  /** 0-100, 50 = olumlu ve olumsuz eşit. Yeterli haber yoksa null. */
  puan: number | null
  etiket: string
  toplam: number
  olumlu: number
  olumsuz: number
  yansiz: number
}

/** "23 haber: 9 olumlu, 4 olumsuz, 10 yansız" */
export const tonSayimi = (t: HaberTonu) =>
  `${t.toplam} haber: ${t.olumlu} olumlu, ${t.olumsuz} olumsuz, ${t.yansiz} yansız`
