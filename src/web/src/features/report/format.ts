import { Unit } from '@contracts/common'
import type { z } from 'zod'
import type { Lang } from '@/lib/i18n'

/** 合約認得的單位（沒有公尺、公分、毫米：單一鏡頭量不準）。 */
export const KNOWN_UNITS: ReadonlySet<string> = new Set(Unit.options)
export const isKnownUnit = (unit: string) => KNOWN_UNITS.has(unit)

/** 沒量到、不適用、單位不認得，一律顯示這個（不顯示 0）。 */
export const DASH = '—'

const round = (v: number, digits: number) => Number(v.toFixed(digits))

/** 每個合約單位一種排版；合約多一個單位時這裡少一鍵，tsc 就會紅。 */
const FORMAT: Record<z.infer<typeof Unit>, (v: number, lang: Lang) => string> = {
  deg: (v) => `${round(v, 1)}°`,
  sec: (v) => `${round(v, 2)} s`,
  deg_per_sec: (v) => `${round(v, 0)}°/s`,
  pct: (v) => `${round(v, 1)}%`,
  pct_of_first_rep: (v, lang) => (lang === 'zh' ? `第 1 下的 ${round(v, 0)}%` : `${round(v, 0)}% of rep 1`),
  torso_len: (v, lang) => (lang === 'zh' ? `軀幹長的 ${round(v, 2)} 倍` : `${round(v, 2)} × torso`),
  count: (v) => `${round(v, 0)}`,
  ratio: (v) => `${round(v, 2)}`,
}

/** 後端給的數字照單位排版；前端不算新數字。值是 null 或單位不認得 → 「—」。 */
export function formatValue(value: number | null | undefined, unit: string, lang: Lang = 'en'): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH
  const fmt = isKnownUnit(unit) ? FORMAT[unit as keyof typeof FORMAT] : undefined
  return fmt ? fmt(value, lang) : DASH
}

/** 秒數標籤：`3.1 s`。 */
export const formatSec = (t: number) => `${t.toFixed(1)} s`
