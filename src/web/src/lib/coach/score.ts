/**
 * 分數（ROY-781／782，12/13 Boss 定案）：每一下滿分 100，錯一項扣 5 分；整組取每一下的平均。
 * - 看不清楚的項目不扣分；一下裡每項都看不清楚，這一下不算進平均（回 null）。
 * - 做對的那一下是 100，會把平均拉回來（Boss 說的「做對要加回來」）。
 * - 即時頁用前端規則的結果算；總結頁用查核後的結果算。算法同一套，兩邊才對得起來。
 */
export type ItemOutcome = 'ok' | 'fix' | 'unknown'

export const PER_ITEM_PENALTY = 5

export function repScore(items: readonly ItemOutcome[]): number | null {
  const judged = items.filter((o) => o !== 'unknown')
  if (judged.length === 0) return null
  const fixes = judged.filter((o) => o === 'fix').length
  return Math.max(0, 100 - PER_ITEM_PENALTY * fixes)
}

export function setScore(reps: readonly (number | null)[]): number | null {
  const scored = reps.filter((x): x is number => x != null)
  if (scored.length === 0) return null
  return Math.round(scored.reduce((a, b) => a + b, 0) / scored.length)
}
