import { describe, expect, it } from 'vitest'
import { EXERCISES } from '@/lib/live/exercises'
import type { Outcome, Rep } from '@/lib/live/types'
import { liveRepScore, liveSetScore } from './score'

/** 彎舉的一下（5 項）：前 fix 項要改、接著 unknown 項看不到，其餘通過。 */
function rep(fix: number, unknown = 0): Pick<Rep, 'checks'> {
  return {
    checks: EXERCISES.bicep_curl.checks.map((spec, i) => {
      const outcome: Outcome = i < fix ? 'fix' : i < fix + unknown ? 'unknown' : 'ok'
      return { ...spec, value: outcome === 'unknown' ? null : 1, outcome }
    }),
  }
}

describe('即時頁分數：每一下 100、錯一項扣 5，整組取平均（12/13 Boss 定案）', () => {
  it('全對 100；錯 1 項 95；錯 2 項 90', () => {
    expect(liveRepScore(rep(0))).toBe(100)
    expect(liveRepScore(rep(1))).toBe(95)
    expect(liveRepScore(rep(2))).toBe(90)
  })
  it('看不清楚的項不扣分；每項都看不清楚的那一下是 null', () => {
    expect(liveRepScore(rep(1, 2))).toBe(95)
    expect(liveRepScore(rep(0, 5))).toBeNull()
  })
  it('先錯後對：平均會回升', () => {
    const reps = [rep(2), rep(1)]
    expect(liveSetScore(reps)).toBe(93) // (90 + 95) / 2 = 92.5 → 93
    expect(liveSetScore([...reps, rep(0)])).toBe(95) // (90 + 95 + 100) / 3
    expect(liveSetScore([...reps, rep(0), rep(0)])).toBe(96) // 96.25
  })
  it('看不清楚的那一下不計入平均；還沒有算得出分數的下是 null', () => {
    expect(liveSetScore([rep(2), rep(0, 5)])).toBe(90)
    expect(liveSetScore([rep(0, 5)])).toBeNull()
    expect(liveSetScore([])).toBeNull()
  })
})
