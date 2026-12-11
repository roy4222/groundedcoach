import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { emit } from '@/lib/events'
import { setSetting } from '@/lib/settings'
import {
  ADVICE_TIMEOUT_MS,
  clearPlan,
  planSeconds,
  planStore,
  rememberJobSessions,
  restPlan,
  retargetOnJobDone,
  sessionForJob,
} from './advice'
import { createRestTimer, type RestTimer, startOnSetEnd } from './timer'

// 休息建議的範例檔（C1c）：秒數、理由一律從這裡讀，測試不寫死。
const fixtures = import.meta.glob<Record<string, unknown>>('../../../../../contracts/fixtures/rest_advice/*.json', {
  eager: true,
  import: 'default',
})
const advice = fixtures['../../../../../contracts/fixtures/rest_advice/bicep_curl.json']! as {
  session_id: string
  seconds: number
  reason: { en: string; zh: string }
  basis: { velocity_loss_pct: number | null }
}
const LAST_RESORT_SEC = 90 // 目錄也讀不到時的秒數（呼叫的人給）
const DEFAULT_SEC = 77 // 假的目錄預設值，跟範例檔的建議秒數不同才分得出用了哪個

const fetchMock = vi.fn<(url: string, init: RequestInit) => Promise<Response>>()
const respond = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }))
const fallback = vi.fn(async () => DEFAULT_SEC)

beforeEach(() => {
  fetchMock.mockReset()
  fallback.mockClear()
  vi.stubGlobal('fetch', fetchMock)
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  setSetting('mode', 'mock')
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('restPlan：倒數開始前先問休息建議', () => {
  it('端點正常：用建議秒數與理由，不讀目錄', async () => {
    fetchMock.mockReturnValue(respond(advice))
    const plan = await restPlan('demo-bicep-0001', fallback, LAST_RESORT_SEC)
    expect(plan).toEqual({
      source: 'advice',
      seconds: advice.seconds,
      reason: advice.reason,
      velocityLossPct: advice.basis.velocity_loss_pct,
    })
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/sessions/demo-bicep-0001/rest')
    expect(fallback).not.toHaveBeenCalled()
  })

  it('端點回 404：退回目錄的預設秒數，標成預設值', async () => {
    fetchMock.mockReturnValue(respond({ error: { code: 'not_found', message: 'no such session' } }, 404))
    await expect(restPlan('demo-bicep-0001', fallback, LAST_RESORT_SEC)).resolves.toEqual({ source: 'default', seconds: DEFAULT_SEC })
    expect(fallback).toHaveBeenCalledOnce()
  })

  it('端點逾時：等到上限就退回預設值，不一直卡著', async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation(
      (_url, init) =>
        new Promise((_resolve, reject) =>
          init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))),
        ),
    )
    const pending = restPlan('demo-bicep-0001', fallback, LAST_RESORT_SEC)
    await vi.advanceTimersByTimeAsync(ADVICE_TIMEOUT_MS - 1)
    expect(fallback).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    await expect(pending).resolves.toEqual({ source: 'default', seconds: DEFAULT_SEC })
  })

  it('回應不合合約（少了 basis）：當作沒有建議', async () => {
    const { basis: _drop, ...bad } = advice
    fetchMock.mockReturnValue(respond(bad))
    await expect(restPlan('demo-bicep-0001', fallback, LAST_RESORT_SEC)).resolves.toEqual({ source: 'default', seconds: DEFAULT_SEC })
  })

  it('建議和目錄都讀不到：用寫死的預設秒數，倒數照樣開得起來', async () => {
    fetchMock.mockReturnValue(respond({ error: { code: 'not_found', message: 'x' } }, 404))
    const broken = vi.fn(() => Promise.reject(new Error('catalog down')))
    await expect(restPlan('demo-bicep-0001', broken, LAST_RESORT_SEC)).resolves.toEqual({ source: 'default', seconds: LAST_RESORT_SEC })
  })

  it('還沒有 session（剛錄完、還沒分析）：不打端點，直接用預設值', async () => {
    await expect(restPlan(null, fallback, LAST_RESORT_SEC)).resolves.toEqual({ source: 'default', seconds: DEFAULT_SEC })
    expect(fetchMock).not.toHaveBeenCalled()
  })
})

describe('planSeconds：晚到的舊結果不蓋掉新的', () => {
  it('先按的那次比較晚回來：畫面留著後按的那次', async () => {
    let releaseFirst: (r: Response) => void = () => {}
    fetchMock
      .mockReturnValueOnce(new Promise<Response>((r) => (releaseFirst = r)))
      .mockReturnValueOnce(respond({ ...advice, session_id: 'second', seconds: advice.seconds + 30 }))
    const first = planSeconds('first', fallback, LAST_RESORT_SEC)
    await expect(planSeconds('second', fallback, LAST_RESORT_SEC)).resolves.toBe(advice.seconds + 30)
    releaseFirst(new Response(JSON.stringify({ ...advice, session_id: 'first' }), { status: 200 }))
    await expect(first).resolves.toBe(advice.seconds)
    expect(planStore.get()).toMatchObject({ source: 'advice', seconds: advice.seconds + 30 })
  })

  it('關掉倒數（clearPlan）後才回來的結果作廢', async () => {
    let release: (r: Response) => void = () => {}
    fetchMock.mockReturnValueOnce(new Promise<Response>((r) => (release = r)))
    const pending = planSeconds('late', fallback, LAST_RESORT_SEC)
    clearPlan()
    release(new Response(JSON.stringify(advice), { status: 200 }))
    await pending
    expect(planStore.get()).toBeNull()
  })
})

describe('planStore、job 對 session', () => {
  it('換計畫會通知訂閱的人', () => {
    const listener = vi.fn()
    const off = planStore.subscribe(listener)
    planStore.set({ source: 'default', seconds: DEFAULT_SEC })
    expect(planStore.get()).toEqual({ source: 'default', seconds: DEFAULT_SEC })
    expect(listener).toHaveBeenCalledOnce()
    off()
    planStore.set(null)
    expect(listener).toHaveBeenCalledOnce()
  })

  it('分析結束時記下工作對到的 session；失敗的工作沒有 session', () => {
    const off = rememberJobSessions()
    emit('job_done', { jobId: 'job_a', state: 'done', sessionId: 'sess_a' })
    emit('job_done', { jobId: 'job_b', state: 'failed', sessionId: null })
    expect(sessionForJob('job_a')).toBe('sess_a')
    expect(sessionForJob('job_b')).toBeNull()
    off()
  })
})

describe('retargetOnJobDone：頁面內錄完先用預設值，這組分析完改成建議秒數', () => {
  const SESSION = advice.session_id
  const T0 = new Date('2026-12-18T10:00:00Z').getTime()
  const flush = () => vi.advanceTimersByTimeAsync(0)
  const onDone = vi.fn()
  let timer: RestTimer
  let offs: (() => void)[] = []

  beforeEach(() => {
    vi.useFakeTimers({ now: T0 })
    onDone.mockClear()
    timer = createRestTimer({ onDone })
    // 和 global.tsx 一樣：錄完（set_end）沒有 session，用預設秒數開始倒數
    offs = [startOnSetEnd(timer, () => planSeconds(null, fallback, LAST_RESORT_SEC)), retargetOnJobDone(timer)]
  })
  afterEach(() => {
    for (const off of offs) off()
    clearPlan()
  })

  /** 頁面內錄完一組（錄影按停）。 */
  async function recordSet() {
    emit('set_end', { exercise: 'bicep_curl', reps: 0 })
    await flush()
  }
  /** 分析工作結束（外殼的 useJob 發）。 */
  const jobDone = (sessionId: string | null = SESSION, state: 'done' | 'failed' = 'done') =>
    emit('job_done', { jobId: 'job_1', state, sessionId })
  /** 休息建議端點 delayMs 毫秒後才回（問建議的時間）。 */
  function adviceAfter(delayMs: number, body: unknown = advice, status = 200) {
    fetchMock.mockImplementation(
      () => new Promise((resolve) => setTimeout(() => resolve(new Response(JSON.stringify(body), { status })), delayMs)),
    )
  }
  /** 還是錄完那刻開始的預設倒數（沒被建議改掉）。 */
  function expectStillDefault(elapsedSec: number) {
    expect(timer.get()).toMatchObject({ phase: 'running', totalSec: DEFAULT_SEC, endsAt: T0 + DEFAULT_SEC * 1000 })
    expect(timer.remaining()).toBe(DEFAULT_SEC - elapsedSec)
    expect(planStore.get()).toEqual({ source: 'default', seconds: DEFAULT_SEC })
  }

  it('收到 set_end：用預設秒數開始倒數，標預設值，還不問建議', async () => {
    await recordSet()
    expect(timer.get()).toMatchObject({ phase: 'running', totalSec: DEFAULT_SEC })
    expect(timer.remaining()).toBe(DEFAULT_SEC)
    expect(planStore.get()).toEqual({ source: 'default', seconds: DEFAULT_SEC })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('之後的 job_done 帶 session：問到建議就改成建議秒數，起點維持錄完那刻（問的時間也算），面板換成理由', async () => {
    await recordSet()
    await vi.advanceTimersByTimeAsync(20_000) // 上傳＋分析 20 秒
    adviceAfter(3000) // 問建議 3 秒
    jobDone()
    expect(fetchMock.mock.calls[0]![0]).toBe(`/api/sessions/${SESSION}/rest`)
    await vi.advanceTimersByTimeAsync(2999)
    expectStillDefault(23 - 1) // 問到之前照舊
    await vi.advanceTimersByTimeAsync(1)
    expect(timer.get()).toMatchObject({ phase: 'running', totalSec: advice.seconds, endsAt: T0 + advice.seconds * 1000 })
    expect(timer.remaining()).toBe(advice.seconds - 23)
    expect(planStore.get()).toEqual({
      source: 'advice',
      seconds: advice.seconds,
      reason: advice.reason,
      velocityLossPct: advice.basis.velocity_loss_pct,
    })
    expect(onDone).not.toHaveBeenCalled()
  })

  it('建議秒數已經過完：直接轉成休息結束', async () => {
    const short = { ...advice, seconds: 30 } // 比預設短：預設還在倒，建議已經過完
    await recordSet()
    await vi.advanceTimersByTimeAsync(40_000)
    adviceAfter(0, short)
    jobDone()
    await flush()
    expect(timer.get()).toEqual({ phase: 'done', totalSec: short.seconds })
    expect(onDone).toHaveBeenCalledOnce()
    expect(planStore.get()).toMatchObject({ source: 'advice', seconds: short.seconds })
  })

  it.each([
    ['+15', [15]],
    ['−15', [-15]],
    ['+15 再 −15（秒數一樣也算調過）', [15, -15]],
  ])('使用者已經手動 %s 秒：不蓋掉', async (_label, steps) => {
    await recordSet()
    await vi.advanceTimersByTimeAsync(5000)
    for (const step of steps) timer.adjust(step)
    const adjusted = timer.get()
    adviceAfter(0)
    jobDone()
    await vi.advanceTimersByTimeAsync(1000)
    expect(timer.get()).toBe(adjusted)
    expect(planStore.get()).toEqual({ source: 'default', seconds: DEFAULT_SEC })
  })

  it('問建議途中使用者手動調了：晚到的建議不蓋掉', async () => {
    await recordSet()
    adviceAfter(3000)
    jobDone()
    await vi.advanceTimersByTimeAsync(1000)
    timer.adjust(15)
    const adjusted = timer.get()
    await vi.advanceTimersByTimeAsync(2000)
    expect(timer.get()).toBe(adjusted)
    expect(planStore.get()).toEqual({ source: 'default', seconds: DEFAULT_SEC })
  })

  it.each([
    ['回 404', () => adviceAfter(0, { error: { code: 'not_found', message: 'no such session' } }, 404)],
    ['格式不合（少了 basis）', () => adviceAfter(0, (({ basis: _drop, ...rest }) => rest)(advice))],
    [
      '逾時',
      () =>
        fetchMock.mockImplementation(
          (_url, init) =>
            new Promise((_resolve, reject) =>
              init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))),
            ),
        ),
    ],
  ])('建議端點%s：維持預設值', async (_label, setup) => {
    await recordSet()
    setup()
    jobDone()
    await vi.advanceTimersByTimeAsync(ADVICE_TIMEOUT_MS)
    expect(fetchMock).toHaveBeenCalledOnce()
    expectStillDefault(ADVICE_TIMEOUT_MS / 1000)
  })

  it('倒數已經關掉：晚到的建議作廢，不會把倒數叫回來', async () => {
    await recordSet()
    adviceAfter(3000)
    jobDone()
    await vi.advanceTimersByTimeAsync(1000)
    timer.dismiss()
    clearPlan()
    await vi.advanceTimersByTimeAsync(3000)
    expect(timer.get()).toEqual({ phase: 'idle' })
    expect(planStore.get()).toBeNull()
  })

  it('已經開始下一次倒數（又錄了一組）：上一組晚到的建議作廢', async () => {
    await recordSet()
    adviceAfter(3000)
    jobDone()
    await vi.advanceTimersByTimeAsync(1000)
    await recordSet() // 第二組錄完，從現在起重新倒數
    const second = timer.get()
    expect(second).toMatchObject({ phase: 'running', totalSec: DEFAULT_SEC, endsAt: T0 + 1000 + DEFAULT_SEC * 1000 })
    await vi.advanceTimersByTimeAsync(3000)
    expect(timer.get()).toBe(second)
    expect(planStore.get()).toEqual({ source: 'default', seconds: DEFAULT_SEC })
  })

  it('倒數已經結束才分析完：不重開倒數', async () => {
    await recordSet()
    await vi.advanceTimersByTimeAsync(DEFAULT_SEC * 1000)
    expect(timer.get()).toEqual({ phase: 'done', totalSec: DEFAULT_SEC })
    adviceAfter(0)
    jobDone()
    await flush()
    expect(timer.get()).toEqual({ phase: 'done', totalSec: DEFAULT_SEC })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('分析失敗（沒有 session）：維持預設值；只認 set_end 之後的第一個 job_done', async () => {
    await recordSet()
    adviceAfter(0)
    jobDone(null, 'failed')
    jobDone() // 同一組之後再來的 job_done 不算
    await flush()
    expect(fetchMock).not.toHaveBeenCalled()
    expectStillDefault(0)
  })

  it('回到舊的分析中頁（已經結束的工作再發一次 job_done）：不算這組的分析，之後這組的 job_done 照樣換成建議', async () => {
    emit('job_done', { jobId: 'job_old', state: 'done', sessionId: 'old-session' }) // 之前分析過的
    await recordSet()
    adviceAfter(0)
    emit('job_done', { jobId: 'job_old', state: 'done', sessionId: 'old-session' }) // 回到舊頁又發一次
    await flush()
    expect(fetchMock).not.toHaveBeenCalled()
    expectStillDefault(0)
    jobDone() // 這組的分析
    await flush()
    expect(fetchMock.mock.calls[0]![0]).toBe(`/api/sessions/${SESSION}/rest`)
    expect(timer.get()).toMatchObject({ phase: 'running', totalSec: advice.seconds, endsAt: T0 + advice.seconds * 1000 })
  })

  it('沒有錄完這回事（選片上傳、手動開始的倒數）：job_done 不動倒數', async () => {
    timer.start(DEFAULT_SEC)
    adviceAfter(0)
    jobDone()
    await flush()
    expect(fetchMock).not.toHaveBeenCalled()
    expect(timer.get()).toMatchObject({ phase: 'running', totalSec: DEFAULT_SEC })
  })
})
