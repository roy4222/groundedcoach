import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { McpCalls } from '@contracts/mcp_calls'
import { findMissing } from '@/lib/i18n'
import strings from './strings'
import { FLOW, SIDE, failures, flowCounts, isFailed, judgeFor, llmFor, mean, median, nsStats, summary, timeline, type Data } from './stats'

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

  it('每一格的平均耗時（票：經 MCP 呼叫幾次、平均花多久）', () => {
    expect(mean([])).toBe(0)
    expect(mean([1, 2, 3, 6])).toBe(3)
    const judgeMs = fixture.calls.filter((c) => c.namespace === 'judge').map((c) => c.ms)
    expect(nsStats(fixture, 'judge').mean).toBeCloseTo(judgeMs.reduce((a, b) => a + b, 0) / 8, 6)
    expect(nsStats(fixture, 'vision').mean).toBeCloseTo(10037.11, 2)
    expect(nsStats(fixture, 'coach').mean).toBeCloseTo(1.13, 2) // Coach 經 MCP（取提示詞）的平均，不是語言模型
    expect(nsStats(fixture, 'verifier')).toMatchObject({ n: 0, mean: 0 })
  })

  it('Coach 取提示詞的列對到語言模型；語言模型失敗或改用備援，這一列算失敗', () => {
    const prompt = fixture.calls.find((c) => c.kind === 'prompt' && c.namespace === 'coach')!
    expect(llmFor(fixture).get(prompt.seq)?.map((l) => l.model)).toEqual(['qwen/qwen4-35b-a3b'])
    expect(failures(fixture).size).toBe(0)
    const llmDown = { ...fixture, llm: fixture.llm.map((l) => ({ ...l, ok: false })) }
    expect([...failures(llmDown)]).toEqual([prompt.seq])
    expect(summary(llmDown).failed).toBe(1)
    expect(nsStats(llmDown, 'coach').failed).toBe(1)
    const fellBack = { ...fixture, llm: fixture.llm.map((l) => ({ ...l, fallback_from: 'qwen/qwen4-35b-a3b' })) }
    expect([...failures(fellBack)]).toEqual([prompt.seq])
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
