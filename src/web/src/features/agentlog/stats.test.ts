import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { McpCalls } from '@contracts/mcp_calls'
import { findMissing } from '@/lib/i18n'
import strings from './strings'
import { FLOW, SIDE, flowCounts, isFailed, judgeFor, median, nsStats, summary, timeline, type Data } from './stats'

/** 合約範例＝12/13 21:40 真後端跑的一組（19 次 MCP、8 次 Judge、0 次失敗）。 */
const fixture: Data = McpCalls.parse(
  JSON.parse(readFileSync(new URL('../../../../../contracts/fixtures/mcp_calls/done.json', import.meta.url), 'utf8')),
)

describe('Agent 流程紀錄的統計（ROY-787）', () => {
  it('流程圖每一格的次數加起來＝稽核裡這一組的列數', () => {
    const counts = flowCounts(fixture)
    const sum = [...FLOW, ...SIDE].reduce((n, ns) => n + counts[ns], 0)
    expect(sum).toBe(fixture.calls.length)
    expect(sum).toBe(19)
    expect(counts).toMatchObject({ vision: 1, judge: 8, coach: 1, verifier: 0, profile: 3, standards: 3, session: 3 })
  })

  it('清單外的 namespace（unknown）也算進旁邊的格子，總數不會少', () => {
    const data = { ...fixture, calls: [...fixture.calls, { ...fixture.calls[0]!, seq: 20, namespace: 'unknown' }] }
    const counts = flowCounts(data)
    expect([...FLOW, ...SIDE].reduce((n, ns) => n + counts[ns], 0) + counts.other).toBe(20)
    expect(counts.other).toBe(1)
  })

  it('時間軸：一列一次呼叫，照開始時間排（同時發出的照結束先後）', () => {
    const rows = timeline(fixture)
    expect(rows).toHaveLength(19)
    const t = rows.map((r) => r.t_ms ?? 0)
    expect([...t].sort((a, b) => a - b)).toEqual(t)
    expect(rows[0]!.name).toBe('profile_get')
    expect(rows.filter((r) => r.name === 'judge_ask_rep')).toHaveLength(8)
  })

  it('中位數、各 namespace 的耗時', () => {
    expect(median([])).toBe(0)
    expect(median([3, 1, 2])).toBe(2)
    expect(median([1, 2, 3, 4])).toBe(2.5)
    const judge = nsStats(fixture, 'judge')
    expect(judge.n).toBe(8)
    expect(judge.failed).toBe(0)
    expect(judge.median).toBeCloseTo((2907.88 + 2907.89) / 2, 2)
  })

  it('Judge 的列對到同一下的決策模型呼叫', () => {
    const map = judgeFor(fixture)
    const rep6 = fixture.calls.find((c) => c.name === 'judge_ask_rep' && c.rep === 6)!
    expect(map.get(rep6.seq)?.rep).toBe(6)
    expect(map.get(rep6.seq)?.answers.find((a) => a.question_id === 'torso_swing')?.probability).toBeCloseTo(0.73, 2)
    expect(map.size).toBe(8)
  })

  it('摘要：幾下、全程、MCP 次數、失敗次數、模型花費', () => {
    const s = summary(fixture)
    expect(s).toMatchObject({ reps: 8, totalMs: 30290, mcp: 19, failed: 0 })
    expect(s.costUsd).toBeCloseTo(8 * 0.0004024 + 0.0003618, 6)
  })

  it('失敗：MCP 回錯，或決策模型逾時、改用規則判斷都算', () => {
    const call = fixture.calls.find((c) => c.name === 'judge_ask_rep')!
    const judge = judgeFor(fixture).get(call.seq)!
    expect(isFailed(call, judge)).toBe(false)
    expect(isFailed({ ...call, ok: false }, judge)).toBe(true)
    expect(isFailed(call, { ...judge, outcome: 'timeout' })).toBe(true)
    const broken = { ...fixture, calls: fixture.calls.map((c) => (c.seq === call.seq ? { ...c, ok: false } : c)) }
    expect(summary(broken).failed).toBe(1)
  })

  it('中英字串齊全', () => {
    expect(findMissing(strings)).toEqual([])
  })
})
