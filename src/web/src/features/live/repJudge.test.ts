import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import peakJev from '../../../../../contracts/fixtures/live_rep/peak_jev.json'
import resultJev from '../../../../../contracts/fixtures/live_rep/result_jev.json'
import { EXERCISES } from '@/lib/live/exercises'
import type { CheckResult, Landmark, PhaseKey, Rep } from '@/lib/live/types'

/** 假的資料來源：只換掉網路（每條測試決定 fetch 怎麼回），其他照真的跑（挑幀、編圖、組 multipart、驗回應）。 */
const net = vi.hoisted(() => ({ fetch: (_url: string, _init: RequestInit): Promise<Response> => new Promise<Response>(() => {}) }))
vi.mock('@/lib/api/source', () => ({
  currentSource: () => ({ mode: 'mock', base: () => '', headers: () => ({}), fetch: (url: string, init: RequestInit) => net.fetch(url, init) }),
}))
/** ROY-796 第 2 個 PR 的測試記下每個請求（net.fetch 轉給它） */
const fetchMock = vi.fn<(url: string, init: RequestInit) => Promise<Response>>()

import { JUDGE_WAIT_MS, judgeWaitMs, peakOn, RepJudge } from './repJudge'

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
    // 檔案最外層的 beforeEach（ROY-794 的測試）開了假計時器：這裡用真的（等 waitMs、flush 都靠 setTimeout）
    vi.useRealTimers()
    fetchMock.mockReset()
    net.fetch = (url, init) => fetchMock(url, init)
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

  it('沒同意送雲端、動作沒有後端規則（肩推）：照舊不送 peak、不送任何請求', async () => {
    const judge = judgeWithFrames()
    judge.setConsent(false)
    expect(judge.peak(1, { start: 0.5, top: 1.5, now: 1.8 })).toBe(false)
    const press = new RepJudge('shoulder_press')
    press.open()
    press.setConsent(true)
    press.setMedia({ kind: 'skeleton', size: () => ({ w: 1280, h: 720 }) })
    for (let i = 0; i <= 90; i++) press.capture({ t: i / 30, p: P }, 'press')
    expect(press.peak(1, { start: 0.5, top: 1.5, now: 1.8 })).toBe(false)
    await flush()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('開發模式 ?peak=0 關掉 peak（量「不送 peak」的延遲用）；正式建置一律開', () => {
    expect(peakOn('0', true)).toBe(false)
    expect(peakOn(null, true)).toBe(true)
    expect(peakOn('0', false)).toBe(true)
    const judge = judgeWithFrames({ peak: false })
    expect(judge.peak(1, { start: 0.5, top: 1.5, now: 1.8 })).toBe(false)
  })
})

/** vitest 跑在 node、沒有 DOM：假的 canvas（toBlob 馬上給一張小 JPEG）、假的 <video>（只有尺寸）。 */
const VIDEO = { readyState: 4, videoWidth: 1280, videoHeight: 720 } as HTMLVideoElement
function fakeCanvases() {
  vi.stubGlobal('document', {
    createElement: () => ({
      width: 0,
      height: 0,
      getContext: () => ({ drawImage: () => {} }),
      toBlob: (ok: (b: Blob) => void) => ok(new Blob([new Uint8Array(2000)], { type: 'image/jpeg' })),
    }),
  })
}

const CHECKS: CheckResult[] = [
  { id: 'upper_arm_still', metric: 'upper_arm_swing', op: '<', limit: 35, value: 10, outcome: 'ok' },
  { id: 'body_still', metric: 'trunk_sway', op: '<', limit: 10, value: 3, outcome: 'ok' },
  { id: 'slow_lower', metric: 'eccentric_sec', op: '>=', limit: 0.8, value: 0.6, outcome: 'fix' },
]

/** 從 t0 做一下（0.5 秒後開始、舉 0.5 秒、放 0.5 秒），每秒 30 幀交給 capture，回這一下（照規則）。 */
function oneRep(judge: RepJudge, t0 = 0): Rep {
  const rep = { start: t0 + 0.5, top: t0 + 1, end: t0 + 1.5, checks: CHECKS, score: 85 }
  for (let i = 0; i <= 60; i++) {
    const t = t0 + i / 30
    const phase: PhaseKey = t < rep.start ? 'bottom' : t < rep.top ? 'ascent' : 'descent'
    judge.capture({ t, p: null }, phase)
  }
  return rep
}

function judgeWith(opts?: { waitMs?: number }) {
  const judge = new RepJudge('bicep_curl', opts)
  judge.open()
  judge.setConsent(true)
  judge.setMedia({ kind: 'video', video: VIDEO })
  return judge
}

const meta = (init: RequestInit) => JSON.parse((init.body as FormData).get('meta') as string) as { set_key: string; rep: number }

/** 後端的 200（contracts 的範例回應，換成這個請求的 set_key、第幾下）。 */
const RESULT = JSON.parse(readFileSync(join(import.meta.dirname, '../../../../../contracts/fixtures/live_rep/result_jev.json'), 'utf8')) as { checks: object[] }
const ok200 = (init: RequestInit) => {
  const { set_key, rep } = meta(init)
  return { status: 200, json: async () => ({ ...RESULT, set_key, rep, checks: RESULT.checks.map((c) => ({ ...c, rep })) }) } as Response
}
const notFound = { status: 404, json: async () => ({ error: { code: 'not_found', message: 'off' } }) } as Response

beforeEach(() => {
  vi.useFakeTimers()
  fakeCanvases()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

/**
 * ROY-794（#129 審查 P2-2）：e2e d 只驗「至少等了 1.5 秒」；waitMs 沒接好（例：變成 10 秒）c、d 都還是綠的。
 * 這裡用假計時器＋一直不回的模型鎖住：到 waitMs 才回 null，之前不回。
 */
describe('ask 最多等 waitMs', () => {
  it.each([
    { name: '沒給（正式建置）', opts: undefined, waitMs: JUDGE_WAIT_MS },
    { name: '?judgeWait=8000（開發模式）', opts: { waitMs: judgeWaitMs('8000', true) }, waitMs: 8000 },
  ])('$name：模型一直不回，等滿 $waitMs ms 才回 null，之前不回', async ({ opts, waitMs }) => {
    const sent: string[] = []
    net.fetch = (url, init) => {
      sent.push(url)
      return new Promise<Response>((_, no) => init.signal?.addEventListener('abort', () => no(new Error('aborted'))))
    }
    const judge = judgeWith(opts)
    const answer = judge.ask(1, oneRep(judge))
    expect(answer, '這一下有問模型').not.toBeNull()
    let got: unknown = 'waiting'
    void answer!.then((v) => (got = v))
    await vi.advanceTimersByTimeAsync(waitMs - 1)
    expect(sent, '請求送出去了、還沒回').toEqual(['/api/live/reps'])
    expect(got, `${waitMs - 1} ms 還在等`).toBe('waiting')
    await vi.advanceTimersByTimeAsync(1)
    expect(got, `${waitMs} ms 回 null（只看規則）`).toBeNull()
  })

  it('模型在等待內回 200：拿到模型的看法（不用等滿）', async () => {
    net.fetch = async (_url, init) => ok200(init)
    const judge = judgeWith()
    expect(await judge.ask(1, oneRep(judge))).toEqual({ upper_arm_still: 'ok', body_still: 'ok', slow_lower: 'fix' })
  })
})

/**
 * ROY-794（#129 審查 P2-3）：A 組拿到 200、B 組沒拿到、換到 C 組時，連結以前寫「看上一組的…」卻指向 A（上上組）。
 * 換組時「上一組」一律是剛結束那組：它沒拿過 200 就沒有連結。上一組晚到的 200 照樣算進「上一組」，不會變成「這組」。
 */
describe('AI 流程紀錄的連結只指這組、上一組', () => {
  /** 做一組（問第 1 下），回這組的 set_key */
  async function set(judge: RepJudge, reply: (init: RequestInit) => Promise<Response> | Response) {
    let key = ''
    net.fetch = async (_url, init) => {
      key = meta(init).set_key
      return reply(init)
    }
    await judge.ask(1, oneRep(judge))
    return key
  }

  it('A 拿到 200 → B 是 404 → 換到 C：沒有連結（不會指向 A）', async () => {
    const judge = judgeWith()
    const a = await set(judge, ok200)
    expect(judge.getSnapshot()).toMatchObject({ logSetKey: a, prevLogSetKey: null })
    judge.newSet()
    expect(judge.getSnapshot(), '換到 B：A 是上一組').toMatchObject({ logSetKey: null, prevLogSetKey: a })
    await set(judge, () => notFound)
    judge.newSet()
    expect(judge.getSnapshot(), '換到 C：上一組是 B，B 沒拿過 200').toMatchObject({ logSetKey: null, prevLogSetKey: null })
  })

  it('A 拿到 200 → B 做了但沒問模型（沒同意送雲端）→ 換到 C：沒有連結', async () => {
    const judge = judgeWith()
    await set(judge, ok200)
    judge.newSet()
    judge.setConsent(false)
    expect(judge.ask(1, oneRep(judge)), 'B 沒同意：不問').toBeNull()
    judge.setConsent(true)
    judge.newSet()
    expect(judge.getSnapshot()).toMatchObject({ logSetKey: null, prevLogSetKey: null })
  })

  it('A 拿到 200 → 一下都還沒做就換組（A 做完自動開的空組，接著按重新開始、換來源）：上一組還是 A', async () => {
    const judge = judgeWith()
    const a = await set(judge, ok200)
    judge.newSet()
    judge.newSet()
    expect(judge.getSnapshot(), '空的那段不算一組').toMatchObject({ logSetKey: null, prevLogSetKey: a })
    // 之後真的做了一組、沒拿到 200，再換組就沒有連結
    await set(judge, () => notFound)
    judge.newSet()
    expect(judge.getSnapshot()).toMatchObject({ logSetKey: null, prevLogSetKey: null })
  })

  it('A 拿到 200 → B 的 200 換到 C 之後才到：連結是上一組＝B，不是這組；A 再晚到的也不管', async () => {
    const judge = judgeWith()
    let lateA = () => {}
    const gateA = new Promise<void>((ok) => (lateA = ok))
    // A 的第 1 下馬上回、第 2 下卡住（等換到 C 之後才回）
    const a = await set(judge, ok200)
    net.fetch = async (_url, init) => {
      await gateA
      return ok200(init)
    }
    void judge.ask(2, oneRep(judge, 2))
    judge.newSet()
    let lateB = () => {}
    const gateB = new Promise<void>((ok) => (lateB = ok))
    let b = ''
    net.fetch = async (_url, init) => {
      b = meta(init).set_key
      await gateB
      return ok200(init)
    }
    void judge.ask(1, oneRep(judge))
    await vi.advanceTimersByTimeAsync(JUDGE_WAIT_MS)
    expect(b).not.toBe('')
    judge.newSet()
    expect(judge.getSnapshot(), '換到 C：B 還沒拿到 200').toMatchObject({ logSetKey: null, prevLogSetKey: null })
    lateB()
    await vi.advanceTimersByTimeAsync(0)
    expect(judge.getSnapshot(), 'B 晚到的 200：算上一組').toMatchObject({ logSetKey: null, prevLogSetKey: b })
    lateA()
    await vi.advanceTimersByTimeAsync(0)
    expect(judge.getSnapshot(), 'A（上上組）晚到的 200：不管').toMatchObject({ logSetKey: null, prevLogSetKey: b })
    expect(a).not.toBe(b)
  })
})
