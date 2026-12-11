import { describe, expect, it } from 'vitest'
import { WeeklyStats } from '@contracts/weekly_stats'
import { fmt, hasTraining, rankErrors, ruleLabel, trendIndexes, weekLabel, type Week } from './stats'

const fixtures = import.meta.glob<unknown>('../../../../../contracts/fixtures/weekly_stats/*.json', {
  eager: true,
  import: 'default',
})
const weeks = WeeklyStats.parse(fixtures['../../../../../contracts/fixtures/weekly_stats/demo_novice.json']).weeks

const week = (week_start: string, extra: Partial<Week> = {}): Week => ({
  week_start,
  sessions: 1,
  sets: 1,
  reps: 8,
  top_errors: [],
  metrics: { tempo_eccentric_sec: null, lr_diff_deg: null },
  ...extra,
})

describe('weekLabel', () => {
  it('照字串切，不受時區影響', () => {
    expect(weekLabel('2026-11-16')).toBe('11/16')
    expect(weekLabel('2027-01-04')).toBe('1/4')
  })
})

describe('hasTraining', () => {
  it('空陣列、每週都是 0 都算沒有訓練', () => {
    expect(hasTraining([])).toBe(false)
    expect(hasTraining([week('2026-11-16', { sessions: 0, sets: 0, reps: 0 })])).toBe(false)
    expect(hasTraining(weeks)).toBe(true)
  })
})

describe('rankErrors', () => {
  it('範例檔：每週的前幾名加總，多到少', () => {
    expect(rankErrors(weeks)).toEqual([
      { rule_id: 'upper_arm_swing', count: 6 },
      { rule_id: 'trunk_swing', count: 3 },
    ])
  })

  it('次數一樣照 rule_id 排；沒有錯誤回空陣列', () => {
    const w = [
      week('2026-11-16', { top_errors: [{ rule_id: 'b_rule', count: 2 }] }),
      week('2026-11-23', { top_errors: [{ rule_id: 'a_rule', count: 2 }] }),
    ]
    expect(rankErrors(w).map((e) => e.rule_id)).toEqual(['a_rule', 'b_rule'])
    expect(rankErrors([week('2026-11-16')])).toEqual([])
  })
})

describe('trendIndexes', () => {
  it('跳過沒有值的週，把有值的連起來', () => {
    expect(trendIndexes(weeks.map((w) => w.metrics.tempo_eccentric_sec))).toEqual([0, 2, 3])
  })

  it('有值的不到兩週就不畫線', () => {
    expect(trendIndexes([0.8])).toEqual([])
    expect(trendIndexes([null, 0.8, null])).toEqual([])
    expect(trendIndexes([])).toEqual([])
  })
})

describe('fmt、ruleLabel', () => {
  it('最多一位小數；null 照實回 null', () => {
    expect(fmt(0.7)).toBe('0.7')
    expect(fmt(8.0)).toBe('8')
    expect(fmt(1.04)).toBe('1')
    expect(fmt(null)).toBeNull()
  })

  it('規則 id 的底線換成空白', () => {
    expect(ruleLabel('upper_arm_swing')).toBe('upper arm swing')
  })
})
