import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { McpCalls } from '@contracts/mcp_calls'
import { findMissing } from '@/lib/i18n'
import strings from './strings'
import {
  FLOW,
  IDLE_STOP_MS,
  POLL_MS,
  SIDE,
  failures,
  flowCounts,
  hasNewRows,
  idleExpired,
  isFailed,
  isLiveSet,
  judgeFor,
  llmFor,
  mean,
  median,
  nsStats,
  summary,
  timeline,
  type Data,
} from './stats'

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

  it('即時那組的標題（ROY-781）', () => {
    expect(strings.zh.title_live).toBe('即時這組的 AI 流程紀錄')
    expect(strings.en.title_live).toBe('Live set agent log')
  })
})

/** 即時那組（ROY-781）：後端 build_live 的樣子，每一下兩列（judge_ask_live_rep、verifier_check_rep）。 */
const SET = 'web-1b4e28ba-2fa1-41d2-883f-0016d3cca427'
function liveData(reps: number): Data {
  const calls: Data['calls'] = []
  for (let rep = 1; rep <= reps; rep++) {
    const t = (rep - 1) * 3000
    for (const [name, namespace, ms] of [
      ['judge_ask_live_rep', 'judge', 1450.5],
      ['verifier_check_rep', 'verifier', 3.2],
    ] as const)
      calls.push({
        seq: calls.length + 1,
        ts: new Date(Date.UTC(2026, 11, 14, 8, 0, 3) + t).toISOString(),
        t_ms: namespace === 'judge' ? t : t + 1447.3,
        kind: 'tool',
        name,
        namespace,
        ok: true,
        ms,
        arg_keys: [],
        rep,
        step_id: 'live_rep',
      })
  }
  return McpCalls.parse({
    ...fixture,
    job_id: SET,
    session_id: SET,
    exercise: null,
    total_ms: null,
    reps_counted: null,
    stages: [],
    calls,
    judge: [],
    llm: [],
    verifier: null,
  })
}

describe('即時那組的流程紀錄（ROY-781 第 3b 階段）', () => {
  it('只有 web- 加 UUID（大小寫都收）才是即時那組，跟後端同一個規則', () => {
    expect(isLiveSet(SET)).toBe(true)
    expect(isLiveSet(SET.toUpperCase().replace('WEB-', 'web-'))).toBe(true)
    for (const id of ['web-not-a-uuid', 'WEB-1b4e28ba-2fa1-41d2-883f-0016d3cca427', `${SET}x`, `${SET}\n`, 'web-1b4e28ba2fa141d2883f0016d3cca427', 'job_20261213134027_0e1e44f3', ''])
      expect(isLiveSet(id), id).toBe(false)
  })

  it('每一下兩列：Judge、Verifier 的格子各算一次，Verifier 經 MCP（次數大於 0）', () => {
    const data = liveData(3)
    expect(flowCounts(data)).toMatchObject({ judge: 3, verifier: 3, vision: 0, coach: 0, other: 0 })
    expect(nsStats(data, 'verifier').n).toBe(3)
    expect(summary(data)).toMatchObject({ mcp: 6, failed: 0, reps: null, totalMs: null })
    expect(timeline(data).map((c) => `${c.namespace}:${c.rep}`)).toEqual(['judge:1', 'verifier:1', 'judge:2', 'verifier:2', 'judge:3', 'verifier:3'])
  })

  it('自動更新：多了列才算有新東西；每 2 秒一次，連續 30 秒沒有新列就停', () => {
    expect(POLL_MS).toBe(2000)
    expect(IDLE_STOP_MS).toBe(30_000)
    expect(hasNewRows(liveData(1), liveData(2))).toBe(true)
    expect(hasNewRows(liveData(2), liveData(2))).toBe(false)
    expect(idleExpired(1000, 1000 + 29_999)).toBe(false)
    expect(idleExpired(1000, 1000 + 30_000)).toBe(true)
  })
})
