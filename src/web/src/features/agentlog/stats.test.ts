import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { McpCalls } from '@contracts/mcp_calls'
import { findMissing } from '@/lib/i18n'
import strings from './strings'
import {
  FLOW,
  IDLE_STOP_MS,
  OTHER_LOG,
  POLL_MS,
  SIDE,
  answerState,
  answersCount,
  clock,
  costKnown,
  elapsed,
  failures,
  flowCounts,
  hasNewRows,
  idleExpired,
  isFailed,
  isLiveSet,
  isOther,
  judgeFor,
  judgeModel,
  llmFor,
  mean,
  median,
  noReply,
  nsStats,
  stageMs,
  stageSkipped,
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

// ---- 不屬於任何工作的呼叫（ROY-789）：/agent-log/other ----------------------------------------------

/** 合約範例 other.json：稽核 job_id 是 null 的列（存 Profile 的 profile_save），最新的在前。 */
const other: Data = McpCalls.parse(
  JSON.parse(readFileSync(new URL('../../../../../contracts/fixtures/mcp_calls/other.json', import.meta.url), 'utf8')),
)

describe('不屬於任何工作的呼叫（ROY-789）', () => {
  it('只有 other（全小寫、整串）才是這一頁，跟後端 agent_log.OTHER_ID 同一個值；不是即時那組', () => {
    expect(OTHER_LOG).toBe('other')
    expect(isOther('other')).toBe(true)
    for (const id of ['Other', 'OTHER', 'other ', ' other', 'others', 'job_20261213134027_0e1e44f3', SET, ''])
      expect(isOther(id), id).toBe(false)
    expect(isLiveSet('other')).toBe(false)
  })

  it('合約範例：每一列是 profile_save、最新的在前；時間軸照 seq（最新的在最上面），沒有花費', () => {
    expect(other.calls.length).toBeGreaterThan(0)
    expect(other.calls.every((c) => c.name === 'profile_save' && c.t_ms === null && c.step_id === null)).toBe(true)
    const rows = timeline(other)
    expect(rows.map((c) => c.seq)).toEqual(other.calls.map((_, i) => i + 1))
    const ts = rows.map((c) => Date.parse(c.ts))
    expect([...ts].sort((a, b) => b - a)).toEqual(ts)
    expect(summary(other)).toMatchObject({ mcp: other.calls.length, failed: 0, reps: null, totalMs: null, costUsd: 0 })
  })

  it('時間欄：本地時間 HH:MM:SS；不是今天的列前面加月/日（可能跨好幾天）', () => {
    // 用本地時間的年月日時分秒造時間：不管跑測試的機器在哪個時區都一樣
    const now = new Date(2026, 11, 14, 23, 0, 0)
    expect(clock(new Date(2026, 11, 14, 9, 5, 7).toISOString(), now)).toBe('09:05:07')
    expect(clock(new Date(2026, 11, 14, 0, 0, 0).toISOString(), now)).toBe('00:00:00')
    expect(clock(new Date(2026, 11, 13, 23, 59, 1).toISOString(), now)).toBe('12/13 23:59:01')
    expect(clock(new Date(2025, 11, 14, 9, 5, 7).toISOString(), now)).toBe('2025/12/14 09:05:07')
    expect(clock('not a time', now)).toBe('—')
  })

  it('這一頁的標題（中英）', () => {
    expect(strings.zh.title_other).toBe('其他 MCP 呼叫（不屬於任何分析）')
    expect(strings.en.title_other).toBe('Other MCP calls (not part of an analysis)')
  })
})

// ---- ROY-792：即時那組的小修 ------------------------------------------------------------------------

/** 下一下來得快的那組（票上的例子）：judge1 0–1.45 秒、verifier1 1.45 秒、judge2 1.50–2.95 秒、verifier2 2.95 秒，
 * 稽核只記到秒（:01 :01 :02 :02）。後端 build_live 算出來的 t_ms 是 0、1447、1000、2447（seq 順序），
 * 照 t_ms 排就會變成 judge1、judge2、verifier1、verifier2。 */
function fastLive(judge: Data['judge'] = []): Data {
  const rows = [
    ['judge_ask_live_rep', 'judge', 1, 0, '2026-12-14T08:00:01Z', 1450],
    ['verifier_check_rep', 'verifier', 1, 1447, '2026-12-14T08:00:01Z', 3],
    ['judge_ask_live_rep', 'judge', 2, 1000, '2026-12-14T08:00:02Z', 1450],
    ['verifier_check_rep', 'verifier', 2, 2447, '2026-12-14T08:00:02Z', 3],
  ] as const
  return McpCalls.parse({
    ...liveData(0),
    started_at: '2026-12-14T07:59:59.550Z',
    calls: rows.map(([name, namespace, rep, t_ms, ts, ms], i) => ({
      seq: i + 1, ts, t_ms, kind: 'tool', name, namespace, ok: true, ms, arg_keys: [], rep, step_id: 'live_rep',
    })),
    judge,
  })
}

const judgeRow = (rep: number, cost_usd: number | null): Data['judge'][number] => ({
  ts: '2026-12-14T08:00:01Z',
  rep,
  model: 'fake-judge-1',
  latency_ms: 1432.5,
  cost_usd,
  outcome: 'ok',
  error_type: null,
  answers: [{ question_id: 'torso_swing', choice: 'none', probability: 0.91, judgeable: true }],
})

describe('即時那組的小修（ROY-792）', () => {
  it('即時那組的時間軸照 seq（呼叫的先後）排，不照從秒數推的 t_ms：judge1、verifier1、judge2、verifier2', () => {
    const rows = timeline(fastLive())
    expect(rows.map((c) => `${c.namespace}${c.rep}`)).toEqual(['judge1', 'verifier1', 'judge2', 'verifier2'])
    expect(rows.map((c) => c.seq)).toEqual([1, 2, 3, 4])
  })

  it('一般工作的時間軸照舊照 t_ms 排（同樣的列換成 job_… 就照開始時間）', () => {
    const job = { ...fastLive(), job_id: 'job_20261213134027_0e1e44f3', session_id: 's_20261213134027_0e1e44f3' }
    expect(timeline(job).map((c) => `${c.namespace}${c.rep}`)).toEqual(['judge1', 'judge2', 'verifier1', 'verifier2'])
  })

  it('時間欄：即時那組前面加 ≈（約略值）；一般工作照舊；算不出來是 —', () => {
    expect(elapsed(1447, true)).toBe('≈ +1.4 s')
    expect(elapsed(1447, false)).toBe('+1.4 s')
    expect(elapsed(0, true)).toBe('≈ +0.0 s')
    expect(elapsed(null, true)).toBe('—')
  })

  it('花費：有決策模型或語言模型的花費紀錄才算得出來；即時那組沒有紀錄時不寫 $0', () => {
    expect(costKnown(fastLive())).toBe(false)
    expect(costKnown(fastLive([judgeRow(1, null)]))).toBe(false)
    const withCost = fastLive([judgeRow(1, 0.00012), judgeRow(2, 0.00034)])
    expect(costKnown(withCost)).toBe(true)
    expect(summary(withCost).costUsd).toBeCloseTo(0.00046, 8)
    expect(costKnown(fixture)).toBe(true)
  })

  it('即時那組有決策模型的紀錄：Judge 的列對到同一下（展開看每題回答）', () => {
    const data = fastLive([judgeRow(1, 0.00012), judgeRow(2, 0.00034)])
    const map = judgeFor(data)
    expect([...map.entries()].map(([seq, j]) => [seq, j.rep])).toEqual([
      [1, 1],
      [3, 2],
    ])
  })
})

// ---- ROY-795：模型逾時的那一下（judge_calls.jsonl 的 model 是 null）---------------------------------

/** 後端 judge_calls() 回的逾時那一列：沒拿到模型回應，model、cost 是 null，每題不可判。 */
const timedOut = (j: Data['judge'][number]): Data['judge'][number] => ({
  ...j,
  model: null,
  cost_usd: null,
  outcome: 'timeout',
  error_type: 'TimeoutError',
  answers: j.answers.map((a) => ({ ...a, choice: null, probability: null, judgeable: false })),
})

describe('模型逾時的那一下（ROY-795）', () => {
  it('一般工作：合約收 model 是 null；那一下的 Judge 列標失敗、失敗數 +1，其他列不變', () => {
    const data = McpCalls.parse({ ...fixture, judge: fixture.judge.map((j) => (j.rep === 6 ? timedOut(j) : j)) })
    const rep6 = data.calls.find((c) => c.name === 'judge_ask_rep' && c.rep === 6)!
    expect(judgeFor(data).get(rep6.seq)?.model).toBeNull()
    expect([...failures(data)]).toEqual([rep6.seq])
    expect(summary(data).failed).toBe(summary(fixture).failed + 1)
    expect(nsStats(data, 'judge').failed).toBe(1)
    expect(judgeFor(data).size).toBe(8)
  })

  it('即時那組：第 2 下逾時，那一下的 Judge 列（seq 3）標失敗、失敗數 1', () => {
    const data = fastLive([judgeRow(1, 0.00012), timedOut(judgeRow(2, 0.00034))])
    expect([...failures(data)]).toEqual([3])
    expect(summary(data).failed).toBe(1)
    expect(summary(data).costUsd).toBeCloseTo(0.00012, 8)
  })

  it('流程圖 Judge 格的模型：第一個有模型的紀錄（第 1 下逾時就看第 2 下的）；都沒有是 null', () => {
    expect(judgeModel(fastLive([timedOut(judgeRow(1, null)), judgeRow(2, 0.00034)]))).toBe('fake-judge-1')
    expect(judgeModel(fastLive([timedOut(judgeRow(1, null))]))).toBeNull()
    expect(judgeModel(fastLive())).toBeNull()
    expect(judgeModel(fixture)).toBe(fixture.judge[0]!.model)
  })

  it('沒拿到模型回應（noReply）：逾時、出錯是；有回應、整下不適用這個視角（view_not_supported）不是', () => {
    const ok = judgeRow(1, 0.00012)
    expect(noReply(timedOut(ok))).toBe(true)
    expect(noReply({ ...timedOut(ok), outcome: 'provider_error', error_type: 'RuntimeError' })).toBe(true)
    expect(noReply(ok)).toBe(false)
    expect(noReply({ ...timedOut(ok), outcome: 'view_not_supported', error_type: null })).toBe(false)
    expect(noReply({ ...ok, outcome: 'not_visible' })).toBe(false) // 模型有回，只是可見性題低於門檻
  })

  it('即時那組的說明寫明：照稽核檔記的結束先後排，時間可能比上一列小', () => {
    expect(strings.zh.log_note_live).toContain('結束先後')
    expect(strings.zh.log_note_live).toContain('比上一列小')
    expect(strings.en.log_note_live).toContain('finished')
    expect(strings.en.log_note_live).toContain('smaller than the row above')
  })
})

// ---- ROY-798：Judge 列照實寫原因 ---------------------------------------------------------------------

/** 寫入端在這一下沒有適合這個視角的題時寫的一列：沒呼叫模型，model、cost 是 null，question_ids 是空的。 */
const viewNotSupported = (j: Data['judge'][number]): Data['judge'][number] => ({
  ...timedOut(j),
  latency_ms: 0,
  outcome: 'view_not_supported',
  error_type: null,
  question_ids: [],
})

describe('這個視角不問不算失敗（ROY-798 第 1 項）', () => {
  it('isFailed：view_not_supported 不算；timeout、provider_error、bad_response 照樣算', () => {
    const call = fixture.calls.find((c) => c.name === 'judge_ask_rep')!
    const judge = judgeFor(fixture).get(call.seq)!
    expect(isFailed(call, viewNotSupported(judge))).toBe(false)
    expect(isFailed(call, { ...judge, outcome: 'timeout' })).toBe(true)
    expect(isFailed(call, { ...judge, outcome: 'provider_error' })).toBe(true)
    expect(isFailed(call, { ...judge, outcome: 'bad_response' })).toBe(true)
    expect(isFailed({ ...call, ok: false }, viewNotSupported(judge))).toBe(true) // MCP 回錯照樣算
  })

  it('一般工作：每一下都 view_not_supported，失敗數 0', () => {
    const data = McpCalls.parse({ ...fixture, judge: fixture.judge.map(viewNotSupported) })
    expect(failures(data).size).toBe(0)
    expect(summary(data).failed).toBe(0)
    expect(nsStats(data, 'judge').failed).toBe(0)
  })

  it('即時那組：每一下都 view_not_supported，失敗數 0；混一下逾時只算那一下', () => {
    const all = fastLive([viewNotSupported(judgeRow(1, null)), viewNotSupported(judgeRow(2, null))])
    expect(summary(all).failed).toBe(0)
    const mixed = fastLive([viewNotSupported(judgeRow(1, null)), timedOut(judgeRow(2, null))])
    expect([...failures(mixed)]).toEqual([3])
  })
})

describe('每題卡片照實寫有問有答、問了沒回、這個視角不問（ROY-798 第 2 項）', () => {
  const answer = (j: Data['judge'][number], qid: string) => j.answers.find((a) => a.question_id === qid)!
  /** 合約範例 live_timeout.json：第 2 下逾時；這個視角只問 upper_arm_swing、torso_swing，elbow_flare 沒問。 */
  const live: Data = McpCalls.parse(
    JSON.parse(readFileSync(new URL('../../../../../contracts/fixtures/mcp_calls/live_timeout.json', import.meta.url), 'utf8')),
  )

  it('逾時那一下：有問的題是「問了沒回」，沒問的題（不在 question_ids）是「這個視角不問」', () => {
    const rep2 = live.judge.find((j) => j.rep === 2)!
    expect(rep2.question_ids).toEqual(['upper_arm_swing', 'torso_swing'])
    expect(answerState(rep2, answer(rep2, 'upper_arm_swing'))).toBe('no_reply')
    expect(answerState(rep2, answer(rep2, 'torso_swing'))).toBe('no_reply')
    expect(answerState(rep2, answer(rep2, 'elbow_flare'))).toBe('not_asked')
  })

  it('有回應那一下：有機率是「有問有答」，沒問的是「這個視角不問」', () => {
    const rep1 = live.judge.find((j) => j.rep === 1)!
    expect(answerState(rep1, answer(rep1, 'torso_swing'))).toBe('answered')
    expect(answerState(rep1, answer(rep1, 'elbow_flare'))).toBe('not_asked')
  })

  it('模型有回、但有問的題沒有機率（not_visible、model 有值的 bad_response）：是「有問、沒有機率」，不是「這個視角不問」', () => {
    const ok = { ...judgeRow(1, 0.00012), question_ids: ['torso_swing', 'elbow_drift'] }
    const blank = { question_id: 'elbow_drift', choice: null, probability: null, judgeable: false }
    for (const outcome of ['not_visible', 'bad_response']) {
      const j = { ...ok, outcome, answers: [...ok.answers, blank] }
      expect(answerState(j, answer(j, 'elbow_drift')), outcome).toBe('no_answer')
      expect(answerState(j, answer(j, 'torso_swing')), outcome).toBe('answered')
    }
  })

  it('整下都不問（view_not_supported，question_ids 空的）：每題都是「這個視角不問」', () => {
    const j = viewNotSupported(judgeRow(1, null))
    expect(answerState(j, answer(j, 'torso_swing'))).toBe('not_asked')
  })

  it('舊紀錄沒有 question_ids：照原本的寫法（逾時、出錯當題都問了；其他沒機率的當這個視角不問）', () => {
    const rep6 = fixture.judge.find((j) => j.rep === 6)!
    expect(rep6.question_ids).toBeUndefined()
    expect(answerState(rep6, answer(rep6, 'torso_swing'))).toBe('answered')
    expect(answerState(rep6, answer(rep6, 'elbow_flare'))).toBe('not_asked')
    const t = timedOut(rep6)
    expect(answerState(t, answer(t, 'torso_swing'))).toBe('no_reply')
    expect(answerState(t, answer(t, 'elbow_flare'))).toBe('no_reply')
  })

  it('字串：結果欄寫「這個視角不問模型」；卡片三種寫法', () => {
    expect(strings.zh.view_not_asked).toBe('這個視角不問模型')
    expect(strings.zh.d_not_asked).toBe('這個視角不問')
    expect(strings.zh.no_reply).toBe('沒拿到模型回應')
    expect(strings.zh.d_no_answer).toBe('有問，沒有機率')
  })
})

describe('結果欄「N 題答案」的題數（ROY-807）', () => {
  /** 合約範例 live_timeout.json：第 1 下有回應；這個視角只問 upper_arm_swing、torso_swing，elbow_flare 沒問。 */
  const live: Data = McpCalls.parse(
    JSON.parse(readFileSync(new URL('../../../../../contracts/fixtures/mcp_calls/live_timeout.json', import.meta.url), 'utf8')),
  )

  it('有 question_ids：用它的題數，這個視角不問的題不算（live_timeout 第 1 下 answers 3 筆、只問 2 題）', () => {
    const rep1 = live.judge.find((j) => j.rep === 1)!
    expect(rep1.answers).toHaveLength(3)
    expect(rep1.question_ids).toHaveLength(2)
    expect(answersCount(rep1)).toBe(2)
  })

  it('舊紀錄沒有 question_ids：照舊用 answers 的題數（done.json 第 6 下 6 題）', () => {
    const rep6 = fixture.judge.find((j) => j.rep === 6)!
    expect(rep6.question_ids).toBeUndefined()
    expect(answersCount(rep6)).toBe(6)
  })

  it('question_ids 是空的（整下都不問）：0 題', () => {
    expect(answersCount(viewNotSupported(judgeRow(1, null)))).toBe(0)
  })
})

// ---- ROY-785 PR5b：動作沒有題庫（no_questions）也不算失敗 -----------------------------------------------

/** 後端 judge_ask_live_rep 碰到空題庫時寫的一列（ROY-785 PR5a）：沒呼叫模型，model、cost 是 null，question_ids、answers 都是空的。 */
const noQuestions = (j: Data['judge'][number]): Data['judge'][number] => ({
  ...j,
  model: null,
  cost_usd: null,
  latency_ms: 0,
  outcome: 'no_questions',
  error_type: null,
  answers: [],
  question_ids: [],
})

describe('動作沒有題庫（no_questions）不算失敗，比照這個視角不問（ROY-785 PR5b）', () => {
  it('isFailed：no_questions 不算；MCP 回錯照樣算', () => {
    const call = fixture.calls.find((c) => c.name === 'judge_ask_rep')!
    const judge = judgeFor(fixture).get(call.seq)!
    expect(isFailed(call, noQuestions(judge))).toBe(false)
    expect(isFailed({ ...call, ok: false }, noQuestions(judge))).toBe(true)
  })

  it('noReply：沒有題庫是真的沒問，不是「問了沒回」', () => {
    expect(noReply(noQuestions(judgeRow(1, null)))).toBe(false)
    expect(noReply(timedOut(judgeRow(1, null)))).toBe(true) // 逾時照舊是
  })

  it('即時那組：每一下都 no_questions，失敗數 0、Judge 格失敗 0；混一下逾時只算那一下', () => {
    const all = fastLive([noQuestions(judgeRow(1, null)), noQuestions(judgeRow(2, null))])
    expect(summary(all).failed).toBe(0)
    expect(nsStats(all, 'judge').failed).toBe(0)
    const mixed = fastLive([noQuestions(judgeRow(1, null)), timedOut(judgeRow(2, null))])
    expect([...failures(mixed)]).toEqual([3])
  })

  it('字串：結果欄寫「這個動作沒有題庫，沒問模型」（中英）', () => {
    expect(strings.zh.no_bank).toBe('這個動作沒有題庫，沒問模型')
    expect(strings.en.no_bank).toBe('No question bank for this exercise; model not asked')
    expect(strings.zh.legend_no_bank).toBe('這個動作沒有題庫（不算失敗）')
  })
})

describe('被跳過的站（ROY-785、ROY-798 第 3 項）', () => {
  it('沒有題庫時決策模型那站是 skipped：認得出來（畫面寫「略過」不寫 0 ms）；照常跑完的站不是', () => {
    const skipped = McpCalls.parse({
      ...fixture,
      stages: fixture.stages.map((s) => (s.id === 'judge' ? { ...s, state: 'skipped', ms: 0 } : s)),
    })
    expect(stageSkipped(skipped, 'judge')).toBe(true)
    expect(stageMs(skipped, 'judge')).toBe(0)
    expect(stageSkipped(fixture, 'judge')).toBe(false)
    expect(stageSkipped(fixture, 'coach')).toBe(false)
    expect(stageSkipped(fixture, 'report_fallback')).toBe(true) // 範例裡本來就跳過的站
    expect(stageSkipped(fixture, 'no_such_stage')).toBe(false)
    expect(strings.zh.stage_skipped).toBe('略過')
  })
})
