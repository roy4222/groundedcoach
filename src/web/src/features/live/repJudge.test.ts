import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import peakJev from '../../../../../contracts/fixtures/live_rep/peak_jev.json'
import resultJev from '../../../../../contracts/fixtures/live_rep/result_jev.json'
import { EXERCISES } from '@/lib/live/exercises'
import type { Landmark, Rep } from '@/lib/live/types'
import { JUDGE_WAIT_MS, judgeWaitMs, peakOn, RepJudge } from './repJudge'

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn<(url: string, init: RequestInit) => Promise<Response>>() }))
vi.mock('@/lib/api/source', () => ({ currentSource: () => ({ base: () => '', headers: () => ({}), fetch: (url: string, init: RequestInit) => fetchMock(url, init) }) }))

/** ROY-793（#127 審查 P2-1）：e2e 用 `?judgeWait=` 放寬等模型的時間，正式建置一律 1.5 秒。 */
describe('等模型多久（?judgeWait）', () => {
  it('正式建置：不管網址帶什麼都是 1.5 秒', () => {
    expect(JUDGE_WAIT_MS).toBe(1500)
    expect(judgeWaitMs('8000', false)).toBe(1500)
    expect(judgeWaitMs(null, false)).toBe(1500)
  })
  it('開發模式：照網址（1–10000 毫秒），沒帶或不合理就 1.5 秒', () => {
    expect(judgeWaitMs('8000', true)).toBe(8000)
    expect(judgeWaitMs('1500', true)).toBe(1500)
    expect(judgeWaitMs(null, true)).toBe(1500)
    for (const bad of ['', 'abc', '0', '-5', '60000', 'Infinity']) expect(judgeWaitMs(bad, true), bad).toBe(1500)
  })
})

/**
 * ROY-796 第 2 個 PR（B）：動作到位就先送 peak（只有已經有的幀，彎舉是 bottom、mid），結算時送 final（只有 meta 和最終規則），
 * final 等 peak 的請求有結果才送（後端只等「已經收到」的 peak）。沒送 peak 的那一下照舊送整包（不給 phase）。
 * vitest 跑在 node、沒有 DOM：canvas 用假的（toBlob 給一個 2 KB 的 JPEG），後端用假的 fetch。
 */
describe('最高點先送幀（peak）、結算送 final（ROY-796 B）', () => {
  const ctx = new Proxy({}, { get: () => () => {}, set: () => true })
  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal('document', {
      createElement: () => ({ width: 0, height: 0, getContext: () => ctx, toBlob: (cb: (b: Blob) => void) => cb(new Blob([new Uint8Array(2000)], { type: 'image/jpeg' })) }),
    })
  })
  afterEach(() => vi.unstubAllGlobals())

  const P: Landmark[] = Array.from({ length: 33 }, () => [0.5, 0.5, 1])
  /** 0–3 秒每秒 30 幀都收進候選幀（起點 0.5、到位 1.5、結束 2.5）。 */
  function judgeWithFrames(opts: { waitMs?: number; peak?: boolean } = {}) {
    const judge = new RepJudge('bicep_curl', { waitMs: opts.waitMs ?? 3000, peak: opts.peak })
    judge.open()
    judge.setConsent(true)
    judge.setMedia({ kind: 'skeleton', size: () => ({ w: 1280, h: 720 }) })
    for (let i = 0; i <= 90; i++) judge.capture({ t: i / 30, p: P }, 'ascent')
    return judge
  }
  const rep: Rep = { start: 0.5, top: 1.5, end: 2.5, checks: EXERCISES.bicep_curl.checks.map((c) => ({ ...c, value: c.limit, outcome: c.id === 'slow_lower' ? 'fix' : 'ok' })), score: 85 }
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
  const sent = (i: number) => {
    const form = fetchMock.mock.calls[i][1].body as FormData
    return { keys: [...form.keys()], meta: JSON.parse(String(form.get('meta'))) as Record<string, unknown> }
  }
  const peakBody = (setKey: string, rep: number) => ({ ...peakJev, set_key: setKey.toLowerCase(), rep })
  const resultBody = (setKey: string, rep: number) => ({ ...resultJev, set_key: setKey.toLowerCase(), rep, checks: resultJev.checks.map((c) => ({ ...c, rep })) })
  const flush = async () => {
    for (let i = 0; i < 20; i++) await new Promise((ok) => setTimeout(ok, 0))
  }
  function deferred<T>() {
    let resolve!: (v: T) => void
    const promise = new Promise<T>((ok) => (resolve = ok))
    return { promise, resolve }
  }

  it('peak：到位就送，只帶 meta（phase peak、不帶 rules）＋已經有的 bottom、mid；final 等 peak 回來才送，只帶 meta（phase final＋最終規則）', async () => {
    const judge = judgeWithFrames()
    const peakRes = deferred<Response>()
    fetchMock.mockImplementationOnce(() => peakRes.promise)
    expect(judge.peak(1, { start: 0.5, top: 1.5, now: 1.8 })).toBe(true)
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const peak = sent(0)
    expect(peak.keys).toEqual(['meta', 'bottom', 'mid'])
    expect(peak.meta).toEqual({ set_key: expect.any(String), exercise: 'bicep_curl', rep: 1, view: null, phase: 'peak' })
    const setKey = String(peak.meta.set_key)

    const answer = judge.ask(1, rep)
    expect(answer).not.toBeNull()
    await flush()
    expect(fetchMock, 'peak 還沒回：final 先不送').toHaveBeenCalledTimes(1)
    fetchMock.mockImplementationOnce(async () => json(resultBody(setKey, 1)))
    peakRes.resolve(json(peakBody(setKey, 1)))
    const model = await answer
    expect(fetchMock).toHaveBeenCalledTimes(2)
    const final = sent(1)
    expect(final.keys, 'final 不帶圖').toEqual(['meta'])
    expect(final.meta).toEqual({
      set_key: setKey,
      exercise: 'bicep_curl',
      rep: 1,
      view: null,
      phase: 'final',
      rules: [
        { rule_id: 'upper_arm_swing', value: 35, flagged: false },
        { rule_id: 'trunk_swing', value: 10, flagged: false },
        { rule_id: 'eccentric_fast', value: 0.8, flagged: true },
      ],
    })
    expect(model).toEqual({ upper_arm_still: 'ok', body_still: 'ok', slow_lower: 'fix' })
    expect(judge.getSnapshot().logSetKey, 'peak、final 拿到 200：這組有 AI 流程紀錄').toBe(setKey)
  })

  it('peak 被擋（503）：照樣送 final（後端只靠規則，模型判不了 → 這一下照規則）', async () => {
    const judge = judgeWithFrames()
    fetchMock.mockImplementationOnce(async () => json({ error: { code: 'busy', message: 'busy' } }, 503))
    judge.peak(1, { start: 0.5, top: 1.5, now: 1.8 })
    await flush()
    const setKey = String(sent(0).meta.set_key)
    fetchMock.mockImplementationOnce(async () => json({ ...resultBody(setKey, 1), model: { model: null, judgeable: false, reason: 'no_peak', latency_ms: null } }))
    expect(await judge.ask(1, rep)).toBeNull()
    expect(sent(1).meta.phase).toBe('final')
  })

  it('peak 回 404（端點沒開）：不送 final，這組不再送', async () => {
    const judge = judgeWithFrames()
    fetchMock.mockImplementationOnce(async () => json({ error: { code: 'not_found', message: 'off' } }, 404))
    judge.peak(1, { start: 0.5, top: 1.5, now: 1.8 })
    await flush()
    expect(judge.ask(1, rep)).toBeNull()
    expect(judge.peak(2, { start: 2.5, top: 3, now: 3 })).toBe(false)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('沒送 peak 的那一下（例：結算和過了到位在同一次重算）：照舊送整包（不給 phase，bottom、mid、top＋規則）', async () => {
    const judge = judgeWithFrames()
    fetchMock.mockImplementationOnce(async (_url, init) => {
      const meta = JSON.parse(String((init.body as FormData).get('meta'))) as { set_key: string }
      return json(resultBody(meta.set_key, 1))
    })
    expect(await judge.ask(1, rep)).toEqual({ upper_arm_still: 'ok', body_still: 'ok', slow_lower: 'fix' })
    const whole = sent(0)
    expect(whole.keys).toEqual(['meta', 'bottom', 'mid', 'top'])
    expect(whole.meta).not.toHaveProperty('phase')
  })

  it('peak 一直不回：從結算起等 waitMs 就照規則（null），不卡在判斷中', async () => {
    const judge = judgeWithFrames({ waitMs: 30 })
    fetchMock.mockImplementationOnce(() => new Promise<Response>(() => {}))
    judge.peak(1, { start: 0.5, top: 1.5, now: 1.8 })
    await flush()
    const t0 = performance.now()
    expect(await judge.ask(1, rep)).toBeNull()
    expect(performance.now() - t0).toBeLessThan(1000)
    expect(fetchMock, 'peak 沒回就不送 final').toHaveBeenCalledTimes(1)
  })

  it('換組（newSet）、離開頁面（dispose）：還沒結算的 peak 丟掉，下一組同一個下數走自己的流程', async () => {
    const judge = judgeWithFrames()
    fetchMock.mockImplementation(async (_url, init) => {
      const meta = JSON.parse(String((init.body as FormData).get('meta'))) as { set_key: string; rep: number; phase?: string }
      return json(meta.phase === 'peak' ? peakBody(meta.set_key, meta.rep) : resultBody(meta.set_key, meta.rep))
    })
    judge.peak(1, { start: 0.5, top: 1.5, now: 1.8 })
    await flush()
    const first = String(sent(0).meta.set_key)
    judge.newSet()
    for (let i = 0; i <= 90; i++) judge.capture({ t: i / 30, p: P }, 'ascent')
    await judge.ask(1, rep)
    const after = sent(1)
    expect(after.meta.set_key).not.toBe(first)
    expect(after.meta, '新的一組第 1 下沒有 peak：送整包').not.toHaveProperty('phase')
    judge.dispose()
    expect(judge.peak(2, { start: 2.5, top: 3, now: 3 })).toBe(false)
  })

  it('開發模式 ?peak=0 關掉 peak（量「不送 peak」的延遲用）；正式建置一律開', () => {
    expect(peakOn('0', true)).toBe(false)
    expect(peakOn(null, true)).toBe(true)
    expect(peakOn('0', false)).toBe(true)
    const judge = judgeWithFrames({ peak: false })
    expect(judge.peak(1, { start: 0.5, top: 1.5, now: 1.8 })).toBe(false)
  })
})
