import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CheckResult, PhaseKey, Rep } from '@/lib/live/types'

/** 假的資料來源：只換掉網路（每條測試決定 fetch 怎麼回），其他照真的跑（挑幀、編圖、組 multipart、驗回應）。 */
const net = vi.hoisted(() => ({ fetch: (_url: string, _init: RequestInit): Promise<Response> => new Promise<Response>(() => {}) }))
vi.mock('@/lib/api/source', () => ({
  currentSource: () => ({ mode: 'mock', base: () => '', headers: () => ({}), fetch: (url: string, init: RequestInit) => net.fetch(url, init) }),
}))

import { JUDGE_WAIT_MS, judgeWaitMs, RepJudge } from './repJudge'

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
