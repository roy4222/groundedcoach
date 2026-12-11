import type { z } from 'zod'
import type { WeeklyStats } from '@contracts/weekly_stats'

/**
 * 每週分析頁的純函式（不碰 React）。資料照 C1c 的 WeeklyStats：weeks 舊到新、週一開始。
 * 這裡只整理要畫的東西，不重算統計（統計是後端 D5b1 的事）。
 */
export type Weekly = z.output<typeof WeeklyStats>
export type Week = Weekly['weeks'][number]

/** '2026-11-16' → '11/16'。直接切字串，不經 Date，免得時區讓日期差一天。 */
export function weekLabel(weekStart: string): string {
  const [, m, d] = weekStart.split('-')
  return `${Number(m)}/${Number(d)}`
}

/** 有沒有任何一次訓練；沒有就顯示空狀態（weeks 是空陣列，或每週都是 0）。 */
export function hasTraining(weeks: Week[]): boolean {
  return weeks.some((w) => w.sessions > 0)
}

export type RankedError = { rule_id: string; count: number }

/**
 * 最常見錯誤：把每週的前 3 名同一條規則的次數加起來，多到少；次數一樣照 rule_id 排（每次結果都一樣）。
 * 後端每週只給前 3 名，所以這是「這幾週前幾名的合計」，不是全部錯誤的總數。
 */
export function rankErrors(weeks: Week[]): RankedError[] {
  const total = new Map<string, number>()
  for (const w of weeks) for (const e of w.top_errors) total.set(e.rule_id, (total.get(e.rule_id) ?? 0) + e.count)
  return [...total]
    .map(([rule_id, count]) => ({ rule_id, count }))
    .sort((a, b) => b.count - a.count || a.rule_id.localeCompare(b.rule_id))
}

/** 'upper_arm_swing' → 'upper arm swing'（還沒有規則名稱表，先把 id 讀得出來）。 */
export function ruleLabel(ruleId: string): string {
  return ruleId.replaceAll('_', ' ')
}

/** 顯示數值：最多一位小數，去掉多餘的 0（0.70 → 0.7、8.0 → 8）；沒有值回 null。 */
export function fmt(value: number | null): string | null {
  if (value === null) return null
  return String(Math.round(value * 10) / 10)
}

/** 折線要連的點：有值的週照順序連起來；有值的不到兩週就不畫線（回空陣列）。 */
export function trendIndexes(values: (number | null)[]): number[] {
  const idx = values.flatMap((v, i) => (v === null ? [] : [i]))
  return idx.length >= 2 ? idx : []
}
